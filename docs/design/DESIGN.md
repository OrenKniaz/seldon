# Changing Seldon safely

Source map for `126da05`. Paths start at `src/seldon/`. Unless marked `shared/`, they are under `lead2/`. This describes code, without a live run.

## 1. Follow the run

`shared/frontdoor.py` takes the dream and optional chat handoff. `shared/handoff.py` pins supplied sources. An existing project requires an explicit choice and a Git root with a commit. Its base is HEAD. Local uncommitted work is outside that base. `planning/brownfield.py` surveys the project before alignment.

`shared/run.py` creates or reopens one kind of run, `lead2`. `controller.py` dispatches one step at a time under a controller lease. Change legal moves in `shared/states.py`. Its `advance` writes the cursor and transition with its cause together.

- **ALIGN → A** grows the idea in rounds. A question labelled A can still be about choices. Only the lock binds the vision. Micro and small skip the separate `L2-STACK` decision. See `planning/alignment.py`.
- **L2-SPEC → L2-REVIEW → B** develops the spec and gets a separate review. Review can seek choices, focus again or carry an unresolved issue as a planning note. B shows the plan, open issues, priorities, build order and demo choices. See `planning/engine.py`, `planning/planning_review.py` and `planning/planning_gates.py`.
- **L2-READY** runs the builder after B. **L2-WALK** checks a delivery. Interim checks can return to work. A selected demo can lead to another build. Final review reaches **C**, where the person can accept, request work or check again. Acceptance records `ACCEPTED` or `SCRIPTED_C` according to setup. A release change can reopen planning. See `walk/engine.py` and `planning/release_change.py`.

## 2. Keep the records straight

`shared/store.py` owns SQLite, the typed `RunRow` cursor, numbered records (`r…`), transactions and leases. Use `state_path`. New projects use `.seldon/state.sqlite3` inside the project. Existing projects use the sibling `<project>.seldon` directory. The front door also uses that sibling for calls, evidence and worker scratch.

A **revision** identifies a spec snapshot. A **candidate** identifies a Git commit. A **request** identifies a question with a subject. A **target** identifies a particular walk. The same candidate can have several walks. **W3** is the checker’s walk through the built product. **WORK** is a builder assignment.

`store/contracts.py` defines node fields. In `store/graph.py`, follow dream → story → promise, then reach checks and walks directly or through design and interface links. A promise has an action, result and `not_met_if`. People supply context. A shared check does not make sibling promises ancestors of each other.

Use `SpecStore.apply` in `store/spec.py`. An edit batch checks the current revision, resolves names and saves a parent-linked graph with author and reason in one transaction. On conflict read the delta and rebase the edit. A scope proposal stays separate. After B, changed promises and certain edits to locked stories force this route (`_needs_scope`). When the change follows the owner’s exact instruction and the scope review finds nothing open, `bind_direction` binds it through `lead2_directed_scope` without a second approval. An unresolved choice goes back to the owner (`planning/release_change.py`). Follow `bind_decision` for A, B and scope. It checks the request, subject, origin, words and effect. Choices can create a new snapshot during binding. C binds a release offer separately.

Trace a reply from `decision_request` through `user_words` to `approval`. The effect distinguishes approval from direction. For free-standing notes, `common/inbox.py` records the source, edits and before/after revisions in `owner_note_effect`. An empty edit list alone cannot explain what became of a wish.

## 3. Planner and providers

`planning/thread.py` writes `plan.json` and `conversation.json` in planner scratch from the records. Threaded calls reuse a saved session when provider and model match. The `through` marker selects updates. On replacement, `shared/inference.py` can supply saved conversation and plan. Review and W3 use separate calls. A fresh call can use the same model.

`shared/providers.py` routes REVIEW to reviewer, WORK to build and LEAD2-W3 to judge. Codex, Claude Code and Copilot adapters live there and in `shared/claude.py` and `shared/copilot.py`. Check effective role settings in `shared/model_settings.py`. Inference records attempts, replies, errors and available usage. Missing usage stays unknown. Inspect `shared/questions.py` and `planning/correction.py` for schema retries and targeted corrections. A valid answer still has to pass its consumer’s checks.

## 4. Building together

A **wave** is an entry in build order. A **mission** groups work through the next chosen demonstration or the end. `common/delivery_plan.py` derives what to build, preserve, hold and leave for later. WORK and W3 share its scope. `build/environment.py` handles access and deferred work.

Normally `build/plain.py` sends one WORK brief and can resume the builder. Its guide holds the owner's rule for the structure of every product: one job per file, no god files, services and shared helpers in modules of their own. When more waves follow, the builder also gets `product.json`, the whole agreed product and its build order. It designs every wave for the finished product and delivers only the assigned one. The return says `done` or `blocked` with per-outcome progress. Code checks the mission, detached checkout and base. `build/build_return.py` captures the actual tree and retains the candidate under `refs/seldon/product/`. Compare accepted, dispatched and acknowledged revisions in `common/build_status.py`.

With `SELDON_ON=second-look`, a wave that brings a new or changed story gets one second look before its checker (`build/second_look.py`). A fresh builder thread uses the product as its people with the owner's own words and improves what hurts most, or leaves it alone. Repairs never start one. Each story gets one. The commit before it is kept and named to a later repair.

