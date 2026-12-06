---
name: loop-shared
description: 'Shared code and config template for the devloops skills (worker-loop, gatekeeper-loop, producer-loop, pm-loop, qa-loop). Install it next to them. It is not a loop; the other skills call its code.'
---

# Loop Shared

This skill holds the code that every devloops skill uses:

- `scripts/devloops_lib/`: the shared library. Each skill script adds `../loop-shared/scripts` to its import path and runs one module.
- `assets/devloops.config.yaml`: the project config template. `python3 <worker-loop>/scripts/doctor.py --init` copies it to the project root.

Install all devloops skills into the same skills directory. A skill without `loop-shared` next to it cannot import its code. `doctor.py` reports a missing skill.
