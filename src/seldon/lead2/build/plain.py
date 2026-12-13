"""C1/C13/R16: let one builder session build, then hand its candidate to independent QA."""

from dataclasses import replace
from pathlib import Path

from seldon.lead2.common import chat, repeated_work as loop, work_marks
from seldon.lead2.common.delivery_plan import mission, scope
from seldon.lead2.common.views import _details, scope_text
from seldon.lead2.planning.release_change import approved_change, owner_words
from seldon.lead2.planning import brownfield
from seldon.shared import desktop, gitwork, inference, rule_hits
from seldon.shared.schema import REFS, array, choice, obj
from . import build_brief, environment, items
from .build_fields import deferred_fields
from .build_return import _capture, _recover, returned_session
from .build_tasks import _answer, _scope_question
from .build_walk import _walk

GATE = "Build progress"
STALL = "plain-build-stall"
DIRECTION = "lead2_build_direction"
WORK = obj(outcome=choice("done", "blocked"),
           launch_recipe=build_brief.STRING, owner_question=build_brief.STRING,
           blocker_id=build_brief.STRING, environment_need=build_brief.STRING)
UNLINKED_ENVIRONMENT = "environment"
UNIDENTIFIED_WORK = "unidentified-work"

GUIDE = """Build only the assigned delivery and run it yourself. Follow the order in Mission, preserve earlier
behavior and stop at the requested demonstration. Future outcomes are context only.
Use approved stand-ins for unavailable access and report missing real verification by ID.
Build to the approved mock when supplied.
For a web app, keep the approved first screen intact and make 390px screens clean and usable,
with clear headers, empty states and comfortable touch targets. Document one launch recipe and seeded
demo users for QA. Return the recipe and say done when this delivery is ready for QA. If you cannot
continue, return blocked and identify what blocks you. Give the supplied plan or repair ID in blocker_id.
For an unavailable environment, describe the need in environment_need in your own words and include the
related ID when there is one. Leave environment_need empty for plan work. Use owner_question for any
decision you need from the owner. Seldon captures the candidate from Git."""
TESTS = """
Test the listed hard cases yourself before you return done, using disposable data. For each multi-user story,
try simultaneous changes and check that other open sessions update without Refresh. Use the same readable local
date and time format on every screen, in reports and exports. Give every action a clear accepted, rejected or
warning outcome. Leave real devices, networks and reboots to the owner at C."""


