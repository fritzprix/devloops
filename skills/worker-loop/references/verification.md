# Local checks

Run the checks from `$WT`, through `LR`. Read the commands from `devloops.config.yaml`:

- `commands.test`: run the tests that cover your change while you work. Run the full suite before the push.
- `commands.lint` and `commands.build`: run them before the push.

When a command is empty, use the standard tools of the language and read the change carefully.

- A test that fails only sometimes (race, timing, test order, shared state) is a defect. Find the cause and fix it. Do not run it again until it passes.
- A green suite does not prove concurrency safety. A concurrency claim needs a test that runs the competing processes and checks the result.

In the PR test plan, list what you ran and what you left to CI.
