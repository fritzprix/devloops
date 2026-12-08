#!/usr/bin/env python3
"""List open issues labelled `approved` that a worker can take now (D-031).

Prints JSON with the candidates first (issues assigned to me first, then the
oldest). Excluded issues are listed separately with the reason.

`approved` is the only approval. An issue without that label is never a
candidate, whoever filed it. An approved issue is excluded when:
- another worker claimed it,
- it has a label in EXCLUDED_LABELS, or someone else is assigned,
- an open PR closes it, or a merged PR closed it and it was not reopened after the merge,
- it is a parent issue (it has sub-issues),
- it has `blocked:owner` without an owner answer, or an open blocker.
A `blocked:owner` issue whose question was answered is a candidate with
`ownerAnswer` set: remove the label and follow that comment. A `decision:owner`
issue is never excluded: the loops continue on the draft.
"""
from __future__ import annotations

import argparse
import json
import sys

from devloops_lib import worker_claims
from devloops_lib import worker_state
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.forge.models import Issue, PullRequest
from devloops_lib.issue_deps import closing_refs, open_blockers
from devloops_lib.markers import BLOCKED_OWNER_LABEL, owner_answer

EXCLUDED_LABELS = frozenset({"wontfix", "duplicate", "invalid", "question", "rejected"})
APPROVED_LABEL = "approved"


def covering_prs(forge: Forge, prs: list[PullRequest], issue_numbers: set[int]) -> dict[int, list[int]]:
    """Issue number -> PR numbers that cover it.

    An open PR always covers the issues it closes. A merged PR covers an open
    issue it closes unless the issue has a `reopened` event after the merge.
    Events are read only for issues with a merged closing PR.
    """
    covering: dict[int, list[int]] = {}
    merged_for: dict[int, list[tuple[int, str]]] = {}
    for pr in prs:
        for ref in closing_refs(pr) & issue_numbers:
            if pr.merged_at:
                merged_for.setdefault(ref, []).append((pr.number, pr.merged_at))
            else:
                covering.setdefault(ref, []).append(pr.number)
    for issue, links in merged_for.items():
        reopened = forge.reopened_at(issue)
        for number, merged_at in links:
            if not any(t > merged_at for t in reopened):
                covering.setdefault(issue, []).append(number)
    return covering


def exclusion_reason(issue: Issue, me: str, covering: dict[int, list[int]], claimed_by: str | None) -> str | None:
    """Why an open issue is not a candidate, from data already read; None when it may be."""
    labels = set(issue.labels)
    if claimed_by:
        return f"claimed by {claimed_by}"
    if APPROVED_LABEL not in labels:
        return f"no '{APPROVED_LABEL}' label"
    if labels & EXCLUDED_LABELS:
        return f"label: {', '.join(sorted(labels & EXCLUDED_LABELS))}"
    if issue.assignees and me not in issue.assignees:
        return f"assigned to {', '.join(issue.assignees)}"
    if issue.number in covering:
        return f"covered by open or merged PR #{', #'.join(map(str, sorted(covering[issue.number])))}"
    return None


def waiting_reason(forge: Forge, issue: Issue, me: str) -> tuple[str | None, dict | None]:
    """(reason, ownerAnswer) for an issue that passed `exclusion_reason`. Reads the forge."""
    children = forge.list_sub_issues(issue.number)
    if children:
        return f"parent issue with sub-issues #{', #'.join(map(str, children))}", None
    answer = None
    if BLOCKED_OWNER_LABEL in issue.labels:
        answer = owner_answer(forge.list_comments(issue.number), me)
        if answer is None:
            return f"{BLOCKED_OWNER_LABEL}: waiting for the owner's answer", None
    blockers = open_blockers(forge, issue.number)
    if blockers:
        return f"blocked by open #{', #'.join(map(str, blockers))}", answer
    return None, answer


def list_candidates(forge: Forge, me: str, worker: str, limit: int = 100) -> tuple[list[dict], list[dict]]:
    """(candidates, excluded) for open `approved` issues; candidates in pick order."""
    claims = worker_claims.load_claims()
    issues = forge.list_issues(state="open", labels=[APPROVED_LABEL], limit=limit)
    prs = forge.list_prs(state="open", limit=100) + forge.list_prs(state="merged", limit=100)
    covering = covering_prs(forge, prs, {i.number for i in issues})

    candidates, excluded = [], []
    for issue in issues:
        claimed = worker_claims.claimed_by_other(claims, f"issue:{issue.number}", worker)
        reason = exclusion_reason(issue, me, covering, claimed)
        answer = None
        if reason is None:
            reason, answer = waiting_reason(forge, issue, me)
        if reason:
            excluded.append({"number": issue.number, "title": issue.title, "reason": reason})
            continue
        candidates.append({
            "number": issue.number,
            "title": issue.title,
            "url": issue.url,
            "labels": sorted(issue.labels),
            "assignedToMe": me in issue.assignees,
            "ownerAnswer": answer,
            "updatedAt": issue.updated_at,
        })
    candidates.sort(key=lambda entry: (not entry["assignedToMe"], entry["number"]))
    excluded.sort(key=lambda entry: entry["number"])
    return candidates, excluded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=100, help="Candidate issues limit (default: 100)")
    parser.add_argument("--worker", default=None, help="Worker name (default: $DEVLOOPS_WORKER or 'worker')")
    args = parser.parse_args(argv)
    from devloops_lib.config import load_config
    from devloops_lib.forge import get_forge

    try:
        forge = get_forge(load_config())
        candidates, excluded = list_candidates(forge, forge.whoami(), worker_state.worker_name(args.worker), args.limit)
    except ForgeError as e:
        sys.stderr.write(f"issue_candidates forge error: {e}\n")
        return 3
    print(json.dumps({"candidates": candidates, "excluded": excluded}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
