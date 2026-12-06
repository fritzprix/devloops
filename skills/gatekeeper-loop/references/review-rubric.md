# Review rubric

| Category | Points | What to judge |
| -------- | -----: | ------------- |
| Correctness incl. boundary conditions | 30 | Behavior matches intent. Null, empty, error, and edge paths work. No logic defects in changed code. When the diff deletes or changes a guard, wait, or check: score above 15 only if the review cites, for each one, the commit that added it, the code path it protected (`file:line`), and why that path is now safe. If a requirement row is `not met`, score at most 15. |
| Tests exercise the real production code path | 20 | Tests use the same modules and APIs that users get, not only hand-built fixtures, stubs, or logic copied into the test. |
| Simplicity (KISS/YAGNI) | 15 | No layers, abstractions, or heuristics that the issue does not need. |
| Readability and naming | 15 | Names and structure make the diff easy to follow. |
| Error handling and robustness | 10 | Failures are visible or handled. No silent fallback hides an error. |
| Scope discipline | 10 | The diff stays on the issue. No unrelated refactors, formatter-only changes, or unrelated files. |

For each row, give a score (0 to the maximum) and one line of reason that cites at least one `file:line` from the reviewed diff. If no changed line applies, say so. Add the six scores for **Total X/100**. Do not score CI results or the PR description.

Use the full scale. Give 50 to 69 when several major gaps remain, 70 to 84 when the change can merge but test or robustness gaps are real, 85 to 92 for a typical review with only small suggestions, and 93 or more only when production-path tests and error handling are very strong.
