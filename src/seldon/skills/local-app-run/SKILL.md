# Local app run

Use when setting up, launching or checking the app on this machine.

1. Keep one documented runtime, launch and fixture recipe for the builder, walker and owner. Pin dependencies. For replay, expose any required install or build as an idempotent `checks/setup.cjs` exporting a function that throws on failure. Run that same function from the builder's executable check before seed. Use the runtime documented in the guide.
2. Start with a fresh directory and seeded disposable accounts. Share the exact command, fixture and account names. Use `checks/kit/serve.cjs` or `session.cjs` with the assigned `PORT` and `SELDON_DATA_DIR`.
3. Run the recipe from a clean copy. Restart with the same data when checking persistence.

Keep servers under kit cleanup. Keep installs, test data and captures out of Git. Keep real credentials and stores out of disposable checks.
