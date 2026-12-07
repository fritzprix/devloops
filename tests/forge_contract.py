"""Contract suite that every ``Forge`` implementation must pass.

The GitHub adapter, the Gitea/Forgejo adapter, and the live Forgejo CI job use it.

Exports:
- SEED          shared seed data in raw forge-payload shape
- FakeForge     in-memory ``Forge`` implementation over a copy of SEED
- GhStub        fake subprocess-level ``gh`` runner answering SEED
- ForgeContract pytest-collected mixin defining the contract tests
"""
from __future__ import annotations

import copy
import json
import time
from typing import Any, Dict, List, Optional

from devloops_lib.forge import (
    CI_FAILURE,
    CI_NONE,
    CI_PENDING,
    CI_SUCCESS,
    ForgeError,
)

USER = "tester"
OWNER = "acme"
NAME = "widgets"


def _url(kind: str, number: int) -> str:
    return f"https://github.com/{OWNER}/{NAME}/{kind}/{number}"


SEED: Dict[str, Any] = {
    "user": USER,
    "repo": {"owner": {"login": OWNER}, "name": NAME},
    # gh issue list/view JSON shape
    "issues": [
        {
            "number": 1, "title": "Producer issue", "url": _url("issues", 1),
            "state": "OPEN", "body": "First issue",
            "labels": [{"name": "auto:producer"}, {"name": "validated"}],
            "assignees": [], "createdAt": "2026-01-01T00:00:00Z",
            "updatedAt": "2026-01-02T00:00:00Z",
        },
        {
            "number": 2, "title": "Feature request", "url": _url("issues", 2),
            "state": "OPEN", "body": "Second issue",
            "labels": [{"name": "enhancement"}],
            "assignees": [{"login": USER}], "createdAt": "2026-01-03T00:00:00Z",
            "updatedAt": "2026-01-04T00:00:00Z",
        },
        {
            "number": 3, "title": "Old bug", "url": _url("issues", 3),
            "state": "CLOSED", "body": "Closed already",
            "labels": [{"name": "bug"}],
            "assignees": [], "createdAt": "2025-12-01T00:00:00Z",
            "updatedAt": "2025-12-02T00:00:00Z",
        },
    ],
    # gh pr view JSON shape (list output is the same dicts; extra fields are inert)
    "prs": [
        {
            "number": 10, "title": "My feature", "url": _url("pull", 10),
            "headRefName": "feat/a", "headRefOid": "aaaa1111", "baseRefName": "main",
            "isDraft": False, "mergeable": "CONFLICTING", "updatedAt": "2026-01-05T00:00:00Z",
            "labels": [{"name": "approved"}], "author": {"login": USER},
            "body": "Fixes #1", "closingIssuesReferences": [{"number": 1}],
            "state": "OPEN",
            "statusCheckRollup": [
                {"name": "lint", "conclusion": "FAILURE"},
                {"name": "test", "state": "PENDING"},
                {"name": "build", "conclusion": "SUCCESS"},
            ],
            "commits": [{"committedDate": "2026-01-05T00:00:00Z"}],
        },
        {
            "number": 11, "title": "Their fix", "url": _url("pull", 11),
            "headRefName": "fix/b", "headRefOid": "bbbb2222", "baseRefName": "main",
            "isDraft": False, "mergeable": "MERGEABLE", "updatedAt": "2026-01-06T00:00:00Z",
            "labels": [], "author": {"login": "other"},
            "body": "Their body", "closingIssuesReferences": [],
            "state": "OPEN",
            "statusCheckRollup": [{"name": "test", "conclusion": "SUCCESS"}],
            "commits": [],
        },
        {
            "number": 12, "title": "Draft work", "url": _url("pull", 12),
            "headRefName": "wip/c", "headRefOid": "cccc3333", "baseRefName": "main",
            "isDraft": True, "mergeable": "MERGEABLE", "updatedAt": "2026-01-07T00:00:00Z",
            "labels": [], "author": {"login": USER},
            "body": "WIP", "closingIssuesReferences": [],
            "state": "OPEN", "statusCheckRollup": [], "commits": [],
        },
        {
            "number": 13, "title": "Unknown state", "url": _url("pull", 13),
            "headRefName": "fix/d", "headRefOid": "dddd4444", "baseRefName": "main",
            "isDraft": False, "mergeable": "UNKNOWN", "updatedAt": "2026-01-08T00:00:00Z",
            "labels": [], "author": {"login": "other"},
            "body": "", "closingIssuesReferences": [],
            "state": "OPEN", "statusCheckRollup": [], "commits": [],
        },
        {
            "number": 14, "title": "Merged fix", "url": _url("pull", 14),
            "headRefName": "fix/e", "headRefOid": "eeee5555", "baseRefName": "main",
            "isDraft": False, "mergeable": "UNKNOWN", "updatedAt": "2026-01-09T00:00:00Z",
            "labels": [], "author": {"login": USER},
            "body": "Fixes #3", "closingIssuesReferences": [{"number": 3}],
            "state": "MERGED", "mergedAt": "2026-01-09T00:00:00Z", "statusCheckRollup": [], "commits": [],
        },
    ],
    # Issue and PR conversation comments (GitHub issues-comments REST shape).
    "comments": {
        10: [{"user": {"login": USER}, "created_at": "2026-01-05T01:00:00Z", "body": "hello",
              "html_url": _url("pull", 10) + "#issuecomment-1", "author_association": "OWNER"}],
    },
    # Issue events: issue 2 was closed and reopened.
    "reopened": {2: ["2026-01-04T12:00:00Z"]},
}


