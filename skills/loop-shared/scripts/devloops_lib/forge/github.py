"""GitHub forge adapter over the ``gh`` CLI.

The subprocess boundary is a single injectable callable ``run(args) -> stdout``
(raises ``GhError`` on failure), defaulting to ``devloops_lib.gh.gh``; the
contract suite in ``tests/forge_contract.py`` stubs ``gh`` at this level.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from devloops_lib.forge.base import ForgeError  # noqa: F401  (re-export for callers)
from devloops_lib import ci_checks
from devloops_lib.forge.models import (
    AuthStatus,
    Blocker,
    CiSummary,
    Issue,
    PrComment,
    PullRequest,
    RepoRef,
)
from devloops_lib.gh import GhError, gh

_ISSUE_JSON = "number,title,labels,assignees,body,state,url,createdAt,updatedAt"
_PR_LIST_JSON = (
    "number,title,url,headRefName,headRefOid,baseRefName,isDraft,mergeable,"
    "updatedAt,labels,author,body,mergedAt"
)
_PR_VIEW_JSON = (
    "number,title,url,headRefName,headRefOid,baseRefName,isDraft,mergeable,"
    "statusCheckRollup,labels,author,body,updatedAt,mergedAt"
)

_MERGEABLE = {"MERGEABLE": True, "CONFLICTING": False}


def _label_names(labels: Any) -> Tuple[str, ...]:
    names: List[str] = []
    for lbl in labels or []:
        if isinstance(lbl, dict):
            name = lbl.get("name")
            if name:
                names.append(name)
        elif isinstance(lbl, str):
            names.append(lbl)
    return tuple(names)


def _logins(nodes: Any) -> Tuple[str, ...]:
    out: List[str] = []
    for node in nodes or []:
        if isinstance(node, dict):
            login = node.get("login")
            if login:
                out.append(login)
        elif isinstance(node, str):
            out.append(node)
    return tuple(out)


def _login(author: Any) -> str:
    if isinstance(author, dict):
        return author.get("login") or ""
    return str(author or "")


class GitHubForge:
    """``Forge`` protocol implementation backed by the GitHub CLI."""

    def __init__(
        self,
        run: Optional[Callable[[List[str]], str]] = None,
        repo: Optional[str] = None,
    ) -> None:
        # run(args) is the single subprocess boundary; tests stub it.
        self._run = run if run is not None else (lambda args: gh(*args))
        self._repo = repo

    # -- plumbing ---------------------------------------------------------

    def _call(self, *args: str) -> str:
        """Run a gh subcommand that supports --repo (issue/pr commands)."""
        cmd = list(args)
        if self._repo:
            cmd.extend(["--repo", self._repo])
        return self._run(cmd)

    def _api(self, *args: str) -> str:
        """Run a gh api command (gh api does not accept --repo)."""
        return self._run(list(args))

    def _repo_view(self, fields: str) -> Dict[str, Any]:
        """Run `gh repo view [OWNER/NAME] --json <fields>` (gh repo view does not accept --repo)."""
        cmd = ["repo", "view"]
        if self._repo:
            cmd.append(self._repo)
        cmd.extend(["--json", fields])
        return json.loads(self._run(cmd) or "{}")

    # -- identity / repository -------------------------------------------

    def whoami(self) -> str:
        return self._api("api", "user", "--jq", ".login").strip()

    def repo_ref(self) -> RepoRef:
        data = self._repo_view("owner,name")
        return RepoRef(host=None, owner=data["owner"]["login"], name=data["name"])

    def auth_check(self) -> AuthStatus:
        try:
            out = self._run(["auth", "status"])
        except GhError as e:
            return AuthStatus(ok=False, output=str(e))
        return AuthStatus(ok=True, output=out)

    # -- issues -----------------------------------------------------------

    def list_issues(
        self,
        state: str = "open",
        labels: Optional[Sequence[str]] = None,
        limit: int = 100,
    ) -> List[Issue]:
        cmd = ["issue", "list", "--state", state, "--limit", str(limit), "--json", _ISSUE_JSON]
        for lbl in labels or ():
            cmd.extend(["--label", lbl])
        return [self._parse_issue(i) for i in json.loads(self._call(*cmd) or "[]")]

    def get_issue(self, number: int) -> Issue:
        data = json.loads(self._call("issue", "view", str(number), "--json", _ISSUE_JSON))
        return self._parse_issue(data)

    def create_issue(self, title: str, body: str, labels: Sequence[str] = ()) -> str:
        cmd = ["issue", "create", "--title", title, "--body", body]
        for lbl in labels:
            cmd.extend(["--label", lbl])
        return self._call(*cmd).strip()

    def update_issue_body(self, number: int, body: str) -> None:
        self._call("issue", "edit", str(number), "--body", body)

    def add_labels(self, number: int, names: Sequence[str]) -> None:
        cmd = ["issue", "edit", str(number)]
        for lbl in names:
            cmd.extend(["--add-label", lbl])
        self._call(*cmd)

    def list_labels(self) -> List[str]:
        data = json.loads(self._call("label", "list", "--json", "name", "--limit", "1000") or "[]")
        return [d["name"] for d in data]

    def remove_labels(self, number: int, names: Sequence[str]) -> None:
        if not names:
            return
        # GitHub CLI rejects `--remove-label` for labels the repository does not
        # have (G5.1: removing gatekeeper:review-clean failed on repos where the
        # label was never created). Remove only labels the repository has.
        present = set(self.list_labels())
        known = [n for n in names if n in present]
        if not known:
            return
        cmd = ["issue", "edit", str(number)]
        for lbl in known:
            cmd.extend(["--remove-label", lbl])
        self._call(*cmd)

    def add_assignee(self, number: int, login: str) -> None:
        self._call("issue", "edit", str(number), "--add-assignee", login)

    @staticmethod
    def _parse_issue(i: Dict[str, Any]) -> Issue:
        return Issue(
            number=i["number"],
            title=i.get("title") or "",
            url=i.get("url") or "",
            state=(i.get("state") or "OPEN").lower(),
            body=i.get("body") or "",
            labels=_label_names(i.get("labels")),
            assignees=_logins(i.get("assignees")),
            created_at=i.get("createdAt") or "",
            updated_at=i.get("updatedAt") or "",
        )

    # -- pull requests ----------------------------------------------------

    def list_prs(
        self,
        state: str = "open",
        author: Optional[str] = None,
        limit: int = 100,
    ) -> List[PullRequest]:
        cmd = ["pr", "list", "--state", state, "--limit", str(limit), "--json", _PR_LIST_JSON]
        if author:
            cmd.extend(["--author", author])
        return [self._parse_pr(p) for p in json.loads(self._call(*cmd) or "[]")]

    def get_pr(self, number: int) -> PullRequest:
        data = json.loads(self._call("pr", "view", str(number), "--json", _PR_VIEW_JSON))
        return self._parse_pr(data)

    def behind_by(self, pr: PullRequest) -> Optional[int]:
        """Commits on ``pr.base_ref`` that ``pr.head_sha`` does not have.

        The compare runs against the head SHA the PR was read with, so a branch
        that moved or was deleted afterwards cannot change the answer.
        """
        if not pr.base_ref or not pr.head_sha:
            return None
        owner, repo = self._owner_repo()
        out = self._api(
            "api", f"repos/{owner}/{repo}/compare/{pr.base_ref}...{pr.head_sha}",
            "--jq", ".behind_by",
        )
        text = (out or "").strip()
        if not text or text == "null":
            return None
        try:
            return int(text)
        except ValueError as exc:
            raise ForgeError(f"GitHub behind_by #{pr.number}: invalid behind_by {text!r}") from exc

    _MERGE_METHOD_FLAGS = {
        "MERGE": "--merge",
        "SQUASH": "--squash",
        "REBASE": "--rebase",
    }

    def _default_merge_flag(self) -> str:
        data = self._repo_view("viewerDefaultMergeMethod")
        method = str(data.get("viewerDefaultMergeMethod") or "").upper()
        flag = self._MERGE_METHOD_FLAGS.get(method)
        if not flag:
            raise ForgeError(
                f"github merge_pr: unsupported or missing viewerDefaultMergeMethod ({method!r})"
            )
        return flag

    def merge_pr(self, number: int, expected_head_sha: str) -> None:
        """Merge PR #number only if its head commit matches expected_head_sha."""
        if not expected_head_sha or not expected_head_sha.strip():
            raise ForgeError("merge_pr requires a non-empty expected_head_sha")
        merge_flag = self._default_merge_flag()
        self._call("pr", "merge", str(number), merge_flag, "--match-head-commit", expected_head_sha)
        after = json.loads(self._call("pr", "view", str(number), "--json", "state,headRefOid") or "{}")
        state = str(after.get("state") or "").upper()
        head_oid = str(after.get("headRefOid") or "")
        if state != "MERGED" or head_oid != expected_head_sha:
            raise ForgeError(
                f"github merge_pr did not merge PR #{number} at {expected_head_sha} "
                f"(state={state!r}, head={head_oid!r})"
            )

    @staticmethod
    def _parse_pr(p: Dict[str, Any]) -> PullRequest:
        return PullRequest(
            number=p["number"],
            title=p.get("title") or "",
            url=p.get("url") or "",
            head_ref=p.get("headRefName") or "",
            head_sha=p.get("headRefOid") or "",
            base_ref=p.get("baseRefName") or "",
            is_draft=bool(p.get("isDraft")),
            author=_login(p.get("author")),
            mergeable=_MERGEABLE.get(p.get("mergeable")),
            body=p.get("body") or "",
            updated_at=p.get("updatedAt") or "",
            labels=_label_names(p.get("labels")),
            merged_at=p.get("mergedAt") or "",
            raw=p,
        )

    def ci_status(self, pr: PullRequest, *, required_checks: Sequence[str] = ()) -> CiSummary:
        checks = ci_checks.effective_checks(pr.raw.get("statusCheckRollup") or [])
        return ci_checks.summarize(checks, tuple(required_checks))

    def list_comments(self, number: int) -> List[PrComment]:
        """Issue and PR comments through the issues API, which also reports
        ``author_association``."""
        owner, repo = self._owner_repo()
        out = self._api(
            "api", "--paginate", f"repos/{owner}/{repo}/issues/{number}/comments",
            "--jq", ".[] | {user: .user.login, created_at, body, html_url, author_association}",
        )
        comments: List[PrComment] = []
        for line in (out or "").splitlines():
            if not line.strip():
                continue
            c = json.loads(line)
            comments.append(PrComment(
                author=c.get("user") or "",
                created_at=c.get("created_at") or "",
                body=c.get("body") or "",
                url=c.get("html_url"),
                association=c.get("author_association") or "",
            ))
        return comments

    def post_comment(self, number: int, body: str) -> None:
        owner, repo = self._owner_repo()
        self._api("api", f"repos/{owner}/{repo}/issues/{number}/comments", "-X", "POST", "-f", f"body={body}")

    def reopened_at(self, number: int) -> List[str]:
        owner, repo = self._owner_repo()
        out = self._api(
            "api", "--paginate", f"repos/{owner}/{repo}/issues/{number}/events",
            "--jq", '.[] | select(.event == "reopened") | .created_at',
        )
        return [line.strip() for line in (out or "").splitlines() if line.strip()]

    # -- issue dependencies ------------------------------------

    def _owner_repo(self) -> Tuple[str, str]:
        """Owner/name for `gh api` calls, which do not accept --repo."""
        if self._repo:
            owner, _, name = self._repo.partition("/")
            if owner and name:
                return owner, name
            raise ForgeError(f"GitHubForge: cannot split owner/repo from {self._repo!r}")
        full = self.repo_ref().full_name
        owner, _, name = full.partition("/")
        if not owner or not name:
            raise ForgeError("GitHubForge: cannot resolve owner/repo for dependency operations")
        return owner, name

    def list_sub_issues(self, number: int) -> List[int]:
        """Child issue numbers via ``GET .../issues/{n}/sub_issues``."""
        owner, repo = self._owner_repo()
        try:
            out = self._api(
                "api",
                f"repos/{owner}/{repo}/issues/{number}/sub_issues",
                "--paginate",
            )
        except GhError as exc:
            # 404: no sub-issues feature or unknown issue — treat as none.
            msg = str(exc).lower()
            if "404" in msg or "not found" in msg:
                return []
            raise ForgeError(f"GitHub list_sub_issues #{number}: {exc}") from exc
        try:
            items = json.loads(out or "[]")
        except ValueError as exc:
            raise ForgeError(f"GitHub list_sub_issues #{number}: invalid JSON: {exc}") from exc
        if not isinstance(items, list):
            return []
        nums: List[int] = []
        for item in items:
            if isinstance(item, dict) and item.get("number") is not None:
                nums.append(int(item["number"]))
        return sorted(set(nums))

    def blocked_by(self, number: int) -> List[Blocker]:
        owner, repo = self._owner_repo()
        out = self._api(
            "api",
            f"repos/{owner}/{repo}/issues/{number}/dependencies/blocked_by",
            "--paginate",
        )
        try:
            items = json.loads(out or "[]")
        except ValueError as exc:
            raise ForgeError(f"GitHub blocked_by #{number}: invalid JSON: {exc}") from exc
        if isinstance(items, dict):
            items = items.get("blocked_by") or items.get("dependencies") or []
        blockers: List[Blocker] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("number") is None:
                continue
            blockers.append(Blocker(
                number=int(item["number"]),
                state=str(item.get("state") or "open").lower(),
                is_pr="pull_request" in item,
            ))
        return blockers

    def _issue_resource(self, number: int) -> dict:
        """GET repos/.../issues/{n}; GitHub returns PRs here with a pull_request key."""
        owner, repo = self._owner_repo()
        raw = self._api("api", f"repos/{owner}/{repo}/issues/{number}") or "{}"
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ForgeError(f"GitHub issue #{number}: invalid JSON: {exc}") from exc
        if not isinstance(data, dict) or data.get("number") is None:
            raise ForgeError(f"GitHub issue #{number} not found")
        return data

    def _reject_pr_dependency(self, number: int, role: str) -> dict:
        data = self._issue_resource(number)
        if "pull_request" in data:
            raise ForgeError(
                f"GitHub add_blocker: #{number} ({role}) is a pull request; "
                "GitHub issue dependencies are issue-only"
            )
        return data

    def add_blocker(self, number: int, blocker_number: int) -> None:
        # GitHub dependencies are issue-only: no PR numbers, no body-line fallback.
        self._reject_pr_dependency(number, "target")
        blocker = self._reject_pr_dependency(blocker_number, "blocker")
        if any(b.number == blocker_number for b in self.blocked_by(number)):
            return
        issue_id = blocker.get("id")
        if issue_id is None:
            raise ForgeError(f"GitHub issue #{blocker_number} has no numeric id for dependency link")
        owner, repo = self._owner_repo()
        self._api(
            "api",
            f"repos/{owner}/{repo}/issues/{number}/dependencies/blocked_by",
            "-X", "POST", "-F", f"issue_id={int(issue_id)}",
        )

    def pr_diff(self, number: int) -> str:
        return self._call("pr", "diff", str(number))

    def create_pr(self, *, base: str, title: str, body: str = "", head: Optional[str] = None) -> str:
        args = ["pr", "create", "--base", base, "--title", title, "--body", body]
        if head:
            args.extend(["--head", head])
        return self._call(*args).strip()

    def ensure_label(self, name: str, *, color: str = "ededed", description: str = "") -> None:
        args = ["label", "create", name, "--color", color.lstrip("#"), "--force"]
        if description:
            args.extend(["--description", description])
        self._call(*args)

    def ci_logs_failed(self, target: str) -> str:
        return self._call("run", "view", str(target), "--log-failed")

    def ci_rerun_failed(self, target: str) -> None:
        self._call("run", "rerun", str(target), "--failed")
