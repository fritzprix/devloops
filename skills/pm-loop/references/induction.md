# Project induction

On the first PM tick, write the project profile with `pm.py profile --write` and use it again on later ticks. Do not infer it again each tick.

## Policy order

When sources do not agree, use this order:

1. The role skills (`worker-loop`, `gatekeeper-loop`, `producer-loop`, `qa-loop`)
2. `devloops.config.yaml`
3. The project profile
4. Informal habits in issue and PR comments (these never override a skill)

## Signals

Give the signals that you read from the repository as JSON: `hasCi`, `issueCount`, `markdownRatio`, `notebookCount`. The profile gets a project type (`software`, `research`, `writing`, or `mixed`) and the default definition of done for that type. Config `pm.definition_of_done` overrides that default.

## Never infer from the repository

- The slot budget (`slots`)
- The delegation backend
- Who adds `approved` (always a human)