A **bead** groups outcomes for a worker. `SELDON_CONCURRENT` defaults to zero. Dispatch needs capacity, a proposal and open work without active grants or QA repairs. `common/beads.py` checks unique outcome ownership and acyclic dependencies. `build/dispatcher.py` runs separate worktrees, avoids simultaneous claims on matching contract IDs and waits for checked prerequisites on the current candidate. These are outcome and contract checks. There is no exclusive file allocation. Git merges returns in sequence and sends conflicts for repair.

`common/crossings.py` supplies reviewed input and expected output for producer–consumer edges. `build/bead_checks.py` replays pending checks and crossings after integration. A checked bead can unblock work. Independent verification needs matching walk evidence.

## 5. Read proof at its source

B records required promises. `planning/required_proof.py` includes changed and new promises after B. An agreed investigation can produce a negative result and still needs evidence.

`walk/w3.py` builds a checklist and uses a disposable candidate checkout. `walk/w3_prompt.md` asks the checker to use the documented surface, try everyday conditions within assigned steps and record gaps. The main job counts as worked only if the participant can finish it and recognise success unaided. If later scope prevents that, the checker names it as the obstacle. Findings and positive claims in `findings/findings.json` link step IDs to artifacts. `_publish` records witnesses. A retained replay file alone does not establish a second execution. Seldon subprocesses resolve the project’s retained checks/kit CommonJS imports through the installed kit, including builder and independent replay commands. The project files and candidate remain intact. `walk/builder_proof.py` separately replays a supplied builder command when present.

**For C**, follow `lead2_walk` → `leanQA` → `lead2_lean_proof` and `walk/check_results.py`. Steps distinguish story, promise, scenario and ordinary or recovery phase. A failing witness wins. Small faults marked `mustFix=false` supply neither pass nor failure. No receipt gives `unexercised`. Incomplete coverage gives `partly evidenced`. Complete proof becomes `passed` at release after target, candidate and revision checks. Mismatched receipts lose credit.

**For the spec view**, `store/evidence.py` projects separate observations as `planned`, `built`, `under review`, `proven-current`, `failed`, `stale`, `changed-by-person` or `not-verifiable-here`. It filters by lineage, commit and promise edits. A check-only edit need not reopen this projection. Never infer C from it.

`walk/walk_record.py` computes `recommendAccept` separately from `recommendTry`. Acceptance recommendation needs passing required coverage and guide text. A failed builder suite, deviations, untested work or even one outstanding owner field check can withhold it. Field checks come from the mission plan when there is one. `hasGuide` tests for text only. C can offer “Accept anyway”. That decision leaves gaps visible.

`walk/engine.py` routes repair items back to the builder and can ask about repeated findings. Follow `walk/findings.py` for prior findings and rechecks. Match a release reply to its walk, candidate, revision and release record before applying it.

## 6. Recovery and controls

A pending question can outlive the controller. Check state before resending. Pause ends the controller and waits for its lease. Stop records `STOPPED`. On resume, `shared/processes.py` checks unfinished calls for cleanup. Uncertainty can pause work. `build/build_return.py` recovers a saved answer or session. The dispatcher reconciles siblings separately. Inspect `lead2_fault`, `provider_failure` and `common/repeated_work.py` before retrying. Never clear the cursor by hand.

`shared/frontdoor.py` relays words and optional cards. A note supplies direction at a safe point. `shared/owner_cards.py` distinguishes submitted from recorded and checks reply IDs. Reusing the same request and reply ID with different content is refused. Read the approval effect, because each gate treats a “yes, but” differently. At A, approval with words can set `lockIntent`. At Mockups, Stack, Review choices and B, natural words pass through one typed direction call. Accepting the shown recommendation or naming a picture selects it. At Review choices, accepting the recommendations applies the saved patches for unanswered questions. A definite change returns to planning, and doubt leaves the card open with a specific question. At B, accompanying written notes send an explicit approval back for revision, apart from priority choices (`planning/planning_answers.py`). At a demo and at C, `_reply` in `walk/engine.py` interprets the words through `w3.direction` and asks when the intent is uncertain. A walk instruction does not grant access.

`pages/status.js` shows Ring or Sphere, Skeleton, Play a story and What it holds. `planning/preview_job.py` draws optional stories under a separate lease at lock and B. A preview is an illustration. The page can start or stop a local candidate preview but cannot answer gates (`pages/status_server.py`).

## 7. Test the journey

From the repository root, `python -m pytest tests/seldon -m fast` selects the fast gate. `pyproject.toml` names a ten-minute ceiling. In `tests/seldon/test_journey.py` look for journeys covering reopen, selective demos, concurrent builds, crossing failures and cumulative repair. In the same test tree, see `test_alignment_review.py`, `test_journey_planfix3.py` and `lead2/pages/test_lead2_status_journey.py` for review, qualified B and page behaviour, and `test_journey_continue_direction.py` for a direction at a demo. Check what the person sees and what survives. Scripted journeys establish control flow. Live provider behaviour and owner acceptance need separate evidence.
