---
name: events
description: 'Local event bus (events.jsonl) and the dual-mode devloops-watch callback engine for devloops loops: emit typed JSONL state-transition events from worker/gatekeeper/pm/orchestrator loops, and wake coupled roles on events (standalone --project or orchestrator --config) with subscriptions, debounce, coalescing, and injection-safe callbacks. Cron loops remain the slow fallback. Design SSOT: designs/v2.5/design.md section 6.'
---

# events

Phase 3 of devloops V2.5: async coupled loops. Local agent handoffs (`worker → gatekeeper → worker`, `pm → reviewers → pm`) wake each other within seconds through an OS-file-watched event bus, instead of waiting for the next cron tick. Design SSOT: `designs/v2.5/design.md` §6.

## Local event bus

- **File**: `<git-common-dir>/devloops/events.jsonl` — append-only JSONL, shared across worktrees, automatically outside git tracking (same convention as `claim.sh`'s claim store).
- **Emitter**: `skills/events/emit_event.sh` (installed layouts: `.agents/skills/events/emit_event.sh`). One call appends one validated event and echoes it. `jq` required.
- **Rotation**: past 1000 lines the file is truncated to the most recent 200 (atomic rename).
- **Best-effort rule for loops**: emission failures must never fail a loop tick. Treat `emit_event.sh` as advisory (`|| true` in wiring).

### Event schema

```json
{
  "id": "evt_20270101T150000Z_a1b2c3",
  "ts": "2027-01-01T15:00:00Z",
  "project": "example-app",
  "repo": "owner/example-app",
  "type": "pr_updated",
  "actor": "worker",
  "target": { "kind": "pr", "number": 42, "head_sha": "abc1234" },
  "meta": { "reason": "changes_fixed" }
}
```

`emit_event.sh <type> [--project N] [--repo R] [--actor A] [--target-kind issue|pr|project|none] [--target-num N] [--head-sha S] [--meta JSON] [--events-file PATH]`. Defaults: project/repo/actor from the current git repo (`$DEVLOOPS_PROJECT`/`$DEVLOOPS_REPO`/`$DEVLOOPS_ACTOR` override). Unknown event types and malformed fields are rejected — the catalog is a closed set.

### Standard event catalog & default routing

| Type | Emitted by | Standalone wake targets | Orchestrator default subscription |
| --- | --- | --- | --- |
| `issue_drafted` | pm | gatekeeper, worker | (optional) |
| `issue_validated` | gatekeeper | pm | (optional) |
| `issue_accepted` | worker | pm | (optional) |
| `issue_followup` | worker / gatekeeper | pm | (optional) |
| `issue_pm_done` | pm | gatekeeper, worker | (optional) |
| `issue_approved` | pm (or fallback) | worker | (optional) |
| `pr_created` / `pr_updated` | worker | gatekeeper | optional (`pr_updated`) |
| `verdict_changes` | gatekeeper | worker | (optional) |
| `verdict_approved` | gatekeeper | gatekeeper (low merge) / worker (stack_prs) | (optional) |
| `pr_merged` | gatekeeper | pm, worker | (optional) |
| `backlog_empty` | worker / gatekeeper | pm | **default** (resource reclamation + idle audit) |
| `audit_alert` | orchestrator / gatekeeper | — | **default** (immediate deep audit / pause) |
| `human_unblocked` | fallback / CLI | affected roles | **default** (unpause & re-allocate) |

In orchestrator central mode, `backlog_empty` / `audit_alert` / `human_unblocked` additionally wake the `orchestrator` role; every other subscribed event routes per the table above using `events.wake_callbacks.<role>`.

## `devloops-watch.sh` engine

```
devloops-watch.sh --project <path> [--once|--duration <sec>] [--interval <sec>]   # standalone
devloops-watch.sh --config <orchestrator.json> [--once|--duration <sec>] [...]   # central
```

- **Standalone mode** (`--project <path>`): watches the repo's `events.jsonl`; routing config comes from flat keys in `<path>/.devloops.yml` (`events_enabled` opt-in gate, `watcher_debounce_ms`, `watch_subscriptions`, `wake_callback_worker` / `wake_callback_gatekeeper` / `wake_callback_pm`).
- **Orchestrator mode** (`--config orchestrator.json`): one process watches every enabled project's `events.jsonl`. Per-project `subscriptions.orchestrator` filters events (fallback: top-level `events.orchestrator_subscriptions`). Before dispatching per-role wakes it pre-checks `paused_by_audit` (a paused project drops everything except `human_unblocked` / `audit_alert`) and the global thread budget from `.devloops-orchestrator/state.json` (heuristic — the orchestrator tick remains the authoritative allocator). `events.wake_callbacks.<role>` supplies the templates; `models.<role>` feeds the `{model}` placeholder. v1 configs are migrated in memory via `skills/orchestrator-loop/orchestrator_schema.sh`.
- **Watcher tools**: `inotifywait` (Linux) or `fswatch` (macOS) when installed; otherwise a stat-polling fallback (default 3s, `--interval`; design range 2–5s). A background dispatcher applies debounce deadlines independently of the watcher tool.
- **Debounce & coalescing**: events routing to the same (project, role) within `watcher_debounce_ms` (default 2000ms) merge into a single wake carrying the latest event. Single-instance roles (`gatekeeper`, `pm`, `orchestrator`) never run twice concurrently: a wake arriving mid-run sets one re-run flag fired after completion.
- **Offsets**: `--once` processes events newer than the saved offset (first run: whole file; `--from-start` forces it) and exits — suitable for batch/cron-style invocation. Long-running mode starts from the current end of file. State lives in `<events-dir>/watch.state/` (`watch.log`, offsets, pending queue).
- **`--once` batching**: all events in one batch coalesce per (project, role) — one foreground dispatch per pair.

### Callback vector & security

Callbacks are command templates from trusted config (`.devloops.yml` / `orchestrator.json`). Empty or `"default"` → advisory mode (the decision is logged to `watch.log`, nothing runs; host-harness integration supplies the real wake).

- Placeholders `{project_path}` `{role}` `{model}` are substituted from config; `{event_type}` and `{target_number}` are substituted **only after strict validation** (catalog type / integer). No other event field (meta, actor, repo, head_sha, free-text project strings) ever reaches a command line.
- Callbacks additionally receive whitelisted env vars only: `DEVLOOPS_EVENT_TYPE`, `DEVLOOPS_PROJECT_PATH`, `DEVLOOPS_ROLE`, `DEVLOOPS_TARGET_NUM`.
- Example template: `claude -p "/devloops:gatekeeper-loop" --model {model}` or a host hook command; read event metadata from the env vars, not from interpolated text.

## Cron fallback (slow path)

Event-driven wakes cover **local** transitions only. Human actions on the remote forge (web-UI approvals, adding `approved`, removing `blocked:human`) never touch local files, so keep the cron loops running as a slow fallback — recommended interval **30m–60m** for repos where humans act via the forge UI (tighter intervals such as 10m are fine for actively developed repos; events make them redundant but harmless). `human_unblocked` events emitted by a fallback/CLI observer wake paused projects immediately when available.

## Tests

- `tests/emit_event_test.sh` — schema, catalog rejection, field validation, rotation, concurrent append atomicity, env/file overrides.
- `tests/devloops_watch_test.sh` — standalone + orchestrator routing, subscriptions, debounce/coalescing, pause gating, offset persistence, injection safety, advisory mode, long-running dispatcher smoke.

Both run as part of `.devloops.yml` `test_cmd` (and therefore CI).