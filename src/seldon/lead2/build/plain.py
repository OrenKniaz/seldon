"""C1/C13/R16: let one builder session build, then hand its candidate to independent QA."""

import json
import re
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from seldon.lead2.common import beads, chat, context_files, inbox, owner_decisions, repeated_work as loop, work_marks
from seldon.lead2.common.delivery_plan import agreement, covered, mission, mission_brief, scope, wave_number
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common.views import _details
from seldon.lead2.planning.release_change import approved_change, directions_for, owner_words
from seldon.lead2 import planning
from seldon.lead2.planning import brownfield
from seldon.lead2.store import project_pages
from seldon.shared import desktop, gitwork, inference
from seldon.shared.schema import REFS, array, choice, obj
from . import bead_checks, build_brief, dispatcher, environment, items, outcomes, second_look
from .build_fields import deferred_fields
from .build_return import _capture, _recover, returned_session
from .build_tasks import _answer
from .build_walk import _walk, repair_batches
from seldon.lead2.common import preparation

WORK = obj(outcome=choice("done", "blocked"), deviations=array(build_brief.STRING),
           outcomes=outcomes.REPORT, offline_task=build_brief.STRING,
           data_paths=array(build_brief.STRING),
           dependencies=array(obj(access=build_brief.STRING, promises=REFS, access_change=build_brief.STRING)),
           launch_recipe=build_brief.STRING, summary=build_brief.STRING,
           fresh_copy_guide=build_brief.STRING, demo_users=build_brief.STRING,
           browser_checks={"type": "boolean"})


RUNNABLE = """QA runs your commit in a disposable Git worktree. Never copy or zip the app.
Reuse Runtime.path read-only. After manifest edits run Runtime.refresh from the repo root for the
new path. Build there only on a miss. Test launch_recipe with SELDON_RUNTIME_DIR set to that path,
no installs or builds. Include commands and debug port. List large inputs as absolute data_paths
(read-only in place, exposed as manifest.json readOnlyData). Keep only small files under
SELDON_PREPARED_DIR/keep. Everything else there is temporary. No secrets or caches.
Report setup gaps as unfinished. Document fresh setup in the tracked guide.
Set browser_checks only if QA needs a separate browser. Seldon supplies Node and Playwright.
""" + desktop.DESKTOP_CHECK

GUIDE = """Build the assigned delivery and run it yourself. Follow the order in Mission, preserve earlier
behavior and stop at the requested demonstration. The Approved spec governs current work.
Earlier owner decisions and demonstrations record the history of the agreement.
The approved stack and design decisions in the spec are commitments. Follow them wherever this
delivery uses them. Never silently substitute an alternative. In deviations report each departure
from the approved plan in one line with what was agreed, what you delivered and why. Use [] if none.
Keep the code easy to change. Give each file one job and name it for that job. No god files:
when a file takes on a second job, split it. Keep the entry file to wiring. Put each service, such
as network, storage, input, sound or drawing, in its own module with a small clear interface.
Keep shared rules, limits and helpers in one place and import them, never copy them. Keep rules apart
from the screen so they can run and be checked alone. Write readable lines, never squeeze code to look
short. Delete what nothing uses. Add a module only for a real job. A tiny app may stay one file.
Tidy the area you touch before you add to it, keeping its behavior.
Before reporting a missing tool or runtime, check PATH, standard install directories (including
versioned folders), and the OS registry or package manager. Report the exact commands, paths
and results in environment_check or --check. Use standard path variables in commands so local
addresses stay private. Never request or include secrets. Distinguish missing from untested.
Only run a real check when listed as granted, within the owner's limits. Never infer permission
to open connections, change devices or reboot. Leave access setup to the owner.
Build to the approved mock when supplied.
Hide unfinished features and planning terms (wave, delivery, promise, scope) unless the owner requests them.
For a web app, keep the approved first screen intact and make 390px screens clean and usable,
with clear headers, empty states and comfortable touch targets. Return the tracked guide path in
fresh_copy_guide and disposable demo identities in demo_users (no secrets)."""
WHOLE = """product.json holds the whole agreed product and its build order. Read all of it before you design
this wave. Choose structure, data, rules and look that the finished product needs, so later waves add to
your work and never tear it down. Deliver only the assigned waves now. Later waves are for direction.
"""
TESTS = """
Test the listed hard cases yourself before you return done, using disposable data. For each multi-user story,
try simultaneous changes and check that other open sessions update without Refresh. Use the same readable local
date and time format on every screen, in reports and exports. Give every action a clear accepted, rejected or
warning outcome. Report which real checks remain owed. A substitute proves local behavior only."""