def _normalise(body, schema):
    answer = build_brief.normalise(body, schema)
    if answer["outcome"] != "done":
        answer["outcome"] = "blocked"
    return answer


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        item = store.read(cursor.decision)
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
    fresh = {ref for ref, _, _ in store.records("lead2_walk_repair") if ref not in last.get("feedback", ())}
    job = mission(store, revision)
    same_scope = (last.get("revision") == revision and last.get("candidate") == cursor.candidate and not fresh
                  and last.get("mission", {}).get("destination") == job["destination"])
    direction = next((row for _, _, row in reversed(store.records(DIRECTION))
                      if row["source"] == cursor.leadReturn and row.get("revision") == revision), {})
    blocker = last.get("blocker", "")
    environment_blocked = bool(last.get("environment_blocked"))
    handoff = last.get("outcome") in {"demo", "done"} or direction.get("option") == "qa" or (
        environment_blocked and not last.get("environment_need"))
    change = approved_change(store, spec, snapshot)
    if same_scope and handoff:
        if last["outcome"] == "blocked" and last.get("repairs"):
            with store.transaction():
                _record_repair(store, cursor.leadReturn, revision, last["repair_ids"], last["repair_changed"])
                return _walk(store, cursor.leadReturn, last["repairs"], change, qa_now=True)
        return _walk(store, cursor.leadReturn, last.get("repairs", ()), change,
                     qa_now=last["outcome"] == "blocked")
    if same_scope and blocker and not environment_blocked and not direction:
        history, due, _ = loop.work_guard(store, revision, [blocker])
        if blocker in due:
            return _ask(store, revision, last, len(history[blocker]))

    approved = store.read(job["plan"])
    snapshot, plan = scope(snapshot, approved, job)
    staged = len(approved["build_order"]) > 1
    if staged:
        for row in plan["access"]:
            if row.get("deferred"):
                environment.ask_access(store, revision, row["id"], row["need"], row.get("stand_in", ""))
    existing = brownfield.latest(store)
    workspace = store.project if existing and not staged else Path(cursor.scratch) / "builder"
    if not workspace.exists():
        gitwork.git(store.project, "worktree", "add", "--detach", str(workspace), cursor.candidate)
        session = None
    elif workspace != store.project and gitwork.git(workspace, "rev-parse", "HEAD") != cursor.candidate:
        chat.pause_run(store, f"Builder HEAD changed. Reconcile {workspace} with {cursor.candidate} before resume.")
    continuation = bool(session and same_scope)
    repairs = sorted(fresh) if fresh else last.get("repairs", []) if same_scope else []
    graph = snapshot.graph
    held = environment.held(store, revision)
    findings = {ref: {**store.read(ref), "findings": {
        key: store.read(obs) for key, obs in store.read(ref)["observations"].items() if key not in held}}
        for ref in repairs}
    repair_ids = {key: row["reason"] for repair in findings.values()
                  for key, row in repair["findings"].items()}
    held |= loop.limits(store, revision).keys() - repair_ids.keys()
    if repairs and not repair_ids and not last.get("environment_need"):
        return _walk(store, cursor.leadReturn, repairs, change, qa_now=True)
    nodes = {
        ref: row
        for ref, row in graph.nodes.items()
        if row["kind"] in ("person", "story", "promise", "design", "interface")
    }
    facts = {"Approved spec": {"outcomes": nodes, "links": [
        (left, right) for left, right in graph.links if left in nodes and right in nodes]}}
    facts["Mission"] = job
    facts["Agreed scope"] = scope_text(plan)
    if cursor.checkin:
        facts["Last demonstration"] = store.read(cursor.checkin)
    if plan.get("access"):
        facts["Access and local substitutes"] = plan["access"]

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
    references.update({row["id"]: row["need"] for row in plan.get("access", ()) if row.get("id")})
    facts["Plan references"] = {key: value for key, value in references.items() if key not in held}
    if held:
        facts["Verification on hold"] = sorted(held)
    if same_scope and (need := last.get("environment_need")):
        facts["Finish the remaining work"] = (
            f"Verification of {blocker} needs access: {need} "
            "Finish everything else without it. Return done when the rest is ready for QA.")
    if change:
        facts["Owner's change"] = owner_words(store, store.read(change))[-1]
    if direction.get("words"):
        facts["Owner's direction"] = direction["words"]
    kickoff = store.read(cursor.kickoff)["words"]
    accepted_words = [row["words"] for row in graph.nodes.values() if row["kind"] == "dream"]
    words = list(dict.fromkeys(filter(None, [kickoff, *accepted_words])))
    prompt = "\n\n".join([*words, GUIDE + (TESTS if "Test these yourself before you return done" in facts else "")])
    if existing:
        facts["Existing project documents"] = brownfield.citations(existing)
        prompt += (
            "\nWork in this existing project. Read and follow its AGENTS.md and applicable project rules. "
            "Use its charter, plan and work packages, keep existing behavior unless the owner agreed to change it, "
            "and update the project's plan documents with each delivery as its rules require. "
            "Use the project's tools and tests. Keep secrets and generated files out of Git."
        )
    if repairs:
        prompt += "\nFix the supplied QA findings. Keep the rest of the product working."
    schema = WORK
    if staged and plan.get("access"):
        schema = obj(**WORK["properties"], dependencies=array(obj(access=build_brief.STRING, promises=REFS)))
        prompt += ("\nIn dependencies, link access IDs to the promise IDs that need real access for proof. "
                   "Use [] if none. A local substitute only proves local behavior.")
        facts["Access enabled for verification"] = sorted(environment.enabled(store, revision))
    question = build_brief.question("WORK", schema, prompt, **facts)
    if session:
        question["renderContext"]["resumePrompt"] = "Continue." if continuation else prompt
    question["execution"].update(
        cwd=str(workspace), lead=cursor.B, mission=job, session=session, revision=revision, feedback=repairs,
        continued=continuation, repairIds=repair_ids, planIds=sorted(references.keys() | held),
        evidence=str(Path(cursor.scratch) / "build-evidence"))
    if existing:
        question["execution"]["projectRules"] = True
    work_marks.attach(store, question, revision, facts["Plan references"])
    inference.call(store, provider, question, normalise=_normalise,
                   consume=lambda ref, answer: _returned(store, spec, ref, answer))


