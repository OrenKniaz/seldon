# Seldon repository instructions

**[CHARTER.md](docs/design/CHARTER.md) is the binding goal (approved by Oren 2027-01-01) and outranks every other document.** Read it before any work. It says what must become true. [DESIGN.md](docs/design/DESIGN.md) says how the code works today: read it second, and correct it in the same change when you change what it describes. Briefs and reports are short and carry no boilerplate lines; name a charter section only when one is at stake. Never drop or weaken a promise without Oren's word. Older plans are background only. Preserve unrelated owning contracts and constraints. Scope current changes to their concrete assignment.

**[BLUEPRINT.md](docs/design/BLUEPRINT.md) and [BLUEPRINT-LEAD.md](docs/design/BLUEPRINT-LEAD.md) stay in force below the charter.** Where they differ, the charter wins. Already superseded: checks written and seen failing before the code (R9, section 6 of the charter leaves the order to the builder) and planning each area in a separate call (one planner conversation, section 5). Their C and I numbers refer to [the previous charter](docs/design/history/CHARTER-v1.11.md). A rule is not cancelled only because the shorter charter does not repeat it: ask Oren. New work goes in `src/seldon`; its first gate is `tests/seldon`.

Keep one writer per owned source surface. Do not introduce bypass flags or a new confinement framework, weaken assertions or acceptance, treat mocks as completion, or add cockpit mutation controls. Keep durable plan truth, provenance, confirmation and candidate-bound evidence intact.

Review the retained capability audit before declaring a capability complete. Source tests alone do not establish actual provider execution or full-vision acceptance. Report Windows privilege-dependent skips and unknown usage truthfully.

Don't write tautological tests. A test must verify observable behavior a user or caller depends on, not re-assert the implementation (copied constants, mirrored logic, call sequences, private field shapes). If a test could only fail when the code is edited, not when behavior breaks, delete it. One behavior is proven once; prefer fewer, end-to-end-ish tests over many unit-level restatements.

Proof is behaviour only (charter section 6): no unit tests. Fake-provider golden/E2E journeys prove complete flows; the ladder (L0→L3) and authorized real runs establish product acceptance outside the suite. Mark the fast gate and measure its runtime (at most ten minutes).

Keep it simple. Build the smallest design that meets the assignment; no speculative abstractions, flags, or hardening beyond BASIC security (local single-user tool). Many edge cases usually mean the design is wrong: find one rule that covers them instead of adding checks. Reports are short: what changed, test counts vs base, risks, next step. Do not produce evidence files nobody asked for.

Do not commit runtime state, logs, generated proof artifacts, secrets, local configuration or caches. Preserve original repositories and history. No publication, provider launches, new credentials, global settings, trust/ACL/security changes or denied-action retries are authorized by these instructions. Obtain task-specific authorization for those actions.

Replace an existing journey unless the new one guards a distinct loss for an owner or agent.

Dev tracking lives outside this repo, in the lead workspace's `ladder/` folder (set `SELDON_LADDER`) (`STATUS.json`, `TICKETS.json`, `RECOMMENDATIONS.json`; rules in `TRACKING.md`; validate with `python tracking.py`). Any agent that lands work, finds a failure or starts or ends a lane or real run updates them (Blueprint P9).