def _normalise(body, schema):
    # Both fresh and recovered WORK can have prose outside the JSON fence.
    if isinstance(body, str):
        blocks = re.findall(r"^```(?:json)?[ \t]*\r?\n(.*?)^```[ \t]*\r?$", body, re.M | re.S | re.I)
        if len(blocks) == 1:
            try:
                body = json.loads(blocks[0])
            except ValueError:
                pass
    answer = build_brief.normalise(body, schema)
    # Resolve aliases before a return can be recorded, merged or used as evidence.
    conflicts = []
    for field in ("outcomes", "real_checks"):
        reports = {}
        for row in answer.get(field, ()):
            key = row["id"] = row["id"].lstrip("$").strip()
            prior = reports.setdefault(key, row)
            if prior != row:
                details = sorted({r[k] for r in (prior, row) for k in
                                  ("owner_need", "conflicting_rule", "progress", "observed") if r.get(k)})
                conflicts.append(f"answer.{field}: Conflicting reports for {key!r}. " + " / ".join(details))
        if reports:
            answer[field] = list(reports.values())
    if conflicts:
        raise ValueError("\n".join(conflicts) + "\nReturn one row per ID. Keep unresolved blockers and "
                         "failed checks visible. Correct the report without repeating work or real checks.")
    if answer["outcome"] != "done":
        answer["outcome"] = "blocked"
    return answer


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        item = store.read(cursor.decision)
        if item["gate"] == loop.GATE:
            return planning.step(store, provider, user)
        return _answer(store, spec, user, cursor.decision, provider)
    if project_pages.publish(store, spec):
        return
    snapshot = spec.snapshot()
    revision = snapshot.revision
    last = environment.delivery(store, cursor.leadReturn) if cursor.leadReturn else {}
    if not gitwork.has_commit(store.project, cursor.candidate):
        chat.pause_run(store, f"Build {cursor.candidate} is unavailable. Restore its Git objects and resume.")
    session, recovered = _recover(store, spec, last, _returned, _normalise)
    if recovered:
        return
    if last.get("revision") == revision and not last.get("checking"):
        conflicts = outcomes.review_rules(store, provider, cursor.leadReturn, last, snapshot.graph)
        if conflicts:
            return _blocker(store, revision, cursor.leadReturn, conflicts, last, conflict=True)
    notes = inbox.unread(store)
    if notes:
        return planning.step(store, provider, user)
    if last.get("checking"):
        bead_checks.finish(store, spec)
        return
    targets = store.records("lead2_walk_target")
    target = targets[-1][2] if targets else {}
    interim = target.get("interim") and target["delivery"] == cursor.leadReturn
    job = mission(store, snapshot, approved_change(store, spec, snapshot))
    if not job["build"]:
        title = "All remaining work is on hold."
        options = chat.options(("release", "Propose resuming held work", "Review before building."),
                               ("stop", "Stop here", "Keep this build and end the run."))
        return chat.request(store, "Build blocker", revision, [chat.group(chat.ROUND, title, options)],
                            proposal="\n".join(job["on_hold"].values()), summary=title,
                            source=cursor.leadReturn)
    approved = store.read(job["plan"])
    agreed = snapshot
    snapshot, plan = scope(snapshot, approved, job)
    graph = snapshot.graph
    grants = environment.grants(store, revision)
    held = environment.held(store, revision, granted=grants)
    findings = repair_batches(store, agreed, graph, last, held)
    repairs = sorted(findings)
    fresh = findings.keys() - set(last.get("feedback", ()))
    same_scope = (last.get("revision") == revision and last.get("candidate") == cursor.candidate
                  and (not fresh or interim)
                  and last.get("mission", {}).get("destination") == job["destination"]
                  and not preparation.missing(last))
    directions, request = directions_for(store, revision, last, repairs)
    after, direction = directions[-1] if directions else (cursor.leadReturn or cursor.B, {})
    progress = last.get("outcomes", {}) if same_scope else {}
    pending = {key: row for key, row in progress.items() if outcomes.unfinished(row)}
    handoff = direction["option"] == "qa" if direction else last.get("ready", not pending) or (
        not pending and "ruleReview" in last)
    idle = last.get("idle", 0) if same_scope and not direction else 0
    # An interrupted WORK has no return or call metric. Count it once on this assignment only.
    attempts = [(ref, row) for ref, _, row in store.records("attempt")
                if row["operation"] == "WORK" and int(ref[1:]) > int(after[1:])]
    if attempts:
        finished = {row["attempt"] for _, _, row in store.records("lead2_call_metric")}
        idle += sum(ref not in finished and "bead" not in row
                    and store.read(row["question"])["execution"].get("mission") == job
                    for ref, row in attempts)
    asked = next((row["blockers"] for _, row in directions if "blockers" in row),
                 last.get("asked")) if same_scope else None
    claims = {key: row for key, row in pending.items() if row.get("need")}
    other = {key: row for key, row in pending.items() if key not in claims}
    if claims and not grants and not direction and not last.get("offline_task"):
        review = environment.review(store, provider, last, claims, other)
        if other or claims.keys() - set(review["ids"]):
            return _blocker(store, revision, cursor.leadReturn, pending, last, obstacle=review["reason"])
        last = environment.delivery(store, cursor.leadReturn)
        handoff = True
    elif not grants and not handoff and idle >= loop.ROUTE_AFTER:
        if sorted(pending) != asked:
            return _blocker(store, revision, cursor.leadReturn, pending, dict(last, idle=idle))
        handoff = True

    def hand_over(check=()):
        batch = environment.requests(store, provider, revision, last, store.read(job["plan"]))
        with store.transaction():
            if batch:
                environment.offer(store, revision, batch)
            incomplete = last["outcome"] in {"blocked", "not_yet"}
            if incomplete and last["repairs"]:
                _record_repair(store, cursor.leadReturn, revision, last["repair_ids"], last["repair_changed"])
            return _walk(store, cursor.leadReturn, last["repairs"], qa_now=incomplete and not check,
                         interim=check)

    due = outcomes.assigned(store, spec, graph, job)
    second = []
    if same_scope and handoff and not grants:
        second = second_look.stories(last, due, graph, progress)
        if not second:
            return hand_over()
    # Let idle attempts take their existing direction route. Productive turns cannot starve W3.
    if pending and not (interim or grants or direction or idle):
        waited = [key for key, age in last.get("qaWait", {}).items() if age >= loop.ROUTE_AFTER
                  and (progress[key]["status"] == "met" or last["waveReady"] and progress[key].get("reported"))]
        if waited:
            return hand_over(waited)
    existing = brownfield.latest(store)
    workspace = Path(cursor.scratch) / "builder"
    if not workspace.exists():
        gitwork.git(store.project, "worktree", "add", "--detach", str(workspace), cursor.candidate)
        session = None
    elif (head := gitwork.git(workspace, "rev-parse", "HEAD")) != cursor.candidate:
        documented = any(row["candidate"] == cursor.candidate for _, _, row in store.records("lead2_project_pages"))
        if (documented and head == gitwork.git(workspace, "rev-parse", f"{cursor.candidate}^")
                and not gitwork.git(workspace, "status", "--porcelain")):
            gitwork.git(workspace, "checkout", "--detach", cursor.candidate)
        else:
            chat.pause_run(store, f"Builder HEAD changed. Reconcile {workspace} with {cursor.candidate} before resume.")
    if second and session == last.get("session"):
        session = None  # Fresh eyes. An interrupted second look still resumes its own thread.
    continuation = bool(session and same_scope and progress and not fresh)
    repair_ids = {key: row["reason"] for repair in findings.values()
                  for key, row in repair["findings"].items()}
    held |= loop.limits(store, revision).keys() - repair_ids.keys()
    nodes = {
        ref: row
        for ref, row in graph.nodes.items()
        if row["kind"] in ("person", "story", "promise", "design", "interface")
    }
    facts = {"Approved spec": {"outcomes": nodes, "links": [
        (left, right) for left, right in graph.links if left in nodes and right in nodes]}}
    facts["Product features"] = [row["story"] for row in agreed.graph.nodes.values()
                                 if row["kind"] == "story"]
    facts["Headless helper"] = str(Path(desktop.__file__).with_name("kit") / "browser.cjs")
    facts["Test tools"] = desktop.CHECK_TOOLS
    facts["Mission"] = mission_brief(job, approved, graph)
    if later := facts["Mission"].get("following"):
        facts[context_files.PRODUCT] = {"build order": approved["build_order"],
                                        "outcomes": agreed.graph.nodes, "links": agreed.graph.links}
    facts["Runtime"] = preparation.brief(store, cursor)
    previous = progress if pending or grants or second else {}
    if not previous and last.get("revision") == revision:
        previous = {key: row for key, row in environment.deferred(last).items() if key in nodes}
        if previous and last["mission"]["destination"] != job["destination"]:
            for wave in job["build"]:
                _, waiting = outcomes.available(graph, plan, wave, previous)
                previous.update({key: row for key, row in waiting.items() if key in due})
                held.update(key for key, row in waiting.items() if held.intersection(row["inputs"]))
    outcomes.attach(facts, due, previous, grants, held)
    facts["Owner decisions"] = owner_decisions.answers(store, revision)
    # The decision record retains every full proposal. Point out exactly what changed in this assignment.
    since = last.get("acknowledged") or spec.pins()["B"]
    if since != revision:
        from seldon.lead2.store.graph import Delta

        previous = last.get("mission", {}).get("plan") or store.read(cursor.B)["subject"]["plan"]
        old_plan, original = store.read(previous), spec.snapshot(since)
        # Delivery positions can change. Compare actual revisions on the union of the same stages.
        numbers = {wave_number(i, row) for i, row in enumerate(approved["build_order"], 1)
                   if i <= job["through"] or i in covered(job)}
        old_job = dict(job, through=0, covered=[i for i, row in enumerate(old_plan["build_order"], 1)
                                              if wave_number(i, row) in numbers])
        before, _ = agreement(original, old_plan, old_job)
        after, _ = agreement(agreed, approved, job)
        refs = before.graph.nodes.keys() | after.graph.nodes.keys()
        facts["Approved changes"] = Delta(original.graph, agreed.graph).describe(refs=refs)
    if cursor.checkin:
        facts["Last demonstration"] = store.read(cursor.checkin)
    fields = access_fields(plan)
    if fields:
        facts["Access and local substitutes"] = fields

    if build_work := plan.get("build_work"):
        facts["Development work"] = build_work
    if findings:
        facts["Repair records"] = findings
        if earlier := loop.context(store, revision, repair_ids, work=True):
            facts["Earlier attempts"] = earlier
        if before := {last["looked"][key] for key in due if key in last.get("looked", {})}:
            facts["Commit before the second look"] = sorted(before)
    tests = {ref: _details(node, local=True) for ref, node in graph.nodes.items()
             if node["kind"] in ("check", "walk") and ref not in held}
    if tests:
        facts["Test these yourself before you return done"] = tests
    if store.records("lead2_approved_mock") and (look := desktop.stage_mock(
        cursor.scratch, workspace, external=bool(existing)
    )):
        facts["Approved look"] = look
    references = items.catalog(graph, nodes.keys() | tests.keys()) | repair_ids
    references.update({key: row["need"] for key, row in fields.items()})
    facts["Plan references"] = {key: value for key, value in references.items() if key not in held}
    owed, _ = environment.release(store, revision)
    if held:
        facts["Verification on hold"] = {key: owed.get(key, "On hold") for key in sorted(held)}
    if plan.get("excluded"):
        facts["On hold. Do not build or test"] = plan["excluded"]
    if grants:
        facts["Granted checks"] = grants
    if request:
        words = owner_words(store, store.read(request["change"]))
        words.extend(store.read(ref)["words"] for ref in request["notes"])
        facts["Owner's change"] = "\n".join(words)
        facts["Planner direction"] = "\n".join(store.read(ref)["answer"]["reason"] for ref in request["planners"])
    elif direction.get("words"):
        facts["Planner direction" if direction.get("planner") else "Owner's direction"] = direction["words"]
    assignment = " → ".join(row["outcome"] for row in facts["Mission"]["build"])
    limit = beads.capacity()
    prior = last if same_scope and not direction else {}
    proposal = direction.get("beads", prior.get("beads", approved.get("beads")))
    # Real grants are for one final candidate. QA repairs have their own assigned findings.
    continue_with_wish = request and store.read(request["change"]).get("continuation") == "now"
    concurrent = limit and proposal and not grants and not repairs and not continue_with_wish and facts["Remaining outcomes"]
    runtime = desktop.DESKTOP_CHECK if concurrent else RUNNABLE
    finish = (f"Approved revision {revision}. Current assignment · {assignment}\n"
              "Owner's change is oldest first. Later requests override earlier ones. "
              "Work only on Remaining outcomes and current repairs. Approved changes supersede earlier "
              "instructions. Later waves are out of scope until the current wave closes, even if mentioned "
              "in owner decisions or project documents. Finish each assigned wave in order.\n"
              + (WHOLE if later else "") + runtime + "\n\n" + outcomes.GUIDE)
    if continue_with_wish:
        finish += "\nComplete the owner's requested fixes to the earlier delivery before starting the next wave."
    prompt = GUIDE + "\n\n" + finish + (TESTS if tests else "")
    if existing:
        facts["Existing project documents"] = brownfield.citations(existing)
        prompt += (
            "\nRead AGENTS.md and follow project rules subject to the approved scope. "
            "Use its charter, plan and work packages, keep existing behavior unless the owner agreed to change it, "
            "and update the project's plan documents with each delivery as its rules require. "
            "Use the project's tools and tests."
        )
    if findings:
        prompt += "\nFix the supplied QA findings. Keep the rest of the product working."
    if second:
        facts["Owner's words"] = second_look.words(store)
        prompt = finish = second_look.GUIDE + "\n\n" + RUNNABLE
    schema = WORK
    if grants:
        schema = obj(**schema["properties"], real_checks=array(obj(
            id=build_brief.STRING, passed={"type": "boolean"}, observed=build_brief.STRING, file=build_brief.STRING)))
        prompt += ("\nRun only the granted real checks within the listed limits, once on the final candidate. "
                   "In real_checks report the access ID, actual observation, whether it passed and the file "
                   "saved in SELDON_EVIDENCE_DIR. Leave unavailable checks out. Never report a stand-in here.")
    question = build_brief.question("WORK", schema, prompt, **facts)
    if request:
        question["execution"]["releaseRequest"] = request
    if session:
        question["renderContext"]["resumePrompt"] = "Continue.\n" + finish if continuation and not grants else prompt
    if second:
        question["execution"]["secondLook"] = dict.fromkeys(second, cursor.candidate)
    access = fields.keys() | owed.keys()
    work_marks.attach(store, question, revision, facts["Plan references"], access)
    turn = question["execution"]["markTool"]["turn"]
    output = Path(cursor.scratch) / "build-evidence" / turn
    question["execution"].update(
        cwd=str(workspace), lead=cursor.B, mission=job, session=session, revision=revision, feedback=repairs,
        continued=continuation, repairIds=repair_ids, planIds=sorted(references.keys() | held),
        accessIds=sorted(access), returnToQA=bool(same_scope and grants and handoff), idle=idle, asked=asked,
        evidence=str(output / "findings"), prepared=str(output / "ready"))
    if interim and not fresh:
        question["execution"]["walked"] = target["instruction"]["only"]
    if existing:
        question["execution"]["projectRules"] = True
    if concurrent:
        proof = prior.get("beadProof", {})
        tasks, feedback = beads.schedule(proposal, facts["Remaining outcomes"], agreed.graph,
                                         job, progress, proof)
        if not feedback:
            if not any(task["after"] <= proof.keys() for task in tasks.values()):
                return hand_over()  # Only consumers of blocked inputs remain.
            return dispatcher.dispatch(store, spec, provider, question, tasks, proposal, limit, prior,
                                       _normalise, _returned)
        question["facts"]["Bead feedback"] = feedback
        question["prompt"] += "\n" + RUNNABLE
        question["renderContext"]["resumePrompt"] = question["prompt"] + "\n" + feedback
    context_files.work(store, question)
    inference.call(store, provider, question, normalise=_normalise,
                   consume=lambda ref, answer: _returned(store, spec, ref, answer))