def _returned(store, spec, source, answer, session=None):
    cursor = store.cursor()
    attempt = store.read(source)["attempt"]
    execution = store.read(store.read(attempt)["question"])["execution"]
    workspace, revision = execution["cwd"], execution["revision"]
    job = execution.get("mission")
    if job and (job != mission(store, spec.snapshot().revision) or
                gitwork.git(workspace, "rev-parse", "HEAD") != job["base"]):
        raise RuntimeError("The assignment or Git base changed. Review the saved workspace before resuming.")
    candidate = _capture(workspace, pin=True)
    changed = (candidate != cursor.candidate and gitwork.git(workspace, "rev-parse", f"{candidate}^{{tree}}")
               != gitwork.git(workspace, "rev-parse", f"{cursor.candidate}^{{tree}}"))
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    repairs = execution["feedback"]
    repair_changed = changed or bool(execution["continued"] and last.get("repair_changed"))
    plan = store.read(store.read(cursor.B)["subject"]["plan"])
    staged = len(plan["build_order"]) > 1
    fields = deferred_fields(plan) if not job or job["final"] else {}
    if staged:
        for wave in plan["build_order"]:
            for key in wave.get("access", ()):
                fields.pop(key, None)
    dependencies = last.get("dependencies", {}) if last.get("revision") == revision else {}
    if links := answer.get("dependencies"):
        graph = spec.snapshot(revision).graph
        promises = {key for key in execution["planIds"] if graph.nodes.get(key, {}).get("kind") == "promise"}
        for link in links:
            key = link["access"].lstrip("$")
            if key in execution["planIds"] and key not in graph.nodes:
                dependencies[key] = sorted(set(dependencies.get(key, ())) | (set(link["promises"]) & promises))
    blocker, need = "", ""
    if answer["outcome"] != "done" or staged and answer.get("environment_need"):
        need = answer.get("environment_need", "")
        reported = answer.get("blocker_id", "")
        if reported in execution.get("planIds", ()):
            blocker = reported
        elif need:
            blocker = UNLINKED_ENVIRONMENT
        else:
            blocker = UNIDENTIFIED_WORK
    already_held = (blocker in environment.held(store, revision) if staged
                    else environment.builder_reserved(store, revision, blocker, need))
    ref = store.record("lead2_return", dict(
        candidate=candidate, workspace=workspace, revision=revision, acknowledged=revision,
        session=returned_session(store, attempt, session or execution.get("session")),
        mission=job or {}, attempt=attempt,
        outcome="demo" if job and not job["final"] and answer["outcome"] == "done" else answer["outcome"],
        owner_question=answer["owner_question"] or (
            last.get("owner_question", "") if blocker == last.get("blocker") else ""),
        launch_recipe=answer["launch_recipe"] or last.get("launch_recipe", ""),
        blocker=blocker, environment_blocked=bool(need or already_held), environment_need=need if not already_held else "",
        dependencies=dependencies, field_checks=[dict(id=key, **row) for key, row in fields.items()],
        repairs=repairs, feedback=sorted(set(last.get("feedback", ())) | set(repairs)),
        repair_ids=execution["repairIds"], repair_changed=repair_changed,
        code_map=last.get("code_map", []), fixes=last.get("fixes", {})))
    if blocker and not (need or already_held):
        loop.record(store, revision, ref, [blocker], {},
                    tried=answer["owner_question"], failed={blocker: answer["owner_question"]},
                    changed_work={blocker} if changed else set())
    if need and not already_held and staged:
        environment.ask_access(store, revision, blocker, need)
    elif need and not already_held:
        rule_hits.hit(store, "environment-prerequisite", blocker, 1, "owner-field-check", ref)
    if repairs and answer["outcome"] == "done":
        _record_repair(store, source, revision, execution["repairIds"], repair_changed)
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))


def _record_repair(store, source, revision, ids, changed):
    held = environment.held(store, revision)
    active = {key: reason for key, reason in ids.items() if key not in held}
    loop.record(store, revision, source, active, {}, tried="Returned a candidate for independent QA.",
                failed=active, changed_work=active.keys() if changed else set())


def _ask(store, revision, last, count):
    options = chat.options(
        ("keep", "Keep going", "Resume this builder session."),
        ("qa", "Go to QA now", "Independently check the current candidate."),
        ("other", "Other", "Give your own direction."))
    source = store.cursor().leadReturn
    group = chat.group(chat.ROUND, "How should we continue?", options)
    blocker = last["blocker"]
    proposal = last["owner_question"] or f"The builder still reports being blocked by {blocker}."
    with store.transaction():
        request = chat.request(store, GATE, revision, [group], proposal=proposal,
                               summary="Build progress", source=source, blocker=blocker)
        if request:
            rule_hits.hit(store, STALL, blocker, count, "ask-owner", source, request=request)


def _reply(store, spec, provider, user, ref, item):
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    option = choices[0]["optionId"]
    if option == "other":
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
        store.record(DIRECTION, dict(
            source=source, revision=subject["lead2_revision"], option=option, words=words,
            threshold=[subject["blocker"]] if subject.get("blocker") else []))
        action = "walk-current-candidate" if option == "qa" else "keep-going"
        rule_hits.resolve(store, ref, raw, {source: action})
