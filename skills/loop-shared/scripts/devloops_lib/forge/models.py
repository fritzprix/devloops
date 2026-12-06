"""Normalized forge data models.

Fields carry only what devloops reads. GitHub-only fields are Optional and
callers must handle ``None``. Stdlib only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Normalized CI states. A CiSummary.state is always exactly one of these.
CI_SUCCESS = "success"
CI_FAILURE = "failure"
CI_PENDING = "pending"
CI_NONE = "none"


@dataclass(frozen=True)
class RepoRef:
    """A repository address. ``host`` stays None until forge detection."""

    host: Optional[str]
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass
class Issue:
    number: int
    title: str
    url: str
    state: str
    body: str
    labels: Tuple[str, ...] = ()
    assignees: Tuple[str, ...] = ()
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class Blocker:
    """One blocking dependency of an issue or PR.

    ``state`` is the normalized lowercase forge state (``open`` / ``closed``);
    ``is_pr`` says whether the blocker is a pull request rather than an issue.
    """

    number: int
    state: str = "open"
    is_pr: bool = False


@dataclass
class PullRequest:
    number: int
    title: str
    url: str
    head_ref: str
    head_sha: str
    base_ref: str
    is_draft: bool
    author: str
    mergeable: Optional[bool] = None  # None = unknown / forge does not report it
    body: str = ""
    updated_at: str = ""
    labels: Tuple[str, ...] = ()
    merged_at: str = ""  # empty while the PR is not merged
    # Original forge payload, for operations that need the unnormalized shape
    # (e.g. ci_status reading statusCheckRollup on GitHub).
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class CiSummary:
    state: str  # one of CI_SUCCESS / CI_FAILURE / CI_PENDING / CI_NONE
    failing: List[str] = field(default_factory=list)
    pending: List[str] = field(default_factory=list)


@dataclass
class PrComment:
    """One issue or PR conversation comment.

    ``association`` is the author's relation to the repository (GitHub
    ``author_association``: ``OWNER``, ``MEMBER``, ``COLLABORATOR``, ...). It
    is empty on forges that do not report it.
    """

    author: str
    created_at: str
    body: str
    url: Optional[str] = None
    association: str = ""


@dataclass
class AuthStatus:
    ok: bool
    output: str = ""