def _access(store, attempt, question, answer, last):
    """Join reports and marks to every assigned input before the next turn or handoff."""
    execution = question["execution"]
    facts = question["facts"]
    access = set(execution["accessIds"])
    ids = set(execution["planIds"]) - access
    dependencies = {key: set(refs) & ids for key, refs in last.get("dependencies", {}).items()
                    if key not in ids and ids.intersection(refs)}
    for key, row in facts.get("Access and local substitutes", {}).items():
        if refs := ids.intersection(row.get("promises", ())):
            dependencies.setdefault(key, set()).update(refs)
    continuing = facts.get("Previous progress")
    for ref, row in (continuing or {}).items():
        if row.get("dependent"):
            for key in row["inputs"]:
                dependencies.setdefault(key, set()).add(ref)
    changes = dict(last.get("access_changes", {})) if continuing else {}
    for link in answer.get("dependencies", ()):
        key = link["access"].lstrip("$")
        if key in access:
            linked = {ref.lstrip("$") for ref in link["promises"]} & ids
            dependencies.setdefault(key, set()).update(linked)
            if link["access_change"]:
                changes[key] = link["access_change"]

    def inputs(ref, *, assign=True):
        if ref in access:
            return [ref]
        keys = [key for key, refs in dependencies.items() if ref in refs]
        if not keys and assign:  # A newly discovered need gets its own ID once.
            keys = ["access-" + uuid4().hex]
            dependencies[keys[0]] = {ref}
        return keys

    progress = outcomes.collect(facts, answer, inputs)
    marks = dict(last.get("marks", {})) if continuing else {}
    for _, _, mark in store.records(work_marks.RECORD):
        if mark["attempt"] == attempt:
            for key in inputs(mark["id"], assign=mark["status"] == "env"):
                if mark["status"] == "env":
                    marks[key] = mark
                else:
                    marks.pop(key, None)
    dependencies = {key: sorted(refs) for key, refs in dependencies.items()}
    return progress, marks, dependencies, changes


