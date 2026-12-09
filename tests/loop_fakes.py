"""In-memory forge for the loop decider tests, built on the normalized models.

`LoopForge` keeps PRs, issues, comments, and raw CI rollups, and computes
`ci_status` with the real `ci_checks` code, so the tests exercise the same CI
path as the GitHub adapter.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from devloops_lib import ci_checks
from devloops_lib.forge.base import ForgeError
from devloops_lib.forge.models import Blocker, Issue, PrComment, PullRequest

ME = "owner"
HEAD = "2937839c345e8cc8ee512df98dff5d0d4f510aa6"
OLD = "ba0de919c8d21494b90ac31e3b151dfabe2422e7"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def rollup(name: str) -> list:
    """A recorded `statusCheckRollup`: failed, green, green_matrix, running, running_one, skipped."""
    return json.loads((FIXTURES / f"rollup_{name}.json").read_text(encoding="utf-8"))


def comment(at: str, body: str, author: str = ME, association: str = "OWNER") -> PrComment:
    return PrComment(author=author, created_at=at, body=body, url=f"https://example.invalid/{at}",
                     association=association)


def marked(at: str, text: str, extra: str = "", author: str = ME) -> PrComment:
    return comment(at, f"<!-- {text} -->\n\nbody\n{extra}", author)


def verdict(at: str, kind: str, head: str = HEAD, rnd: int = 1) -> PrComment:
    return marked(at, f"gatekeeper-loop: verdict={kind} round={rnd} head={head}")


def response(at: str, rnd: int = 1, lines: str = "") -> PrComment:
    return marked(at, f"worker-loop: response round={rnd} head={HEAD}", lines)


def ask_owner(at: str, head: str = HEAD, rnd: int = 1) -> PrComment:
    return marked(at, f"gatekeeper-loop: ask-owner round={rnd} head={head}")


def make_pr(number: int = 7, *, labels: Sequence[str] = (), mergeable: Optional[bool] = True,
            draft: bool = False, head: str = HEAD, body: str = "Fixes #1", author: str = ME,
            branch: str = "fix/thing-1", checks: Optional[list] = None, merged_at: str = "",
            base: str = "main") -> PullRequest:
    return PullRequest(number=number, title=f"PR {number}", url=f"https://example.invalid/pull/{number}",
                       head_ref=branch, head_sha=head, base_ref=base, is_draft=draft, author=author,
                       mergeable=mergeable, body=body, labels=tuple(labels), merged_at=merged_at,
                       raw={"statusCheckRollup": rollup("green") if checks is None else checks})


def make_issue(number: int, *, labels: Sequence[str] = ("approved",), state: str = "open",
               assignees: Sequence[str] = (), title: str = "", body: str = "") -> Issue:
    return Issue(number=number, title=title or f"Issue {number}", url=f"https://example.invalid/issues/{number}",
                 state=state, body=body, labels=tuple(labels), assignees=tuple(assignees),
                 created_at="2026-11-01T00:00:00Z", updated_at="2026-11-01T00:00:00Z")


class LoopForge:
    def __init__(self, prs: Sequence[PullRequest] = (), issues: Sequence[Issue] = (), me: str = ME) -> None:
        self.me = me
        self.prs: Dict[int, PullRequest] = {p.number: p for p in prs}
        self.pr_state: Dict[int, str] = {p.number: ("merged" if p.merged_at else "open") for p in prs}
        self.issues: Dict[int, Issue] = {i.number: i for i in issues}
        self.comments: Dict[int, List[PrComment]] = {}
        self.blockers: Dict[int, List[Blocker]] = {}
        self.behind: Dict[int, int] = {}  # PR numbers whose head is behind the base
        self.sub_issues: Dict[int, List[int]] = {}
        self.reopened: Dict[int, List[str]] = {}
        self.labels: set = set()
        self.merged: List[tuple] = []
        self.created: List[dict] = []
        self.fail: set = set()  # numbers whose lookups raise ForgeError
        self._clock = 0

    # -- identity
    def whoami(self) -> str:
        return self.me

    # -- issues
    def list_issues(self, state: str = "open", labels=None, limit: int = 100) -> List[Issue]:
        out = [i for i in sorted(self.issues.values(), key=lambda i: i.number)
               if (state == "all" or i.state == state) and set(labels or ()) <= set(i.labels)]
        return out[:limit]

    def get_issue(self, number: int) -> Issue:
        if number not in self.issues:
            raise ForgeError(f"issue {number} not found")
        return self.issues[number]

    def create_issue(self, title: str, body: str, labels: Sequence[str] = ()) -> str:
        number = 100 + len(self.created)
        self.created.append({"number": number, "title": title, "body": body, "labels": list(labels)})
        self.issues[number] = make_issue(number, labels=labels, title=title, body=body)
        return f"https://example.invalid/issues/{number}"

    def update_issue_body(self, number: int, body: str) -> None:
        self.issues[number] = replace(self.get_issue(number), body=body)

    def _relabel(self, number: int, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        if number in self.prs:
            pr = self.prs[number]
            names = [n for n in pr.labels if n not in remove] + [n for n in add if n not in pr.labels]
            self.prs[number] = replace(pr, labels=tuple(names))
        else:
            issue = self.get_issue(number)
            names = [n for n in issue.labels if n not in remove] + [n for n in add if n not in issue.labels]
            self.issues[number] = replace(issue, labels=tuple(names))

    def add_labels(self, number: int, names: Sequence[str]) -> None:
        self._relabel(number, add=names)

    def remove_labels(self, number: int, names: Sequence[str]) -> None:
        self._relabel(number, remove=names)

    def list_labels(self) -> List[str]:
        return sorted(self.labels)

    def ensure_label(self, name: str, *, color: str = "ededed", description: str = "") -> None:
        self.labels.add(name)

    # -- pull requests
    def list_prs(self, state: str = "open", author: Optional[str] = None, limit: int = 100) -> List[PullRequest]:
        out = [p for n, p in sorted(self.prs.items())
               if (state == "all" or self.pr_state[n] == state) and (not author or p.author == author)]
        return out[:limit]

    def get_pr(self, number: int) -> PullRequest:
        if number in self.fail:
            raise ForgeError(f"HTTP 504 for #{number}")
        if number not in self.prs:
            raise ForgeError(f"pr {number} not found")
        return self.prs[number]

    def ci_status(self, pr: PullRequest, *, required_checks: Sequence[str] = ()):
        return ci_checks.summarize(ci_checks.effective_checks(pr.raw.get("statusCheckRollup") or []),
                                   tuple(required_checks))

    def behind_by(self, pr: PullRequest) -> Optional[int]:
        return self.behind.get(pr.number, 0)

    def merge_pr(self, number: int, expected_head_sha: str) -> None:
        pr = self.get_pr(number)
        if pr.head_sha != expected_head_sha:
            raise ForgeError(f"head mismatch on #{number}")
        self.pr_state[number] = "merged"
        self.merged.append((number, expected_head_sha))

    # -- comments
    def list_comments(self, number: int) -> List[PrComment]:
        if number in self.fail:
            raise ForgeError(f"HTTP 504 for #{number}")
        return list(self.comments.get(number, []))

    def post_comment(self, number: int, body: str) -> None:
        self._clock += 1
        self.comments.setdefault(number, []).append(comment(f"2026-12-01T00:00:{self._clock:02d}Z", body, self.me))

    def reopened_at(self, number: int) -> List[str]:
        return list(self.reopened.get(number, []))

    # -- dependencies
    def blocked_by(self, number: int) -> List[Blocker]:
        return list(self.blockers.get(number, []))

    def add_blocker(self, number: int, blocker_number: int) -> None:
        state = self.issues[blocker_number].state if blocker_number in self.issues else "open"
        if all(b.number != blocker_number for b in self.blockers.get(number, [])):
            self.blockers.setdefault(number, []).append(Blocker(blocker_number, state))

    def list_sub_issues(self, number: int) -> List[int]:
        return list(self.sub_issues.get(number, []))