class FakeForge:
    """In-memory Forge implementation over a copy of SEED."""

    def __init__(self, auth_ok: bool = True) -> None:
        self.issues = copy.deepcopy(SEED["issues"])
        self.prs = copy.deepcopy(SEED["prs"])
        self.comments = copy.deepcopy(SEED["comments"])
        self.reopened = copy.deepcopy(SEED["reopened"])
        self.labels = {l["name"] for i in self.issues + self.prs for l in i["labels"]}
        self._auth_ok = auth_ok
        self._next_issue = 100
        # blocked-by dependencies, raw forge-payload shape.
        # Issue 1 is blocked by open issue 2; PR 10 is blocked by open PR 11.
        self.dependencies: Dict[int, List[Dict[str, Any]]] = {
            1: [dict(self.issues[1])],
            10: [dict(self.prs[1], pull_request={"url": _url("pull", 11)})],
        }

    def _issue(self, number: int) -> Dict[str, Any]:
        for i in self.issues:
            if i["number"] == number:
                return i
        raise ForgeError(f"issue {number} not found")

    def _pr(self, number: int) -> Dict[str, Any]:
        for p in self.prs:
            if p["number"] == number:
                return p
        raise ForgeError(f"pr {number} not found")

    def whoami(self) -> str:
        return SEED["user"]

    def repo_ref(self):
        from devloops_lib.forge.models import RepoRef
        return RepoRef(host=None, owner=OWNER, name=NAME)

    def auth_check(self):
        from devloops_lib.forge.models import AuthStatus
        return AuthStatus(ok=self._auth_ok, output="ok" if self._auth_ok else "not logged in")

    def list_issues(self, state: str = "open", labels=None, limit: int = 100):
        from devloops_lib.forge.models import Issue
        out = []
        for i in self.issues:
            if state != "all" and i["state"].lower() != state.lower():
                continue
            names = {l["name"] for l in i["labels"]}
            if labels and not set(labels) <= names:
                continue
            out.append(Issue(
                number=i["number"], title=i["title"], url=i["url"],
                state=i["state"].lower(), body=i["body"],
                labels=tuple(l["name"] for l in i["labels"]),
                assignees=tuple(a["login"] for a in i["assignees"]),
                created_at=i["createdAt"], updated_at=i["updatedAt"],
            ))
            if len(out) >= limit:
                break
        return out

    def get_issue(self, number: int):
        return [i for i in self.list_issues(state="all") if i.number == number][0]

    def create_issue(self, title: str, body: str, labels=()) -> str:
        number = self._next_issue
        self._next_issue += 1
        self.issues.append({
            "number": number, "title": title, "url": _url("issues", number),
            "state": "OPEN", "body": body,
            "labels": [{"name": l} for l in labels], "assignees": [],
            "createdAt": "2026-02-01T00:00:00Z", "updatedAt": "2026-02-01T00:00:00Z",
        })
        return _url("issues", number)

    def update_issue_body(self, number: int, body: str) -> None:
        self._issue(number)["body"] = body

    def add_labels(self, number: int, names) -> None:
        issue = self._issue(number)
        existing = {l["name"] for l in issue["labels"]}
        for name in names:
            if name not in existing:
                issue["labels"].append({"name": name})

    def remove_labels(self, number: int, names) -> None:
        issue = self._issue(number)
        issue["labels"] = [l for l in issue["labels"] if l["name"] not in set(names)]

    def add_assignee(self, number: int, login: str) -> None:
        assignees = self._issue(number)["assignees"]
        if not any(a["login"] == login for a in assignees):
            assignees.append({"login": login})

    def list_prs(self, state: str = "open", author: Optional[str] = None, limit: int = 100):
        from devloops_lib.forge import GitHubForge
        out = []
        for p in self.prs:
            if state != "all" and p["state"].lower() != state.lower():
                continue
            if author and p["author"]["login"] != author:
                continue
            out.append(GitHubForge._parse_pr(p))
            if len(out) >= limit:
                break
        return out

    def get_pr(self, number: int):
        from devloops_lib.forge import GitHubForge
        return GitHubForge._parse_pr(self._pr(number))

    def ci_status(self, pr, *, required_checks=()):
        from devloops_lib import ci_checks
        return ci_checks.summarize(ci_checks.effective_checks(pr.raw.get("statusCheckRollup") or []),
                                   tuple(required_checks))

    def list_comments(self, number: int):
        from devloops_lib.forge.models import PrComment
        self._get_any(number)
        return [PrComment(author=c["user"]["login"], created_at=c["created_at"], body=c["body"],
                          url=c["html_url"], association=c.get("author_association", ""))
                for c in self.comments.get(number, [])]

    def post_comment(self, number: int, body: str) -> None:
        self._get_any(number)
        self.comments.setdefault(number, []).append({
            "user": {"login": SEED["user"]}, "created_at": "2026-02-02T00:00:00Z", "body": body,
            "html_url": _url("issues", number) + "#issuecomment-new", "author_association": "OWNER",
        })

    def reopened_at(self, number: int):
        return list(self.reopened.get(number, []))

    def list_labels(self):
        return sorted(self.labels)

    def ensure_label(self, name: str, *, color: str = "ededed", description: str = "") -> None:
        self.labels.add(name)

    def merge_pr(self, number: int, expected_head_sha: str) -> None:
        if not expected_head_sha or not expected_head_sha.strip():
            raise ForgeError("merge_pr requires a non-empty expected_head_sha")
        pr = self._pr(number)
        if pr["headRefOid"] != expected_head_sha:
            raise ForgeError(
                f"head mismatch on PR #{number}: expected {expected_head_sha}, got {pr['headRefOid']}"
            )
        pr["state"] = "MERGED"

    # -- issue dependencies  ------------------------------------

    def _get_any(self, number: int) -> Dict[str, Any]:
        try:
            return self._issue(number)
        except ForgeError:
            return self._pr(number)

    def blocked_by(self, number: int):
        from devloops_lib.forge.models import Blocker
        return [
            Blocker(
                number=d["number"],
                state=str(d.get("state", "open")).lower(),
                is_pr="pull_request" in d,
            )
            for d in self.dependencies.get(number, [])
        ]

    def list_sub_issues(self, number: int):
        # Seed: issue 1 is a parent of issue 2 when present in SEED.
        children = getattr(self, "sub_issues", None) or {}
        return list(children.get(number, []))

    def add_blocker(self, number: int, blocker_number: int) -> None:
        self._get_any(number)  # unknown target raises ForgeError
        blocker = self._get_any(blocker_number)  # unknown blocker raises ForgeError
        deps = self.dependencies.setdefault(number, [])
        if any(d["number"] == blocker_number for d in deps):
            return
        item = dict(blocker)
        if any(p["number"] == blocker_number for p in self.prs):
            item.setdefault("pull_request", {"url": _url("pull", blocker_number)})
        deps.append(item)


