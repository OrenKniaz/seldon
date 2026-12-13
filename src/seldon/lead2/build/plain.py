"""C1/C13/R16: let one builder session build, then hand its candidate to independent QA."""

from dataclasses import replace
from pathlib import Path

from seldon.lead2.common import chat, inbox, repeated_work as loop, work_marks
from seldon.lead2.common.delivery_plan import mission, scope
from seldon.lead2.common.views import _details, scope_text
from seldon.lead2.planning.release_change import approved_change, owner_words
from seldon.lead2 import planning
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
WORK = obj(outcome=choice("done", "blocked"), deviations=array(build_brief.STRING),
           launch_recipe=build_brief.STRING, owner_question=build_brief.STRING,
           summary=build_brief.STRING, blocker_id=build_brief.STRING,
           environment_need=build_brief.STRING, environment_check=build_brief.STRING, access_change=build_brief.STRING,
           fresh_copy_guide=build_brief.STRING, demo_users=build_brief.STRING,
           missing_walk_kit={"type": "boolean"}, resolved_access=REFS)
UNIDENTIFIED_WORK = "unidentified-work"

GUIDE = """Build only the assigned delivery and run it yourself. Follow the order in Mission, preserve earlier
behavior and stop at the requested demonstration. Future outcomes are context only.
The approved stack and design decisions in the spec are commitments. Follow them wherever this
delivery uses them. Never silently substitute an alternative. In deviations report each departure
from the approved plan in one line with what was agreed, what you delivered and why. Use [] if none.
Use the supplied headless helper for browser checks. If its Playwright dependency is missing,
set missing_walk_kit true instead of marking env or asking for it in environment_need. Do not install it.
Before reporting a missing tool or runtime, check PATH, standard install directories (including
versioned folders), and the OS registry or package manager. Report the exact commands, paths
and results in environment_check or --check. Use standard path variables in commands so local
addresses stay private. Omit secrets. Distinguish missing from untested.
Keep unrelated access needs separate. List in resolved_access only temporary blocker IDs no longer needed.
At the first missing access, mark it env now or return environment_need even if otherwise done.
Use the listed access ID for both env and blocker_id, otherwise the affected check or repair ID.
Only fill access_change to reopen an answered need when new facts change the access required.
Describe what changed. A new attempt or revision alone changes nothing. In owner_question say
what to make available, why, for how long and the exact action needed. Never ask for secrets.
Respect earlier answers. Don't probe again. Use only approved stand-ins and finish unrelated work.
Only run a real check when listed as granted, within the owner's limits. Never infer permission
to open connections, change devices or reboot. Leave access setup to the owner.
Build to the approved mock when supplied.
For a web app, keep the approved first screen intact and make 390px screens clean and usable,
with clear headers, empty states and comfortable touch targets. Document one launch recipe and seeded
demo users for QA. Return the exact startup commands in launch_recipe, the tracked guide path in
fresh_copy_guide and disposable demo identities in demo_users (no secrets). Say done when this delivery is ready for QA. If you cannot
continue, return blocked and identify what blocks you. Give the supplied plan or repair ID in blocker_id.
Leave environment_need empty for plan work. Use owner_question for any
decision you need from the owner. Leave Git commits to Seldon. In summary write a short commit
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
    if inbox.urgent(notes) or notes.keys() & last.get("needs_scope", ()):
        return planning.step(store, provider, user)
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
    grants = environment.grants(store, revision)
    directed = bool(notes or direction.get("planner"))
    if same_scope and handoff and not grants and not directed:
        if last["outcome"] == "blocked" and last.get("repairs"):
            with store.transaction():
                _record_repair(store, cursor.leadReturn, revision, last["repair_ids"], last["repair_changed"])
                return _walk(store, cursor.leadReturn, last["repairs"], change, qa_now=True)
        return _walk(store, cursor.leadReturn, last.get("repairs", ()), change,
                     qa_now=last["outcome"] == "blocked")
    if same_scope and blocker and not environment_blocked and not direction and not grants and not notes:
        history, due, _ = loop.work_guard(store, revision, [blocker])
        if blocker in due:
            return _ask(store, revision, last, len(history[blocker]))

    approved = store.read(job["plan"])
    snapshot, plan = scope(snapshot, approved, job)
    existing = brownfield.latest(store)
    workspace = Path(cursor.scratch) / "builder"
    if not workspace.exists():
        gitwork.git(store.project, "worktree", "add", "--detach", str(workspace), cursor.candidate)
        session = None
    elif gitwork.git(workspace, "rev-parse", "HEAD") != cursor.candidate:
        chat.pause_run(store, f"Builder HEAD changed. Reconcile {workspace} with {cursor.candidate} before resume.")
    continuation = bool(session and same_scope)
    repairs = sorted(fresh) if fresh else last.get("repairs", []) if same_scope and not handoff else []
    graph = snapshot.graph
    held = environment.held(store, revision, granted=grants)
    findings = {ref: {**store.read(ref), "findings": {
        key: store.read(obs) for key, obs in store.read(ref)["observations"].items() if key not in held}}
        for ref in repairs}
    repair_ids = {key: row["reason"] for repair in findings.values()
                  for key, row in repair["findings"].items()}
    held |= loop.limits(store, revision).keys() - repair_ids.keys()
    if repairs and not repair_ids and not grants and not last.get("environment_need") and not directed:
        return _walk(store, cursor.leadReturn, repairs, change, qa_now=True)
    nodes = {
        ref: row
        for ref, row in graph.nodes.items()
        if row["kind"] in ("person", "story", "promise", "design", "interface")
    }
    facts = {"Approved spec": {"outcomes": nodes, "links": [
        (left, right) for left, right in graph.links if left in nodes and right in nodes]}}
    facts["Headless helper"] = str(Path(desktop.__file__).with_name("kit") / "browser.cjs")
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
    owed, _ = environment.release(store, revision)
    if held:
        facts["Verification on hold"] = {key: owed.get(key, "On hold") for key in sorted(held)}
    if grants:
        facts["Granted checks"] = grants
    if same_scope and blocker not in grants and (need := last.get("environment_need")):
        facts["Finish the remaining work"] = (
            f"Verification of {blocker} needs access: {need} "
            "Finish everything else without it. Return done when the rest is ready for QA.")
    if change:
        facts["Owner's change"] = owner_words(store, store.read(change))[-1]
    if direction.get("words"):
        facts["Planner direction" if direction.get("planner") else "Owner's direction"] = direction["words"]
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
    if plan.get("access") or held:
        schema = obj(**WORK["properties"], dependencies=array(obj(access=build_brief.STRING, promises=REFS)))
        prompt += ("\nIn dependencies, link access IDs to the promise or repair IDs needing real access. "
                   "Use [] if none. A local substitute only proves local behavior.")
    if grants:
        schema = obj(**schema["properties"], real_checks=array(obj(
            id=build_brief.STRING, passed={"type": "boolean"}, observed=build_brief.STRING, file=build_brief.STRING)))
        prompt += ("\nRun only the granted real checks within the listed limits, once on the final candidate. "
                   "In real_checks report the access ID, actual observation, whether it passed and the file "
                   "saved in SELDON_EVIDENCE_DIR. Leave unavailable checks out. Never report a stand-in here.")
    question = build_brief.question("WORK", schema, prompt, **facts)
    if session:
        question["renderContext"]["resumePrompt"] = "Continue." if continuation and not grants else prompt
    inbox.attach(question, notes, building=True)
    access = {row["id"] for row in plan.get("access", ()) if row.get("id")} | owed.keys()
    work_marks.attach(store, question, revision, facts["Plan references"], access)
    turn = question["execution"]["markTool"]["turn"]
    question["execution"].update(
        cwd=str(workspace), lead=cursor.B, mission=job, session=session, revision=revision, feedback=repairs,
        continued=continuation, repairIds=repair_ids, planIds=sorted(references.keys() | held),
        evidence=str(Path(cursor.scratch) / "build-evidence" / turn / "findings"))
    if existing:
        question["execution"]["projectRules"] = True
    inference.call(store, provider, question, normalise=_normalise,
                   consume=lambda ref, answer: _returned(store, spec, ref, answer))


def _returned(store, spec, source, answer, session=None):
    cursor = store.cursor()
    attempt = store.read(source)["attempt"]
    question = store.read(store.read(attempt)["question"])
    execution = question["execution"]
    notes = question["facts"].get(inbox.INPUT, {})
    if not answer.get("needs_scope"):
        inbox.record(store, source, notes, answer)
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
    repair_changed = changed or bool(execution["continued"] and last.get("repair_changed"))
    plan = store.read(store.read(cursor.B)["subject"]["plan"])
    fields = deferred_fields(plan) if job["final"] else {}
    ids = set(execution["planIds"])
    dependencies = {key: sorted(set(refs) & ids) for key, refs in last.get("dependencies", {}).items()
                    if key in ids}
    for link in answer.get("dependencies", ()):
        key = link["access"].lstrip("$")
        if key in ids:
            linked = {ref.lstrip("$") for ref in link["promises"]} & ids
            dependencies[key] = sorted(set(dependencies.get(key, ())) | linked)
    aliases = {ref: key for key, refs in dependencies.items() for ref in refs if ref not in dependencies}
    for _, _, mark in store.records(work_marks.RECORD):
        if (mark["status"] == "env" and mark.get("previous", "") == cursor.leadReturn
                and mark["revision"] == revision):
            key = aliases.get(mark["id"], mark["id"])
            environment.ask_access(store, revision, key, mark["need"], question=mark["question"], probe=mark["probe"])
    blocker, need = "", answer.get("environment_need", "")
    if answer["outcome"] == "done":
        resolved = {key.lstrip("$") for key in answer.get("resolved_access", ())}
        if last.get("revision") == revision and last.get("outcome") == "blocked":
            temporary = f"access-{job['destination']}"
            if last.get("blocker") == temporary:
                resolved.add(temporary)
        environment.supersede(store, revision, resolved, source)
    opened = None
    if answer["outcome"] != "done" or need:
        blocker = answer["blocker_id"].lstrip("$")
        if blocker not in ids:
            blocker = f"access-{job['destination']}" if need else UNIDENTIFIED_WORK
        if need:
            blocker = aliases.get(blocker, blocker)
            opened = environment.ask_access(store, revision, blocker, need, question=answer["owner_question"],
                                            probe=answer.get("environment_check", ""),
                                            change=answer.get("access_change", ""), temporary=True)
    unavailable = bool(need or blocker in environment.held(store, revision))
    ref = store.record("lead2_return", dict(
        candidate=candidate, branch=branch, workspace=workspace, revision=revision, acknowledged=revision,
        needs_scope=list(notes) if answer.get("needs_scope") else [],
        session=returned_session(store, attempt, session or execution.get("session")),
        mission=job, attempt=attempt, deviations=answer.get("deviations", []),
        outcome="demo" if not job["final"] and answer["outcome"] == "done" else answer["outcome"],
        owner_question=answer["owner_question"] or (
            last.get("owner_question", "") if blocker == last.get("blocker") else ""),
        launch_recipe=answer["launch_recipe"] or last.get("launch_recipe", ""),
        fresh_copy_guide=answer.get("fresh_copy_guide") or last.get("fresh_copy_guide", ""),
        demo_users=answer.get("demo_users") or last.get("demo_users", ""),
        missing_walk_kit=answer.get("missing_walk_kit", False),
        blocker=blocker, environment_blocked=unavailable, environment_need=need if opened else "",
        environment_check=answer.get("environment_check", ""),
        dependencies=dependencies, field_checks=[dict(id=key, **row) for key, row in fields.items()],
        repairs=repairs, feedback=sorted(set(last.get("feedback", ())) | set(repairs)),
        repair_ids=execution["repairIds"], repair_changed=repair_changed,
        code_map=last.get("code_map", []), fixes=last.get("fixes", {})))
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))
    environment.record_checks(store, question, answer, ref, candidate)
    if blocker and not unavailable:
        loop.record(store, revision, ref, [blocker], {},
                    tried=answer["owner_question"], failed={blocker: answer["owner_question"]},
                    changed_work={blocker} if changed else set())
    if repairs and answer["outcome"] == "done":
        _record_repair(store, source, revision, execution["repairIds"], repair_changed)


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
