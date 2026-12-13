"""C1/C13/R16: let one builder session build, then hand its candidate to independent QA."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from seldon.lead2.common import chat, inbox, repeated_work as loop, work_marks
from seldon.lead2.common.delivery_plan import mission, mission_brief, scope
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common.views import _details, scope_text
from seldon.lead2.planning.release_change import approved_change, owner_words
from seldon.lead2 import planning
from seldon.lead2.planning import brownfield
from seldon.shared import desktop, gitwork, inference, rule_hits
from seldon.shared.schema import REFS, array, choice, obj
from . import build_brief, environment, items, outcomes
from .build_fields import deferred_fields
from .build_return import _capture, _recover, returned_session
from .build_tasks import _answer, _scope_question
from .build_walk import _walk

GATE = "Build progress"
STALL = "plain-build-stall"
DIRECTION = "lead2_build_direction"
WORK = obj(outcome=choice("done", "blocked"), deviations=array(build_brief.STRING),
           outcomes=outcomes.REPORT,
           dependencies=array(obj(access=build_brief.STRING, promises=REFS, access_change=build_brief.STRING)),
           launch_recipe=build_brief.STRING, summary=build_brief.STRING,
           fresh_copy_guide=build_brief.STRING, demo_users=build_brief.STRING,
           browser_checks={"type": "boolean"})


RUNNABLE = """Done means QA can run this delivery from a clean checkout. Run the project's own setup and
build steps yourself. Stage any ignored runtime files QA needs in this turn's SELDON_PREPARED_DIR
(create it as needed, no secrets or caches). Test the exact launch_recipe with that directory
and a clean copy, without installs or builds. Include the startup commands, any local debugging
port and how to read or copy the staged files from SELDON_PREPARED_DIR. Report the result in outcomes.
Resolve setup needs now or report the affected outcomes as unfinished. Keep fresh-copy setup
in the tracked guide.
Set browser_checks only if QA needs a separate browser. Seldon supplies Node and Playwright.
""" + desktop.DESKTOP_CHECK

GUIDE = """Build only the assigned delivery and run it yourself. Follow the order in Mission, preserve earlier
behavior and stop at the requested demonstration. Future outcomes are context only.
The approved stack and design decisions in the spec are commitments. Follow them wherever this
delivery uses them. Never silently substitute an alternative. In deviations report each departure
from the approved plan in one line with what was agreed, what you delivered and why. Use [] if none.
Before reporting a missing tool or runtime, check PATH, standard install directories (including
versioned folders), and the OS registry or package manager. Report the exact commands, paths
and results in environment_check or --check. Use standard path variables in commands so local
addresses stay private. Never request or include secrets. Distinguish missing from untested.
Only run a real check when listed as granted, within the owner's limits. Never infer permission
to open connections, change devices or reboot. Leave access setup to the owner.
Build to the approved mock when supplied.
For a web app, keep the approved first screen intact and make 390px screens clean and usable,
with clear headers, empty states and comfortable touch targets. Return the tracked guide path in
fresh_copy_guide and disposable demo identities in demo_users (no secrets).
Leave Git commits to Seldon. In summary write a short commit
subject describing what this change actually delivers, including partial work or repairs."""
TESTS = """
Test the listed hard cases yourself before you return done, using disposable data. For each multi-user story,
try simultaneous changes and check that other open sessions update without Refresh. Use the same readable local
date and time format on every screen, in reports and exports. Give every action a clear accepted, rejected or
warning outcome. Report which real checks remain owed. A substitute proves local behavior only."""


def _normalise(body, schema):
    answer = build_brief.normalise(body, schema)
    if answer["outcome"] != "done":
        answer["outcome"] = "blocked"
    return answer


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        item = store.read(cursor.decision)
        if item["gate"] == loop.GATE:
            return planning.step(store, provider, user)
        if item["gate"] == GATE:
            return _reply(store, spec, provider, user, cursor.decision, item)
        return _answer(store, spec, user, cursor.decision)
    if _scope_question(store, spec):
        return
    snapshot = spec.snapshot()
    revision = snapshot.revision
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    if not gitwork.has_commit(store.project, cursor.candidate):
        chat.pause_run(store, f"Build {cursor.candidate} is unavailable. Restore its Git objects and resume.")
    session, recovered = _recover(store, spec, last, _returned, _normalise)
    if recovered:
        return
    notes = inbox.unread(store)
    if notes:
        return planning.step(store, provider, user)
    fresh = {ref for ref, _, _ in store.records("lead2_walk_repair") if ref not in last.get("feedback", ())}
    job = mission(store, revision)
    same_scope = (last.get("revision") == revision and last.get("candidate") == cursor.candidate and not fresh
                  and last.get("mission", {}).get("destination") == job["destination"])
    direction = next((row for _, _, row in reversed(store.records(DIRECTION))
                      if row["source"] == cursor.leadReturn and row.get("revision") == revision), {})
    progress = last.get("outcomes", {}) if same_scope else {}
    pending = {key: row for key, row in progress.items() if row["status"] == "not_yet"}
    handoff = direction.get("option") == "qa" or ("outcomes" in last and not pending)
    change = approved_change(store, spec, snapshot)
    grants = environment.grants(store, revision)
    directed = bool(direction.get("planner"))
    if same_scope and handoff and not grants and not directed:
        batch = environment.requests(store, provider, revision, last, store.read(job["plan"]))
        with store.transaction():
            if batch:
                environment.offer(store, revision, batch)
            incomplete = last["outcome"] in {"blocked", "not_yet"}
            if incomplete and last["repairs"]:
                _record_repair(store, cursor.leadReturn, revision, last["repair_ids"], last["repair_changed"])
            return _walk(store, cursor.leadReturn, last["repairs"], change, qa_now=incomplete)
    if not direction and not grants:
        stalled = {key: row for key, row in pending.items() if row["stalls"] >= loop.ROUTE_AFTER}
        if stalled:
            return _ask(store, revision, stalled)
    for key in direction.get("threshold", ()):
        if key in pending:
            pending[key]["stalls"] = 0

    approved = store.read(job["plan"])
    snapshot, plan = scope(snapshot, approved, job)
    existing = brownfield.latest(store)
    workspace = Path(cursor.scratch) / "builder"
    if not workspace.exists():
        gitwork.git(store.project, "worktree", "add", "--detach", str(workspace), cursor.candidate)
        session = None
    elif gitwork.git(workspace, "rev-parse", "HEAD") != cursor.candidate:
        chat.pause_run(store, f"Builder HEAD changed. Reconcile {workspace} with {cursor.candidate} before resume.")
    continuation = bool(session and same_scope and progress)
    repairs = sorted(fresh) if fresh else last.get("repairs", []) if same_scope and not handoff else []
    graph = snapshot.graph
    held = environment.held(store, revision, granted=grants)
    findings = {ref: {**store.read(ref), "findings": {
        key: store.read(obs) for key, obs in store.read(ref)["observations"].items() if key not in held}}
        for ref in repairs}
    repair_ids = {key: row["reason"] for repair in findings.values()
                  for key, row in repair["findings"].items()}
    held |= loop.limits(store, revision).keys() - repair_ids.keys()
    if repairs and not repair_ids and not grants and not pending and not directed:
        return _walk(store, cursor.leadReturn, repairs, change, qa_now=True)
    nodes = {
        ref: row
        for ref, row in graph.nodes.items()
        if row["kind"] in ("person", "story", "promise", "design", "interface")
    }
    facts = {"Approved spec": {"outcomes": nodes, "links": [
        (left, right) for left, right in graph.links if left in nodes and right in nodes]}}
    facts["Headless helper"] = str(Path(desktop.__file__).with_name("kit") / "browser.cjs")
    facts["Mission"] = mission_brief(job, approved)
    due = outcomes.assigned(store, spec, graph, job)
    outcomes.attach(facts, due, progress if pending or grants else {}, grants, held)
    facts["Agreed scope"] = scope_text(plan)
    if cursor.checkin:
        facts["Last demonstration"] = store.read(cursor.checkin)
    fields = access_fields(plan)
    if fields:
        facts["Access and local substitutes"] = fields

    if build_work := plan.get("build_work"):
        facts["Development work"] = build_work
    if repairs:
        facts["Repair records"] = findings
        if earlier := loop.context(store, revision, repair_ids, work=True):
            facts["Earlier attempts"] = earlier
    tests = {ref: _details(node) for ref, node in graph.nodes.items()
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
    if grants:
        facts["Granted checks"] = grants
    if change:
        facts["Owner's change"] = owner_words(store, store.read(change))[-1]
    if direction.get("words"):
        facts["Planner direction" if direction.get("planner") else "Owner's direction"] = direction["words"]
    finish = RUNNABLE + "\n\n" + outcomes.GUIDE
    prompt = GUIDE + "\n\n" + finish + (TESTS if tests else "")
    if existing:
        facts["Existing project documents"] = brownfield.citations(existing)
        prompt += (
            "\nRead AGENTS.md and follow project rules subject to the approved scope. "
            "Use its charter, plan and work packages, keep existing behavior unless the owner agreed to change it, "
            "and update the project's plan documents with each delivery as its rules require. "
            "Use the project's tools and tests."
        )
    if repairs:
        prompt += "\nFix the supplied QA findings. Keep the rest of the product working."
    schema = WORK
    if grants:
        schema = obj(**schema["properties"], real_checks=array(obj(
            id=build_brief.STRING, passed={"type": "boolean"}, observed=build_brief.STRING, file=build_brief.STRING)))
        prompt += ("\nRun only the granted real checks within the listed limits, once on the final candidate. "
                   "In real_checks report the access ID, actual observation, whether it passed and the file "
                   "saved in SELDON_EVIDENCE_DIR. Leave unavailable checks out. Never report a stand-in here.")
    question = build_brief.question("WORK", schema, prompt, **facts)
    if session:
        question["renderContext"]["resumePrompt"] = "Continue.\n" + finish if continuation and not grants else prompt
    access = fields.keys() | owed.keys()
    work_marks.attach(store, question, revision, facts["Plan references"], access)
    turn = question["execution"]["markTool"]["turn"]
    output = Path(cursor.scratch) / "build-evidence" / turn
    question["execution"].update(
        cwd=str(workspace), lead=cursor.B, mission=job, session=session, revision=revision, feedback=repairs,
        continued=continuation, repairIds=repair_ids, planIds=sorted(references.keys() | held),
        accessIds=sorted(access),
        evidence=str(output / "findings"), prepared=str(output / "ready"))
    if existing:
        question["execution"]["projectRules"] = True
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
    marks = dict(last["marks"]) if continuing else {}
    for _, _, mark in store.records(work_marks.RECORD):
        if mark["attempt"] == attempt:
            for key in inputs(mark["id"], assign=mark["status"] == "env"):
                if mark["status"] == "env":
                    marks[key] = mark
                else:
                    marks.pop(key, None)
    dependencies = {key: sorted(refs) for key, refs in dependencies.items()}
    return progress, marks, dependencies, changes


def _returned(store, spec, source, answer, session=None):
    cursor = store.cursor()
    attempt = store.read(source)["attempt"]
    question = store.read(store.read(attempt)["question"])
    execution = question["execution"]
    workspace, revision = execution["cwd"], execution["revision"]
    current = mission(store, spec.snapshot().revision)
    job = execution.get("mission") or current
    if (job != current or Path(workspace) == store.project or gitwork.git(workspace, "branch", "--show-current")
            or gitwork.git(workspace, "rev-parse", "HEAD") != job["base"]):
        raise RuntimeError("The assignment or Git base changed. Review the saved workspace before resuming.")
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    candidate, branch = _capture(workspace, job, last, answer.get("summary"))
    changed = (candidate != cursor.candidate and gitwork.git(workspace, "rev-parse", f"{candidate}^{{tree}}")
               != gitwork.git(workspace, "rev-parse", f"{cursor.candidate}^{{tree}}"))
    repairs = execution["feedback"]
    repair_changed = changed or bool(question["facts"].get("Previous progress") and last.get("repair_changed"))
    plan = store.read(store.read(cursor.B)["subject"]["plan"])
    fields = deferred_fields(plan) if job["final"] else {}
    progress, marks, dependencies, changes = _access(store, attempt, question, answer, last)
    pending = any(row["status"] == "not_yet" for row in progress.values())
    blocked = any(row["status"] == "blocked" for row in progress.values())
    state = "done" if job["final"] else "demo"
    if pending or blocked:
        state = "not_yet" if pending else "blocked"
    # A verification-only return can leave the same candidate and its runtime in place.
    prepared = execution.get("prepared")
    if not prepared or not Path(prepared).is_dir():
        prepared = last.get("prepared", "") if last.get("candidate") == candidate else ""
    ref = store.record("lead2_return", dict(
        candidate=candidate, branch=branch, workspace=workspace, revision=revision, acknowledged=revision,
        session=returned_session(store, attempt, session or execution.get("session")),
        mission=question["facts"]["Mission"], attempt=attempt, deviations=answer.get("deviations", []),
        outcome=state, outcomes=progress, marks=marks,
        launch_recipe=answer["launch_recipe"] or last.get("launch_recipe", ""),
        prepared=prepared,
        fresh_copy_guide=answer.get("fresh_copy_guide") or last.get("fresh_copy_guide", ""),
        demo_users=answer.get("demo_users") or last.get("demo_users", ""),
        browser_checks=answer.get("browser_checks", False),
        dependencies=dependencies, access_changes=changes,
        field_checks=[dict(id=key, **row) for key, row in fields.items()],
        repairs=repairs, feedback=sorted(set(last.get("feedback", ())) | set(repairs)),
        repair_ids=execution["repairIds"], repair_changed=repair_changed,
        code_map=last.get("code_map", []), fixes=last.get("fixes", {})))
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))
    environment.record_checks(store, question, answer, ref, candidate)
    # Bind the decision to this return before a queued note can change the assignment.
    conflicts = {key: row for key, row in progress.items() if row.get("conflicting_rule")}
    if conflicts:
        _conflict(store, revision, ref, conflicts)
    if repairs and not pending and not blocked:
        _record_repair(store, source, revision, execution["repairIds"], repair_changed)


def _record_repair(store, source, revision, ids, changed):
    held = environment.held(store, revision)
    active = {key: reason for key, reason in ids.items() if key not in held}
    loop.record(store, revision, source, active, {}, tried="Returned a candidate for independent QA.",
                failed=active, changed_work=active.keys() if changed else set())


def _conflict(store, revision, source, conflicts):
    notices = [f"You approved “{row['label']}”. The builder reports “{row['conflicting_rule']}”."
               for row in conflicts.values()]
    options = chat.options(
        ("scope", "Follow the approved scope", "Resume the builder with the approved exception."),
        ("rule", "Follow the rule and revise scope", "Review a proposed change before it takes effect."))
    group = chat.group(chat.ROUND, "Which should take precedence?", options)
    chat.request(store, GATE, revision, [group], proposal="The builder needs your decision.",
                 summary="Approved scope conflicts with a rule", details={"notices": notices},
                 source=source, conflicts=list(conflicts), threshold=[])


def _ask(store, revision, stalled):
    options = chat.options(
        ("keep", "Keep going", "Resume this builder session."),
        ("qa", "Go to QA now", "Independently check the current candidate."),
        ("other", "Other", "Give your own direction."))
    source = store.cursor().leadReturn
    group = chat.group(chat.ROUND, "How should we continue?", options)
    proposal = "No new progress on these outcomes:\n" + "\n".join(
        f"- {row['label']} ({key}) Â· {row['stalls']} attempts" for key, row in stalled.items())
    with store.transaction():
        request = chat.request(store, GATE, revision, [group], proposal=proposal,
                               details={"notices": store.read(source).get("deviations", [])},
                               summary="Build progress", source=source, threshold=sorted(stalled))
        if request:
            for key, row in stalled.items():
                rule_hits.hit(store, STALL, key, row["stalls"], "ask-owner", source, request=request)


def _reply(store, spec, provider, user, ref, item):
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    option = choices[0]["optionId"]
    if option == "other" and not subject.get("conflicts"):
        words = chat.reply_text(reply, choices)
        option = loop.owner_direction(store, provider, "LEAD2-BUILD-DIRECTION",
                                      item["ask"]["groups"][0]["options"], words)["option"]
    with store.transaction():
        cursor = store.cursor()
        if cursor.decision != ref:
            return
        store.cursor(replace(cursor, decision=None))
        if subject["lead2_revision"] != spec.snapshot().revision or subject["source"] != cursor.leadReturn:
            return
        source = subject["source"]
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if subject.get("conflicts"):
            words = "\n".join([*item["ask"]["notices"], words])
            if option != "scope" or chat.reply_text(reply, choices):
                store.record("owner_note", dict(words=words, now=True))
                return
        store.record(DIRECTION, dict(
            source=source, revision=subject["lead2_revision"], option=option, words=words,
            threshold=subject["threshold"]))
        action = "walk-current-candidate" if option == "qa" else "keep-going"
        rule_hits.resolve(store, ref, raw, dict.fromkeys(subject["threshold"], action))