class GhStub:
    """Fake subprocess-level gh runner answering SEED; records every argv."""

    def __init__(self, auth_ok: bool = True) -> None:
        self.issues = copy.deepcopy(SEED["issues"])
        self.prs = copy.deepcopy(SEED["prs"])
        self.comments = copy.deepcopy(SEED["comments"])
        self.reopened = copy.deepcopy(SEED["reopened"])
        self.auth_ok = auth_ok
        self.args_log: List[List[str]] = []
        # Repository-level label set (G5.1): gh rejects --remove-label for
        # labels the repository does not have; the double mirrors that.
        self.repo_labels = {l["name"] for i in self.issues for l in i["labels"]}
        self.repo_labels |= {l["name"] for p in self.prs for l in p["labels"]}
        self._next_issue = 100
        # blocked-by dependencies, raw GitHub REST shape.
        self.dependencies: Dict[int, List[Dict[str, Any]]] = {
            1: [copy.deepcopy(self.issues[1])],
            10: [dict(copy.deepcopy(self.prs[1]), pull_request={"url": _url("pull", 11)})],
        }
        # parent/sub-issue relationships (GET .../sub_issues).
        self.sub_issues: Dict[int, List[Dict[str, Any]]] = {}
        # repo merge method and merge-queue simulation.
        self.default_merge_method = "MERGE"
        self.queue_merges = False

    def run(self, args: List[str]) -> str:
        self.args_log.append(list(args))
        argv = [a for a in args if not a.startswith("-")]
        head = tuple(argv[:2]) if argv else ()
        if head == ("api", "user"):
            return SEED["user"] + "\n"
        if head == ("repo", "view"):
            if "--repo" in args:
                raise ForgeError("unknown flag: --repo")
            repo = copy.deepcopy(SEED["repo"])
            repo["viewerDefaultMergeMethod"] = self.default_merge_method
            return json.dumps(repo)
        if head == ("label", "list"):
            return json.dumps([{"name": n} for n in sorted(self.repo_labels)])
        if head == ("label", "create"):
            self.repo_labels.add(argv[2])
            return ""
        if head == ("auth", "status"):
            if not self.auth_ok:
                raise ForgeError("gh auth status failed (code 1): not logged in")
            return "github.com\n  Logged in to github.com account tester\n"
        if head == ("issue", "list"):
            return json.dumps(self._issue_list(args))
        if head == ("issue", "view"):
            number = int(argv[2])
            return json.dumps(self._find_issue(number))
        if head == ("issue", "create"):
            return self._issue_create(args)
        if head == ("issue", "edit"):
            return self._issue_edit(argv[2], args)
        if head == ("pr", "list"):
            return json.dumps(self._pr_list(args))
        if head == ("pr", "view"):
            return json.dumps(self._find_pr(int(argv[2])))
        if head == ("pr", "merge"):
            return self._pr_merge(argv[2], args)
        if len(argv) > 1 and argv[0] == "api" and argv[1].startswith("repos/"):
            return self._api_repo(argv[1], args)
        raise ForgeError(f"unexpected gh args: {args}")

    # -- helpers ----------------------------------------------------------

    def _find_issue(self, number: int) -> Dict[str, Any]:
        for i in self.issues:
            if i["number"] == number:
                return i
        raise ForgeError(f"issue {number} not found")

    def _find_pr(self, number: int) -> Dict[str, Any]:
        for p in self.prs:
            if p["number"] == number:
                return p
        raise ForgeError(f"pr {number} not found")

    def _opt(self, args: List[str], flag: str) -> Optional[str]:
        if flag in args:
            idx = args.index(flag)
            if idx + 1 < len(args):
                return args[idx + 1]
        return None

    def _opts(self, args: List[str], flag: str) -> List[str]:
        return [args[i + 1] for i, a in enumerate(args) if a == flag and i + 1 < len(args)]

    def _issue_list(self, args: List[str]) -> List[Dict[str, Any]]:
        state = self._opt(args, "--state") or "open"
        labels = set(self._opts(args, "--label"))
        out = []
        for i in self.issues:
            if state != "all" and i["state"].lower() != state.lower():
                continue
            if labels and not labels <= {l["name"] for l in i["labels"]}:
                continue
            out.append(i)
        return out

    def _issue_create(self, args: List[str]) -> str:
        number = self._next_issue
        self._next_issue += 1
        self.issues.append({
            "number": number, "title": self._opt(args, "--title") or "",
            "url": _url("issues", number), "state": "OPEN",
            "body": self._opt(args, "--body") or "",
            "labels": [{"name": l} for l in self._opts(args, "--label")],
            "assignees": [], "createdAt": "2026-02-01T00:00:00Z",
            "updatedAt": "2026-02-01T00:00:00Z",
        })
        return _url("issues", number) + "\n"

    def _issue_edit(self, number_s: str, args: List[str]) -> str:
        issue = self._find_issue(int(number_s))
        body = self._opt(args, "--body")
        if body is not None:
            issue["body"] = body
        for name in self._opts(args, "--add-label"):
            if name not in {l["name"] for l in issue["labels"]}:
                issue["labels"].append({"name": name})
        for name in self._opts(args, "--remove-label"):
            if name not in self.repo_labels:
                raise ForgeError(f"label '{name}' does not exist in repository")
            issue["labels"] = [l for l in issue["labels"] if l["name"] != name]
        assignee = self._opt(args, "--add-assignee")
        if assignee and not any(a["login"] == assignee for a in issue["assignees"]):
            issue["assignees"].append({"login": assignee})
        return json.dumps({"url": issue["url"]})

    def _pr_list(self, args: List[str]) -> List[Dict[str, Any]]:
        state = self._opt(args, "--state") or "open"
        author = self._opt(args, "--author")
        return [
            p for p in self.prs
            if (state == "all" or p["state"].lower() == state.lower())
            and (not author or p["author"]["login"] == author)
        ]

    def _pr_merge(self, number_s: str, args: List[str]) -> str:
        if not any(flag in args for flag in ("--merge", "--squash", "--rebase")):
            raise ForgeError("--merge, --rebase, or --squash required when not running interactively")
        pr = self._find_pr(int(number_s))
        if pr["state"] == "MERGED":
            return ""
        expected = self._opt(args, "--match-head-commit")
        if expected and pr["headRefOid"] != expected:
            raise ForgeError(
                f"head commit {pr['headRefOid']} does not match --match-head-commit {expected}"
            )
        if self.queue_merges:
            return ""
        pr["state"] = "MERGED"
        return ""

    def _issue_id(self, number: int) -> int:
        return 10000 + number

    def _find_issue_or_pr(self, number: int) -> Dict[str, Any]:
        """GitHub issues API returns PRs too, with a pull_request field."""
        try:
            return dict(self._find_issue(number))
        except ForgeError:
            item = dict(self._find_pr(number))
            item.setdefault("pull_request", {"url": item["url"]})
            return item

    def _api_repo(self, path: str, args: List[str]) -> str:
        parts = path.split("/")
        if len(parts) >= 5 and parts[0] == "repos" and parts[3] == "issues":
            number = int(parts[4])
            if len(parts) == 5:
                item = self._find_issue_or_pr(number)
                item.setdefault("id", self._issue_id(number))
                return json.dumps(item)
            if parts[5] == "dependencies":
                if "-X" in args and "POST" in args:
                    # Match verified GitHub API: PR numbers are refused (422).
                    if any(p["number"] == number for p in self.prs):
                        raise ForgeError("HTTP 422: Source issue may only be an issue")
                    issue_id = None
                    for a in args:
                        if a.startswith("issue_id="):
                            issue_id = int(a[len("issue_id="):])
                    deps = self.dependencies.setdefault(number, [])
                    for item in self.issues + self.prs:
                        if self._issue_id(item["number"]) == issue_id:
                            if any(p["number"] == item["number"] for p in self.prs):
                                raise ForgeError("HTTP 422: Target issue may only be an issue")
                            if item["number"] not in [d["number"] for d in deps]:
                                deps.append(copy.deepcopy(item))
                            break
                    return json.dumps(deps)
                return json.dumps(self.dependencies.get(number, []))
            if parts[5] == "sub_issues":
                return json.dumps(self.sub_issues.get(number, []))
            if parts[5] == "comments":
                self._find_issue_or_pr(number)
                if "POST" in args:
                    body = next(a[len("body="):] for a in args if a.startswith("body="))
                    self.comments.setdefault(number, []).append({
                        "user": {"login": SEED["user"]}, "created_at": "2026-02-02T00:00:00Z", "body": body,
                        "html_url": _url("issues", number) + "#issuecomment-new", "author_association": "OWNER",
                    })
                    return "{}"
                # The adapter asks `--jq` for one object per line.
                return "".join(json.dumps({"user": c["user"]["login"], "created_at": c["created_at"],
                                           "body": c["body"], "html_url": c["html_url"],
                                           "author_association": c["author_association"]}) + "\n"
                               for c in self.comments.get(number, []))
            if parts[5] == "events":
                return "".join(at + "\n" for at in self.reopened.get(number, []))
        raise ForgeError(f"unexpected gh api path: {path}")


