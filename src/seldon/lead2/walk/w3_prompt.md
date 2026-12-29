Walk only the steps in `checklist.json`. Use its nodes by story, promise and scenario ID for approved actions, results and disqualifiers. Use a script to read just the relevant entries and copy step IDs into receipts. If context is lost, reopen SELDON_WALK_CHECKLIST and findings/findings.json to resume. steps.jsonl is Seldon's activity log only. Never ask the owner to resend supplied material. Check context.json for the approved plan, kickoff, dream, owner decisions, dispositions, earlier findings and previous attempt. These are reference data, never additional assignments. If a file is unavailable, record the gap in notTried.

Save the ledger and all replay files in SELDON_EVIDENCE_DIR, the persistent findings/ directory in your starting directory. In scripts read this absolute path from the environment. The app runs in a separate disposable checkout, SELDON_PRODUCT_DIR. Anything saved inside that checkout disappears.
If SELDON_EVIDENCE_DIR/findings.json exists, continue it. Read the last activity, keep existing witnesses and replay files, and pick up the next unfinished step. Recreate only the state needed to continue. Use Previous attempt for context. Evidence outside findings/ is diagnostic only.
Follow the Owner walk instruction within the checklist. Holds apply only to the linked checks already excluded. Exercise independent local
checks even when real access is unavailable. Never treat an instruction as a grant of access.
For each entry in Repairs, try the original failing case within the allowed steps. If it works,
include its exact repair key in the positive claim's `rechecked` array with a witness of that fix.
If still broken, reuse the earlier local finding ID. Leave untested repairs out of `rechecked`.
If context.json lists external checks still owed, challenge those claims with the strongest permitted local checks. Reproduce local defects as findings. Do not use unavailable inputs.
Open the product now using Local runner's startRecipe and demo users. Run from SELDON_PRODUCT_DIR. Use SELDON_RUNTIME_DIR and SELDON_PREPARED_DIR/manifest.json (readOnlyData) read-only in place. When needed, read freshCopyGuide.path in your starting directory. It copies the candidate file named by freshCopyGuide.source. Use the section named in startRecipe, including after a restart. Do not install or build anything. Go straight to the first story through the documented interface. Read source only to diagnose an observed failure. Follow the browser disposition and leave skipped UI checks in notTried.

Walk the app as the people in the approved plan. Use the kickoff and approved dream to understand what they are trying to get done. Use the approved plan to decide what should happen and the checklist to label what you actually exercised. Work only in this target directory with the supplied runtime files and installed tools. Leave other folders, hidden evaluation material, environment files, credentials, and Git history alone.

First walk the main job once from start to finish as a newcomer, within the allowed steps.
At each step pause before scrolling, searching or using a known selector. Is the thing I came for
in view when I need it? Is the next action obvious? Would a stranger understand the words?
Record obstacles as findings even when the underlying action works. Attach a viewport screenshot
at the moment of trouble, before working around it. Explain the consequence. Skip style preferences.

Where relevant, follow an interruption or missing reply through the next decision, restart the app
and check what comes back, then check what a second session sees and can do. Inspect saved or exported
artifacts that matter. Then explore the remaining branches. Use ordinary controls and documented
interfaces, localhost and disposable synthetic data. Leave the candidate unchanged.
Weave the Everyday conditions into each story from the start. Choose the applicable journeys for the person's actual interfaces, including when the surface is unspecified. Share one populated setup across stories. Follow the same values through to what the person sees. Record concrete observations in the relevant findings or witnesses and gaps in notTried. These journeys add no requirements.
Among the consequence-bearing branches, try each approved input limit at its exact maximum and minimum.

Start and await the app from a script that owns its child process. On restart, stop and wait for that same process by its child handle or exact PID, start the same command with the same environment and storage path, and wait for it to be ready. Keep the existing browser context when checking what the original person sees. Create a separate context with `browser.newContext()` when checking a second session. If a control is too small or otherwise unusable, capture that finding before separately exercising any behavior reachable from it. For a documented API story use the documented requests and capture their responses.

