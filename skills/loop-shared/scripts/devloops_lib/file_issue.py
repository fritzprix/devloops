#!/usr/bin/env python3
"""File producer findings as issues, with fingerprint duplicate checks and a cap.

A finding is `{"task", "key", "title", "body"}`. Its fingerprint is
sha256(task + key). The issue body ends with `<!-- producer:fp=HEX -->`. A
finding whose fingerprint is in any issue (open or closed) is skipped. New
issues get `auto:producer` and `auto:<task>`, never `approved` or `validated`.

Usage:
  file_issue.py --task T --key K --title TITLE --body-file F [--create]
  file_issue.py --task T --findings FILE_OR_JSON [--create] [--max-new N]
Without --create it is a dry run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from devloops_lib.config import load_config
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.producer import DEFAULT_MAX_NEW_ISSUES_PER_RUN, FP_MARKER_REGEX, compute_fingerprint

PRODUCER_LABEL = "auto:producer"


def existing_fingerprints(forge: Forge) -> set[str]:
    found: set[str] = set()
    for issue in forge.list_issues(state="all", limit=1000):
        found.update(m.group(1).lower() for m in FP_MARKER_REGEX.finditer(issue.body))
    return found


def max_new_issues(task: str, config: dict[str, Any], override: int | None = None) -> int:
    if override is not None:
        return override
    producer_cfg = config.get("producer", {})
    per_task = producer_cfg.get("task_max_new_issues") or {}
    if task in per_task:
        return int(per_task[task])
    return int(producer_cfg.get("max_new_issues_per_run", DEFAULT_MAX_NEW_ISSUES_PER_RUN))


def file_producer_issues(
    forge: Forge,
    findings: list[dict[str, Any]],
    task: str,
    config: dict[str, Any],
    create: bool = False,
    max_new: int | None = None,
) -> dict[str, Any]:
    known = existing_fingerprints(forge)
    limit = max_new_issues(task, config, max_new)
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for finding in findings:
        f_task = finding.get("task", task)
        key = finding.get("key", "")
        title = finding.get("title", "Automated finding")
        fp = compute_fingerprint(f_task, key).lower()
        if fp in known:
            skipped.append({"fp": fp, "key": key, "title": title, "reason": "fingerprint in an existing issue"})
            continue
        if len(created) >= limit:
            skipped.append({"fp": fp, "key": key, "title": title, "reason": f"cap reached (max {limit})"})
            continue
        body = f"{finding.get('body', '').rstrip()}\n\n<!-- producer:fp={fp} -->\n"
        labels = [PRODUCER_LABEL, f"auto:{f_task}"]
        item = {"task": f_task, "key": key, "fp": fp, "title": title, "body": body, "labels": labels,
                "dry_run": not create}
        if create:
            item["url"] = forge.create_issue(title, body, labels)
        known.add(fp)
        created.append(item)
    return {"task": task, "created": created, "skipped": skipped, "dry_run": not create, "cap": limit}


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task", required=True)
    parser.add_argument("--key", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--body-file", type=Path, default=None)
    parser.add_argument("--findings", default=None, help="JSON file or JSON array of findings")
    parser.add_argument("--create", action="store_true", help="Create the issues (default: dry run)")
    parser.add_argument("--max-new", type=int, default=None)
    args = parser.parse_args(argv)
    if args.findings:
        path = Path(args.findings)
        findings = json.loads(path.read_text(encoding="utf-8") if path.is_file() else args.findings)
    else:
        if not args.key or not args.title:
            parser.error("--key and --title are required without --findings")
        body = args.body_file.read_text(encoding="utf-8") if args.body_file else ""
        findings = [{"task": args.task, "key": args.key, "title": args.title, "body": body}]
    try:
        cfg = load_config()
        if forge is None:
            from devloops_lib.forge import get_forge

            forge = get_forge(cfg)
        result = file_producer_issues(forge, findings, args.task, cfg, args.create, args.max_new)
    except ForgeError as e:
        sys.stderr.write(f"file_issue forge error: {e}\n")
        return 3
    for item in result["created"]:
        print(f"[{'CREATED' if args.create else 'DRY-RUN'}] {item['title']} (task: {item['task']}, fp: {item['fp'][:12]})")
    for item in result["skipped"]:
        print(f"[SKIPPED] {item['title']}: {item['reason']} (fp: {item['fp'][:12]})")
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
