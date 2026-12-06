# Delegation budget

`slots: N` on `/pm-loop` sets the total number of role ticks that run at the same time. The PM puts worker, gatekeeper, qa, and producer ticks inside that number.

- `delegation: cursor | claude | harness` is kept in the PM state. If that backend cannot run (no binary, no auth, no quota), stop and ask. Do not change to another backend silently.
- One role with work gets one slot. Extra slots go to the worker when it has more than one item.
- When there are fewer slots than roles with work, `cascade` rotates through `gatekeeper-loop`, `worker-loop`, `qa-loop`, `producer-loop`, so that no role waits for ever. Follow the order of `cascade`.
- Never start two workers on the same PR.
