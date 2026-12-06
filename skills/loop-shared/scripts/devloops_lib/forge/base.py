"""Forge protocol: the seam every forge adapter implements.

Rules every implementation must honor:
- Label operations are additive/subtractive; never replace the full label set.
- Forge-specific fields stay Optional on the models; callers handle ``None``.
- The protocol carries only operations devloops reads today; new forges must
  pass the contract suite in ``tests/forge_contract.py``.
"""
from __future__ import annotations

from typing import List, Optional, Protocol, Sequence

from devloops_lib.forge.models import (
    AuthStatus,
    Blocker,
    CiSummary,
    Issue,
    PrComment,
    PullRequest,
    RepoRef,
)
from devloops_lib.gh import GhError

# One error type across forges. The GitHub adapter raises GhError.
ForgeError = GhError

__all__ = [
    "Forge",
    "ForgeError",
    "AuthStatus",
    "Blocker",
    "CiSummary",
    "Issue",
    "PrComment",
    "PullRequest",
    "RepoRef",
]


class Forge(Protocol):
    """Operations devloops performs against a git forge."""

    # identity / repository
    def whoami(self) -> str: ...

    def repo_ref(self) -> RepoRef: ...

    def auth_check(self) -> AuthStatus: ...

    # issues
    def list_issues(
        self,
        state: str = "open",
        labels: Optional[Sequence[str]] = None,
        limit: int = 100,
    ) -> List[Issue]: ...

    def get_issue(self, number: int) -> Issue: ...

    def create_issue(self, title: str, body: str, labels: Sequence[str] = ()) -> str: ...

    def update_issue_body(self, number: int, body: str) -> None: ...

    def add_labels(self, number: int, names: Sequence[str]) -> None: ...

    def remove_labels(self, number: int, names: Sequence[str]) -> None: ...

    def list_labels(self) -> List[str]: ...

    def ensure_label(self, name: str, *, color: str = "ededed", description: str = "") -> None: ...

    def add_assignee(self, number: int, login: str) -> None: ...

    # pull requests
    def list_prs(
        self,
        state: str = "open",
        author: Optional[str] = None,
        limit: int = 100,
    ) -> List[PullRequest]: ...

    def get_pr(self, number: int) -> PullRequest: ...

    # Commits on the PR's base branch that its head does not have, or ``None``
    # when the forge cannot answer. The `rebase` rule needs a count above zero.
    def behind_by(self, pr: PullRequest) -> Optional[int]: ...

    # CI of the PR head, judged by ``devloops_lib.ci_checks.summarize``.
    def ci_status(self, pr: PullRequest, *, required_checks: Sequence[str] = ()) -> CiSummary: ...

    # Merge only when the head is ``expected_head_sha``; raise ForgeError otherwise.
    def merge_pr(self, number: int, expected_head_sha: str) -> None: ...

    # comments: one operation for issues and PRs, oldest first.
    def list_comments(self, number: int) -> List[PrComment]: ...

    def post_comment(self, number: int, body: str) -> None: ...

    # ISO times of the "reopened" events of an issue, oldest first.
    def reopened_at(self, number: int) -> List[str]: ...

    # issue dependencies. Gitea/Forgejo accept issue and PR numbers.
    # GitHub's API is issue-only: add_blocker raises ForgeError when either
    # number is a pull request. Unknown numbers raise.
    def blocked_by(self, number: int) -> List[Blocker]: ...

    def add_blocker(self, number: int, blocker_number: int) -> None: ...

    # Sub-issues. Returns child issue numbers; empty when none or
    # the forge has no sub-issue support.
    def list_sub_issues(self, number: int) -> List[int]: ...