def _returned(store, spec, source, answer, session=None, *, combined=None, tree=None, bead_state=None):
    cursor = store.cursor()
    attempt = source if combined else store.read(source)["attempt"]
    question = combined or store.read(store.read(attempt)["question"])
    execution = question["execution"]
    workspace, revision = execution["cwd"], execution["revision"]
    snapshot = spec.snapshot()
    current = mission(store, snapshot, approved_change(store, spec, snapshot))
    job = execution.get("mission") or current
    if (job != current or Path(workspace) == store.project or gitwork.git(workspace, "branch", "--show-current")
            or gitwork.git(workspace, "rev-parse", "HEAD") != job["base"]):
        raise RuntimeError("The assignment or Git base changed. Review the saved workspace before resuming.")
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    if tree:
        gitwork.git(workspace, "read-tree", "-m", "-u", job["base"], tree)
    accepted = chat.last_acceptance(store)
    preserve = accepted and store.read(accepted)["subject"]["candidate"] == last.get("candidate")
    candidate, branch = _capture(workspace, job, {} if preserve else last, answer.get("summary"))
    changed = (candidate != cursor.candidate and gitwork.git(workspace, "rev-parse", f"{candidate}^{{tree}}")
               != gitwork.git(workspace, "rev-parse", f"{cursor.candidate}^{{tree}}"))
    repairs = execution["feedback"]
    repair_changed = changed or bool(repairs and repairs == last.get("repairs")
                                     and last.get("repair_changed"))
    plan = store.read(job["plan"])
    fields = deferred_fields(plan) if job["final"] else {}
    manual = {key: step for key in question["facts"].get(context_files.TESTS, {})
              if (step := snapshot.graph.nodes[key].get("owner_try"))}
    progress, marks, dependencies, changes = _access(store, attempt, question, answer, last)
    previous = question["facts"].get("Previous progress", {})
    checks = list(environment.check_results(question, answer, candidate))
    unverified = {row["id"] for row in checks if row["status"] != "verified"}
    for key, old in previous.items():
        if (old["status"] == "deferred" and progress[key]["status"] == "met"
                and unverified.intersection(old["inputs"])):
            progress[key] = dict(old, unverified=True)
    pending = [row for row in progress.values() if outcomes.unfinished(row)]
    advanced = any(row.get("advanced") or row["status"] == "met" and previous.get(key, {}).get("status") != "met"
                   for key, row in progress.items())
    # An omitted ID or evidence-free claim is still owed. Done can hand off explicit gaps to QA.
    ready = not pending or execution.get("returnToQA") or (
        answer["outcome"] == "done" and all(row["reported"] and not row["advanced"] for row in pending))
    idle = 0 if advanced else execution.get("idle", 0) + 1
    extra = {}
    if combined:
        extra = bead_state
        bead_checks.begin(extra, execution, answer, progress, question["facts"]["Remaining outcomes"],
                          candidate, attempt)
        name = execution["bead"]
        if name in extra["beadProof"]:
            # Only a passing replay clears a failed check. finish counts fresh replays.
            idle = execution["idle"] + int(extra["beadProof"][name]["receipt"] is not None)
        extra["beadIdle"][name] = idle
        idle = max(extra["beadIdle"].values())
        ready = not pending
        if ready and all(row["status"] == "met" for row in progress.values()):
            bundle = Path(execution["evidence"]).with_name("ready")
            bundle.mkdir(parents=True, exist_ok=True)
            execution["prepared"] = str(bundle)
    elif feedback := question["facts"].get("Bead feedback"):
        extra["beadFeedback"] = feedback
    if pending and not combined:
        # A clean walk retires that status for this ID. A later change puts it back in scope.
        waiting = last.get("qaWait", dict.fromkeys(previous, 0)) if previous else {}
        walked = set(execution.get("walked", ()))
        nodes = question["facts"]["Approved spec"]["outcomes"]
        extra["waveReady"] = answer["outcome"] == "done"
        extra["qaWait"] = {
            key: waiting.get(key, 0) + 1 for key, row in progress.items()
            if nodes.get(key, {}).get("kind") == "promise" and row["status"] in ("met", "not_yet")
            and (key in waiting and key not in walked or previous.get(key, {}).get("status") != row["status"])
        }
    asked = execution.get("asked")
    blocked = any(row["status"] == "blocked" for row in progress.values())
    state = "done" if job["final"] else "demo"
    if pending or blocked:
        state = "not_yet" if pending else "blocked"
    runtime = "" if combined else preparation.capture(store, execution, candidate, answer, last)
    # A verification-only return can leave the same candidate and its runtime in place.
    prepared = execution.get("prepared")
    if not combined and (not prepared or not Path(prepared).is_dir()):
        prepared = last.get("prepared", "") if last.get("candidate") == candidate else ""
    if combined:
        extra["onSuccess"] = dict(ready=ready, outcome=state)
        state, ready = "not_yet", False
    ref = store.record("lead2_bead_merge" if combined else "lead2_return", dict(
        candidate=candidate, branch=branch, workspace=workspace, revision=revision, acknowledged=revision,
        **extra, session=None if combined else returned_session(store, attempt, session or execution.get("session")),
        mission=question["facts"]["Mission"], attempt=attempt, releaseRequest=execution.get("releaseRequest"),
        deviations=list(dict.fromkeys((last.get("deviations", []) if previous else []) + answer.get("deviations", []))),
        outcome=state, ready=ready, idle=idle, asked=asked, outcomes=progress, marks=marks,
        offline_task=answer.get("offline_task", ""),
        launch_recipe=answer["launch_recipe"] or last.get("launch_recipe", ""),
        prepared=prepared,
        fresh_copy_guide=answer.get("fresh_copy_guide") or last.get("fresh_copy_guide", ""),
        demo_users=answer.get("demo_users") or last.get("demo_users", ""),
        browser_checks=answer.get("browser_checks", False), runtime=runtime,
        dependencies=dependencies, access_changes=changes,
        field_checks=[dict(id=key, **row) for key, row in fields.items()], ownerTry=manual,
        looked=last.get("looked", {}) | execution.get("secondLook", {}),
        repairs=repairs, feedback=sorted(set(last.get("feedback", ())) | set(repairs)),
        repair_ids=execution["repairIds"], repair_changed=repair_changed,
        code_map=last.get("code_map", []), fixes=last.get("fixes", {})))
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))
    for check in checks:
        store.record(owner_decisions.RESULT, dict(check, delivery=ref))
    if repairs and not pending and not blocked:
        _record_repair(store, source, revision, execution["repairIds"], repair_changed)