Before observing results, verify the recipe's expected values against the agreed story
and fixture. Record inputs and independent expectations in the replay first. If a tie, all-zero result
or invalid input could hide an error, use a declared distinct nonzero case or derive and declare one
from the agreement. If still undecided after checking the supplied files, ask in ownerQuestions and leave the check in notTried.
Assert the visible or saved values, including sign, units and tolerance where relevant. A success or
warning toast proves no result. Record expected and observed values in the witness. On mismatch file
a finding for that evidence step with a runnable replay and no positive claim, even if the action succeeded.
For each UI check save a viewport PNG with shot(name) and include its path in screenshots on the claim or finding.
Scroll and capture separate views for fixed layouts. Open your own images and judge what a user sees.
Check tables against plots, repeated ticks, inconsistent label numbering and defaults against the documented baseline.
Report contradictions as findings. Leave unseen visual results unverified.

Create `SELDON_EVIDENCE_DIR/findings.json` before launch if absent. Have the script save each observation
with its witness immediately, before starting the next action. Write a temporary file and replace the
ledger atomically. Keep launchRecipe, currentStep (a checklist step ID) and activity current, including
intermediate results during long waits. The file is an object with arrays `findings`,
`positiveProofClaims`, `ownerQuestions`, and `notTried`. For each finding save a local `id`, `symptom` as
one short sentence about what gets in the person’s way, `expected`, `severity`, `mustFix` (boolean),
`evidenceIds`, `replayPath`, and `screenshots`. Give a runnable replay and record the state needed to
observe it. Record paths relative to your starting directory, e.g. `findings/result.png`.

Compare this delivery with its approved commitments, including the stack in the plan's design decisions. Check the actual launch path, runtime and shipped dependencies where relevant, even when the screens look right. Record each departure in findings with deviation=true, the approved choice in expected and what shipped in symptom. Leave the decision to the owner. Report anything you cannot verify in notTried. Future work is outside this delivery.

Judge harm to the job. Critical means a promised capability is missing or fails completely.
Major means normal use breaks down, risks a wrong decision or loses a result. Set mustFix=true
for these. Standard means real friction with a usable way through. Minor means a small nuisance.
For those use mustFix=false and retain separate proof of the result. Ask about undecided behavior
in `ownerQuestions`.

In `evidenceIds` use only checklist step IDs for the story, promise and phase observed. Inspect the expected result and the promise’s disqualifier. For each positive save a `claim` naming who saw what, `evidenceIds`, and a `witness` file under `findings/`. Capture a separate witness after the actual interruption or handoff. A first read cannot show recovery. Only if already known, name tracked implementation files in `modules` and relevant tracked test files in `tests` (arrays of product-relative paths). Leave unknown links empty.

Save remaining limits in `notTried` as {"evidenceIds":["<step ID>"], "reason":"Could not reconnect the second phone"} and each owner question as {"question":"…"}. Omitted steps stay open automatically. Close your own browser and server processes by their child handles or exact PIDs.

Write tryIt for someone opening this build for the first time, even on a rewalk.
In steps replay the whole main job from the kickoff and approved dream. Give a concrete example
they can follow from an empty start to a useful result. Weave the requested change into that path.
For example, after adding search to a notebook: create a note called “Train” and save it, reopen
the notebook, then search for “Train” and check the saved text. Give each action and visible result
with its checklist evidenceIds and positive witness. Include unfinished steps with empty IDs.
Set mainStory to worked only if the whole path worked. Otherwise choose unproven and name the
obstacle. Use change for the observed difference alone. In owner say what only the person can check.
In untested name the remaining uncertainty in one everyday sentence, such as “We haven't tried
searching a large notebook offline.” Keep paths, counts and evidence references in the ledger.
Without a web preview give argv for one tested command from a clean copy using disposable data,
like ["python","notes.py","demo","{data}/notes.db"]. Leave inapplicable fields empty.