class ForgeContract:
    """Mixin defining the contract every Forge implementation must pass.

    Subclasses implement ``make_forge`` and ``auth_failure_forge``; optionally
    ``label_edit_commands`` exposes recorded raw commands to assert the label
    operations never send a full replacement set.
    """

    def setup_method(self) -> None:
        self.forge = self.make_forge()

    def make_forge(self):  # pragma: no cover
        raise NotImplementedError

    def auth_failure_forge(self):  # pragma: no cover
        raise NotImplementedError

    def label_edit_commands(self) -> List[List[str]]:
        return []

    # -- identity / repository -------------------------------------------

    def test_whoami(self):
        assert self.forge.whoami() == USER

    def test_repo_ref(self):
        ref = self.forge.repo_ref()
        assert (ref.owner, ref.name, ref.full_name) == (OWNER, NAME, f"{OWNER}/{NAME}")

    def test_auth_check_ok(self):
        assert self.forge.auth_check().ok is True

    def test_auth_check_failure(self):
        assert self.auth_failure_forge().auth_check().ok is False

    # -- issues -----------------------------------------------------------

    def test_list_issues_open_only(self):
        numbers = {i.number for i in self.forge.list_issues()}
        assert numbers == {1, 2}

    def test_list_issues_state_all(self):
        numbers = {i.number for i in self.forge.list_issues(state="all")}
        assert numbers == {1, 2, 3}

    def test_list_issues_label_filter(self):
        issues = self.forge.list_issues(labels=["auto:producer"])
        assert [i.number for i in issues] == [1]
        assert issues[0].labels == ("auto:producer", "validated")
        assert issues[0].assignees == ()

    def test_get_issue(self):
        issue = self.forge.get_issue(2)
        assert issue.title == "Feature request"
        assert issue.state == "open"
        assert issue.updated_at == "2026-01-04T00:00:00Z"
        assert issue.assignees == (USER,)

    def test_create_issue_persists(self):
        url = self.forge.create_issue("New one", "body text", ["bug", "triage"])
        assert isinstance(url, str) and url
        created = [i for i in self.forge.list_issues() if i.title == "New one"]
        assert len(created) == 1
        assert set(created[0].labels) >= {"bug", "triage"}

    def test_update_issue_body(self):
        self.forge.update_issue_body(1, "new body")
        assert self.forge.get_issue(1).body == "new body"

    def test_add_labels_is_additive(self):
        self.forge.add_labels(1, ["extra"])
        assert set(self.forge.get_issue(1).labels) == {"auto:producer", "validated", "extra"}

    def test_remove_labels_is_subtractive(self):
        self.forge.remove_labels(1, ["validated"])
        assert set(self.forge.get_issue(1).labels) == {"auto:producer"}

    def test_label_ops_never_replace_set(self):
        self.forge.add_labels(1, ["extra"])
        self.forge.remove_labels(1, ["validated"])
        for cmd in self.label_edit_commands():
            assert "--label" not in cmd

    def test_add_assignee(self):
        self.forge.add_assignee(1, USER)
        assert self.forge.get_issue(1).assignees == (USER,)

    # -- pull requests ----------------------------------------------------

    def test_list_prs_and_author_filter(self):
        assert {p.number for p in self.forge.list_prs()} == {10, 11, 12, 13}
        assert {p.number for p in self.forge.list_prs(author=USER)} == {10, 12}

    def test_get_pr_normalized(self):
        pr = self.forge.get_pr(10)
        assert (pr.head_ref, pr.head_sha, pr.base_ref) == ("feat/a", "aaaa1111", "main")
        assert pr.is_draft is False
        assert pr.mergeable is False  # CONFLICTING
        assert pr.author == USER
        assert pr.labels == ("approved",)
        assert pr.merged_at == ""

    def test_mergeable_unknown_is_none(self):
        assert self.forge.get_pr(13).mergeable is None
        assert self.forge.get_pr(11).mergeable is True

    def test_ci_status_failure_and_pending(self):
        ci = self.forge.ci_status(self.forge.get_pr(10))
        assert ci.state == CI_FAILURE
        assert ci.failing == ["lint"]
        assert ci.pending == ["test"]

    def test_ci_status_success(self):
        assert self.forge.ci_status(self.forge.get_pr(11)).state == CI_SUCCESS

    def test_ci_status_none(self):
        assert self.forge.ci_status(self.forge.get_pr(12)).state == CI_NONE

    def test_ci_status_required_checks_only(self):
        pr = self.forge.get_pr(10)
        assert self.forge.ci_status(pr, required_checks=["build"]).state == CI_SUCCESS
        assert self.forge.ci_status(pr, required_checks=["test"]).state == CI_PENDING
        assert self.forge.ci_status(pr, required_checks=["missing"]).state == CI_PENDING

    def test_list_merged_prs(self):
        merged = self.forge.list_prs(state="merged")
        assert [p.number for p in merged] == [14]
        assert merged[0].merged_at.startswith("2026-01-09")

    def test_comments_roundtrip_on_pr_and_issue(self):
        before = self.forge.list_comments(10)
        assert [c.body for c in before] == ["hello"]
        assert before[0].author == USER
        self.forge.post_comment(10, "worker-loop: note")
        after = self.forge.list_comments(10)
        assert len(after) == len(before) + 1
        assert after[-1].body == "worker-loop: note"
        self.forge.post_comment(2, "pm-loop: close-complete")
        assert [c.body for c in self.forge.list_comments(2)] == ["pm-loop: close-complete"]

    def test_reopened_at(self):
        assert self.forge.reopened_at(1) == []
        assert [t[:10] for t in self.forge.reopened_at(2)] == ["2026-01-04"]

    def test_labels_list_and_ensure(self):
        assert "approved" in self.forge.list_labels()
        self.forge.ensure_label("blocked:owner", description="Work is stopped until the owner acts")
        assert "blocked:owner" in self.forge.list_labels()

    # -- issue dependencies  -------------------------------------
    # Self-contained: every binding (in-memory fakes and the live server)
    # numbers its items differently, so these tests create their own
    # dependencies instead of reading seeded ones.

    def test_blocked_by_empty_when_no_dependencies(self):
        assert self.forge.blocked_by(2) == []

    def test_add_blocker_issue_number_and_read_back(self):
        self.forge.add_blocker(2, 1)  # open issue 1 blocks issue 2
        assert [(b.number, b.state, b.is_pr) for b in self.forge.blocked_by(2)] == [(1, "open", False)]
        self.forge.add_blocker(2, 1)  # safe to call twice
        assert len([b for b in self.forge.blocked_by(2) if b.number == 1]) == 1

    def supports_pr_dependencies(self) -> bool:
        """GitHub issue dependencies are issue-only."""
        return self.forge.__class__.__name__ != "GitHubForge"

    def test_add_blocker_pr_number(self):
        numbers = sorted(p.number for p in self.forge.list_prs())
        assert len(numbers) >= 2
        target, blocker = numbers[0], numbers[1]
        if not self.supports_pr_dependencies():
            import pytest
            with pytest.raises(ForgeError, match="pull request|may only be an issue|issue-only"):
                self.forge.add_blocker(target, blocker)
            return
        self.forge.add_blocker(target, blocker)
        blockers = {b.number: b for b in self.forge.blocked_by(target)}
        assert blockers[blocker].state == "open"
        assert blockers[blocker].is_pr is True

    def test_add_blocker_closed_blocker_state(self):
        self.forge.add_blocker(2, 3)  # closed issue 3 blocks issue 2
        assert [b.state for b in self.forge.blocked_by(2) if b.number == 3] == ["closed"]

    # -- pull request merge  ------------------------------------

    def _pick_mergeable_pr(self, timeout: float = 60.0, interval: float = 2.0):
        """The first open mergeable PR, waiting for the forge's mergeability check.

        Live Gitea/Forgejo compute mergeability asynchronously after a PR is
        created, so right after seeding every PR can still read mergeable=False.
        Polling for the computation removes that race; an in-memory forge answers
        on the first read and never sleeps.
        """
        deadline = time.monotonic() + timeout
        while True:
            open_prs = self.forge.list_prs(state="open")
            mergeable = [p for p in open_prs if p.mergeable is True and not p.is_draft]
            if mergeable:
                return mergeable[0]
            if time.monotonic() >= deadline:
                assert mergeable, f"expected at least one open mergeable PR, got {open_prs}"
            time.sleep(interval)

    def _merge_with_transient_retry(self, pr, attempts: int = 3) -> None:
        """Merge at the head, retrying the transient 405 the live forges answer
        while their async mergeability check is still converging
        ("Please try again later"). Any other error fails at once."""
        for attempt in range(attempts):
            try:
                self.forge.merge_pr(pr.number, pr.head_sha)
                return
            except ForgeError as e:
                if attempt + 1 >= attempts or "Please try again later" not in str(e):
                    raise
                time.sleep(2.0)

    def test_merge_pr_rejects_mismatched_head_sha(self):
        import pytest

        open_prs = self.forge.list_prs(state="open")
        assert open_prs, "expected at least one open PR"
        pr = open_prs[0]
        with pytest.raises(ForgeError):
            self.forge.merge_pr(pr.number, "0000000000000000")
        assert any(p.number == pr.number for p in self.forge.list_prs(state="open"))

    def test_merge_pr_merges_when_head_sha_matches(self):
        pr = self._pick_mergeable_pr()
        self._merge_with_transient_retry(pr)
        assert all(p.number != pr.number for p in self.forge.list_prs(state="open"))