def _record_repair(store, source, revision, ids, changed):
    held = environment.held(store, revision)
    active = {key: reason for key, reason in ids.items() if key not in held}
    loop.record(store, revision, source, active, {}, tried="Returned a candidate for independent QA.",
                failed=active, changed_work=active.keys() if changed else set())


def _blocker(store, revision, source, rows, last, *, conflict=False, obstacle=""):
    if obstacle:
        title = "The remaining work needs direction"
        notices = [obstacle]
        options = chat.options(("build", "Keep building", "Try the local work identified in review."),
                               ("stop", "Stop here", "Keep this build and end the run."))
    elif conflict:
        title = "Approved scope conflicts with a rule"
        notices = [f"You approved “{row['label']}”. The builder reports “{row['conflicting_rule']}”."
                   for row in rows.values()]
        options = chat.options(
            ("scope", "Follow the approved scope", "Resume with the approved exception."),
            ("rule", "Follow the rule and revise scope", "Review a proposed change before it takes effect."))
    else:
        job = last["mission"]
        wave = wave_number(job["through"], job["build"][-1])
        title = f"Build {wave} stalled for {last['idle']} attempts"
        notices = [f"{row['label']} · {row.get('progress') or 'No progress reported'}" for row in rows.values()]
        notices.extend(last["deviations"])
        options = chat.options(
            ("qa", "Check this build with the gap", "Have the reviewer check the build and list unfinished work."),
            ("stop", "Stop here", "Keep this build and end the run."))
    group = chat.group(chat.ROUND, title + ". What should change?", options)
    chat.request(store, "Build blocker", revision, [group], proposal=title,
                 summary=title, details={"notices": notices}, source=source, blockers=sorted(rows))
