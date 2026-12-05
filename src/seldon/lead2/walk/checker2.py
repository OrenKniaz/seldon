"""C1/C15/C23: independently walk one accepted candidate and resume from live receipts."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from seldon.lead2.build import build_brief
from seldon.lead2.common import chat
from seldon.lead2.common.views import observation_label
from seldon.lead2.planning import dream_map, link_observables
from seldon.shared import features, gitwork, inference
from seldon.shared.decisions import Waiting
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import TEXT, array, obj
from seldon.shared.walk_activity import WalkStalled
from . import checker_batches as batches, checker_execution as checks, checker_projection, checker_replay, stalls
from . import checker_events, checker_expectations, coverage

GATE = "Checker direction"
MACRO = obj(flows=TEXT, bindings=array(obj(story=TEXT, feature=TEXT)))
TURN = obj(note=build_brief.STRING, guide_path=build_brief.STRING)
WALK_BRIEF = (
    "Independently check the owner's accepted plan. Choose the surface that decides each claim. "
    "Drive behavior and stress in code. Observe a browser when a person must see the result. "
    "Walk each flow with its linked roles and report each scoped observation while the evidence is in hand. "
    "Use plan.promise, trace and search for details. Leave the product untouched.\n"
)
CHECKER_EXPECTATION = (
    "Before testing call plan.expect_observations with the tuple IDs and what would decide each one. "
    "Use the accepted promise and its failure condition. State what this role would observe in the linked scenario "
    "and include the interruption where it affects that outcome. Where the plan is implicit, state the observation "
    "in plain words.\n"
)
REPORT_BRIEF = (
    "Write reusable tests inside checks/walk. Export an async function from each .cjs file. "
    "Use await require('../kit/checker-assert.cjs')(id, [tupleId], () => assert...) for each named assertion. "
    "Tag the exact tuple IDs that assertion observes, including 'integrated' for its probe. "
    "Check the screen or state the promise is about. For an eventual result, use "
    "await check.waitFor(condition, timeoutMs) inside the assertion, where check is the same imported helper. "
    "Poll the read-only condition until true or a reasonable timeout instead of taking one sample. "
    "If the handoff lacks sign-in details, create your own disposable test accounts and data through the "
    "app's normal sign-up or seed path or its documented recipe. Record what you created so the saved test can recreate it. "
    "Keep fixture setup and actions in the saved suite. "
    "Run plan.run_check(test_file). Cite the expected observation ID, output_ref and assertion in report_result. "
    "Choose pass or defect only when the assertion decides the expected observation. "
    "For a partial observation, name the missing part and extend the test where it can exercise that gap. "
    "Distinguish product defects from setup or test failures. For defects give expected and observed "
    "behavior, steps and severity: Critical (missing/broken promise), Major (main behavior fails), "
    "Standard (usable with friction), Minor (small edge case). Report blockers with the concrete missing proof. "
    "Finish a batch after its IDs have a result, a partial with a gap, a blocker or a reason it does not apply. "
    "Keep reachable untried IDs outstanding. Use blocked for a missing prerequisite and not_applicable "
    "for a scope that does not apply. Give the concrete reason in plan.finish_batch. "
    "Return a brief note and the product guide path, if available."
)
PLANNER_EXPECTATION = (
    "Keep each journey as a whole. The planner's expectedObservation and proof surface decide credit "
    "at each link. Use state readback for state and capture what that role sees for screen. "
    "Judge the cited assertion against that one observable in the journey. Only call expect_observations "
    "for an ID without an expectation. Owner field checks are already unverified locally. Leave those "
    "for the owner. A disposable client can interrupt or drop its own requests to prove retry behavior. "
    "Leave the host's network and real devices alone.\n"
)


def _latest(store, kind, target, *, slot=None):
    return next(((ref, row) for ref, _, row in reversed(store.records(kind))
                 if row["target"] == target and (slot is None or row.get("slot", 0) == slot)),
                (None, {}))


def _thread(store, target, workspace):
    sessions = {row["attempt"]: row["session"] for _, _, row in store.records("call_session")}
    sessions.update({row["attempt"]: row["session"] for _, _, row in store.records("provider_failure")
                     if row.get("session")})
    latest = True
    for ref, _, row in reversed(store.records("attempt")):
        question = store.read(row["question"])
        execution = question.get("execution", {})
        if execution.get("checkerTarget") == target and execution.get("walk") == workspace:
            if latest:
                reconcile_call(store, ref)
                latest = False
            if ref in sessions:
                return sessions[ref]


def _workspace(store, stamp, slot):
    _, work = _latest(store, "lead2_checker_workspace", stamp["target"], slot=slot)
    workspace = work.get("workspace")
    if not workspace or not Path(workspace).is_dir():
        workspace = gitwork.admit(store.root.parent, store.cursor().scratch, stamp["candidate"])
        evidence = Path(store.cursor().scratch) / "walk" / Path(workspace).name
        evidence.mkdir(parents=True, exist_ok=True)
        work = dict(**stamp, workspace=workspace, evidence=str(evidence), replaced=bool(work), slot=slot)
        store.record("lead2_checker_workspace", work)
    checks.stage(workspace)
    return work


def _worker_count():
    raw = os.environ.get("SELDON_CHECKER2_WORKERS", "1")
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def walk(store, snapshot, provider, target, request, last, stories, plan, prior):
    reconcile_call(store)
    project = store.root.parent
    graph = snapshot.graph
    candidate = last["candidate"]
    revision = snapshot.revision
    stamp = dict(target=target, candidate=candidate, revision=revision)
    work = _workspace(store, stamp, 0)
    workspace = work["workspace"]
    scope = dict(project=str(project), revision=revision, candidate=candidate)
    session = _thread(store, target, workspace)
    macro_ref, macro = _latest(store, "lead2_checker_macro", target)
    if not macro_ref:
        question = build_brief.question("LEAD2-WALK", MACRO,
            "Read the full accepted plan first. Identify ordinary journeys, interacting roles and stress "
            "boundaries. Use explicit delivery IDs to bind a story only where the plan leaves membership "
            "implicit. Leave ambiguous links for the owner. Do not start tests yet.",
            **{"Owner's words": store.read(store.cursor().kickoff)["words"],
               "Dream map": dream_map.latest(store), "Accepted revision": revision,
               "Candidate": candidate, "Accepted plan": plan, "Nodes": graph.nodes, "Links": graph.links})
        question["execution"] = dict(walk=workspace, evidence=work["evidence"], planTool=scope,
                                     checkerTarget=target, session=session)

        def save_macro(source, answer):
            scopes = coverage.checklist(graph, stories)
            definitions = (link_observables.active(store, snapshot, plan, scopes)
                           if features.enabled("linkObservables") else {})
            if proof := request.get("fieldOnly"):
                definitions = {**definitions, **{
                    row["link"]: {"surface": "owner", "observable": row["observable"],
                                  "procedure": row["procedure"]}
                    for row in store.read(proof)["answer"].get("field_links", ()) if row["link"] in definitions
                }}
            local, fields, inapplicable = {}, {}, {}
            for key in sorted(definitions.keys() & scopes.keys()):
                row = definitions[key]
                if row["surface"] == "owner":
                    fields[key] = {**row, **scopes[key], "label": observation_label(graph, key)}
                elif row["surface"] == "not_applicable":
                    promise = graph.nodes[scopes[key]["promise"]]
                    label = f"{promise.get('title') or promise['result']} · {observation_label(graph, key)}"
                    inapplicable[key] = dict(label=label, reason=row["observable"])
                else:
                    local[key] = row
            excluded = fields.keys() | inapplicable.keys()
            groups, gaps = batches.batches({k: v for k, v in scopes.items() if k not in excluded},
                                          stories, plan, answer["bindings"])
            if local:
                checker_expectations.bind(store, target, local, planner=plan["link_observables_source"])
            mode = os.environ.get("SELDON_CHECKER2_MODE", "nudge").strip().lower()
            store.record("lead2_checker_macro", dict(**stamp, source=source, batches=groups, gaps=gaps,
                         mode=mode if mode in {"nudge", "pull", "push"} else "nudge",
                         workers=_worker_count(), flows=answer["flows"],
                         **(dict(plannerObservables=True, excludedLinks=sorted(excluded),
                                 ownerFieldChecks=fields, notApplicableLinks=inapplicable) if definitions else {})))

        inference.call(store, provider, question, consume=save_macro)
        macro_ref, macro = _latest(store, "lead2_checker_macro", target)
    turn = {**work, **macro, "macro": macro_ref}
    diagnosis = checker_replay.replay_saved(store, macro_ref, turn, graph, prior)
    source, guide = macro["source"], ""
    _, direction = _latest(store, "lead2_checker_direction", target)
    request = {**request, **direction} if direction else request
    feature_batches = [key for key in macro["batches"] if key != batches.INTEGRATED]
    worker_count = min(macro.get("workers", 1), len(feature_batches))
    works = [work]
    if worker_count > 1:
        works.extend(_workspace(store, stamp, slot) for slot in range(1, worker_count))

    def drive(slot, assigned):
        worker = {**turn, **works[slot], "assigned": assigned}
        try:
            return _drive(store, graph, provider, scope, worker, request, diagnosis)
        finally:
            if worker_count > 1:
                store.close()

    if worker_count > 1:
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            results = [pool.submit(drive, slot, feature_batches if macro["mode"] == "pull"
                                   else feature_batches[slot::worker_count]) for slot in range(worker_count)]
            turns = [result.result() for result in results]
    else:
        turns = [drive(0, feature_batches if prior.get("checker2") else None)]
    pending = batches.pending(store, turn, batches.reports(store, target), all_batches=True)
    if features_due := [batch for batch in pending if batch != batches.INTEGRATED]:
        note = "\n".join(item[2] for item in turns if item[2])
        return _steer(store, turn, note, features_due)
    diagnosis.update(checker_replay.replay_saved(store, macro_ref, turn, graph, prior, integrated=True))
    turns.append(_drive(store, graph, provider, scope, {**turn, "assigned": [batches.INTEGRATED]}, request, diagnosis))
    if pending := batches.pending(store, turn, batches.reports(store, target), all_batches=True):
        return _steer(store, turn, turns[-1][2], pending)
    for reply, path, _ in turns:
        source, guide = reply or source, path or guide
    with store.transaction():
        _close_scopes(store, target)
        _close_attempts(store, target)
        checker_projection.save(store, source, target, snapshot, last, stories, prior, request,
                                turn, macro_ref, guide)
    for finished in works:
        with stalls.attempt(store, finished["workspace"], target, candidate, revision):
            pass


def _drive(store, graph, provider, scope, turn, request, diagnosis):
    target, workspace = turn["target"], turn["workspace"]
    source, guide = None, ""
    rows = batches.reports(store, target)
    while True:
        ref, _ = _latest(store, batches.ATTEMPT, target, slot=turn.get("slot", 0))
        due = batches.pending(store, turn, rows, attempt=ref)
        if not due:
            return source, guide, ""
        batch = next(iter(due)) if turn["mode"] == "push" else None
        progress = batches.progress(rows)
        attempt = _open_attempt(store, turn, batch)
        if turn["mode"] != "pull":
            for key in ([batch] if batch else due):
                checker_events.emit(store, target, attempt, "assigned", batches.tuple_ids(key, due[key]), batch=key)
        question = _question(store, graph, turn, due, batch, diagnosis, request)
        session = _thread(store, target, workspace)
        question["execution"] = dict(walk=workspace, evidence=turn["evidence"], checkerTarget=target,
                                     planTool=dict(**scope, checker=attempt), session=session)
        if turn.get("replaced"):
            question["facts"]["Checker session"] = "Replacement checkout. Continue from the recorded scopes."
        with _record_stalls(store, turn):
            source, answer = inference.call(store, provider, question)
        if answer.get("guide_path"):
            guide = answer["guide_path"]
        rows = batches.reports(store, target)
        after = batches.pending(store, turn, rows, attempt=attempt)
        if after == due and batches.progress(rows) <= progress:
            return source, guide, answer["note"]


@contextmanager
def _record_stalls(store, work):
    try:
        yield
    except WalkStalled as error:
        with stalls.attempt(store, work["workspace"], work["target"], work["candidate"], work["revision"]):
            raise error
        raise Waiting() from error


def _open_attempt(store, turn, batch):
    with store.transaction():
        slot = turn.get("slot", 0)
        ref, old = _latest(store, batches.ATTEMPT, turn["target"], slot=slot)
        if ref and (old["workspace"], old["batch"], old.get("assigned")) == (
                turn["workspace"], batch, turn.get("assigned")):
            return ref
        _close_attempts(store, turn["target"], slot=slot)
        return store.record(batches.ATTEMPT, {**turn, "batch": batch})


def _close_attempts(store, target, *, slot=None):
    closed = {row["attempt"] for _, _, row in store.records(batches.CLOSE)}
    for ref, _, row in store.records(batches.ATTEMPT):
        if row["target"] == target and ref not in closed and (slot is None or row.get("slot", 0) == slot):
            store.record(batches.CLOSE, {"attempt": ref})


def _close_scopes(store, target):
    closed = {key for _, _, row in store.records(batches.BATCH_END) if row["target"] == target
              for key in row.get("accounted", {})}
    reports = {row["tuple"]: row for _, row in batches.reports(store, target) if row["settled"]}
    for key in sorted(reports.keys() - closed):
        checker_events.emit(store, target, reports[key]["attempt"], "closed", (key,))


def _question(store, graph, turn, due, batch, diagnosis, request):
    mode = turn["mode"]
    directions = {
        "nudge": "Choose a feature batch and walk its flows. Continue with other available work.",
        "pull": "Call plan.next() to claim work. Call it again when the current batch is settled.",
        "push": "Continue in the current session on the supplied batch.",
    }
    facts = {"Candidate": turn["candidate"], "Macro flows": turn["flows"],
             "Saved checks to diagnose": diagnosis, "Owner's direction": request.get("direction", ""),
             "Screenshots and artifacts": turn["evidence"]}
    if mode != "pull":
        facts["Batches"] = [batches.describe(store, turn["target"], graph, key, due[key])
                             for key in ([batch] if batch else due)]
    expectation = PLANNER_EXPECTATION if turn.get("plannerObservables") else CHECKER_EXPECTATION
    brief = WALK_BRIEF + expectation + REPORT_BRIEF
    return build_brief.question("LEAD2-WALK", TURN, brief + "\n" + directions[mode] +
        " The integrated batch exercises cross-feature journeys and plausible gaps in the plan. "
        "Report its generic probe using tuple_id integrated, with related plan IDs where known.", **facts)


def _steer(store, turn, note, due):
    options = chat.walk_options()
    repeated = any(row["target"] == turn["target"] for _, _, row in store.records("lead2_checker_direction"))
    if repeated and store.records("provider_setup"):
        options += chat.options(("models", "Change checker models", "Try a stronger model or higher effort."))
    groups = [chat.group(chat.ROUND, "How should the check continue?", options)]
    chat.request(store, GATE, turn["revision"], groups,
                 proposal=f"{note}\n\nOutstanding batches: {', '.join(due)}",
                 summary="Independent walk needs direction", candidate=turn["candidate"], target=turn["target"])


def reply(store, user, ref, item):
    response, words, choices = chat.read_reply(store, user, ref, item)
    picked = next(row["optionId"] for row in choices if row["group"] == chat.ROUND)
    with store.transaction():
        store.record("user_words", {**response, "words": words, "origin": item["origin"]})
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        if picked in {"owner", "pause"}:
            chat.set_paused(store, True)
            raise_after = True
        else:
            store.record("lead2_checker_direction", dict(target=item["subject"]["target"], direction=words))
            raise_after = False
    if raise_after:
        raise Waiting()
    if picked == "models":
        from seldon.shared import model_settings
        config = store.read(store.cursor().kickoff)["setup"]
        model_settings.offer(store, config.get("providerCatalog"), revision=item["subject"]["lead2_revision"],
                             reason="Try a stronger model or higher effort for the checker.")
