"""C1/C13: run the builder step and route its work, completion or return."""

from pathlib import Path

from seldon.shared import desktop, gitwork, inference, rule_hits
from seldon.shared.providers import Frozen
from . import build_brief, build_exit, environment, items
from .build_fields import _fields_for, deferred_fields
from .build_return import _recover, _returned, builder_attempts
from .build_tasks import _answer, _scope_question, _task
from .build_walk import _walk
from seldon.lead2.common.delivery_plan import _deliveries, _next_delivery, delivery_after, delivery_index
from seldon.lead2.common.delivery_plan import delivery_progress as delivery_progress
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common.chat import pause_run
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store.graph import Delta
from seldon.lead2.planning.release_change import approved_change, owner_words


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        return _answer(store, spec, provider, user, cursor.decision)
    if _scope_question(store, spec):
        return
    approval = store.read(cursor.B)
    snapshot = spec.snapshot()
    change = approved_change(store, spec, snapshot)
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    new_spec = bool(last) and snapshot.revision != last["revision"]
    workspace = Path(last.get("workspace") or Path(cursor.scratch) / "builder")
    if not gitwork.has_commit(store.root.parent, cursor.candidate):
        pause_run(store, f"Build {cursor.candidate} is unavailable. Restore its Git objects, then resume.")
    session, recovered = _recover(store, spec, last)
    if recovered:
        return
    plan, order, demos = _deliveries(store, approval)
    fields = _fields_for(plan, last) | build_exit.owner_items(store, snapshot.revision, "field")
    dropped = build_exit.owner_items(store, snapshot.revision, "drop")
    limits = loop.limits(store, snapshot.revision)
    held = environment.held(store, snapshot.revision)
    env_items = {row["id"] for row in last.get("remaining", ()) if row.get("status") == items.ENV}
    directions = {row["source"]: row for _, _, row in store.records("lead2_build_direction")}
    local = {key: check for key, check in build_exit.remaining(last).items()
             if key not in fields and key not in dropped and key not in limits and key not in held | env_items}
    repairs = {ref: row for ref, _, row in store.records("lead2_walk_repair") if ref not in last.get("feedback", [])}
    if last and not repairs and build_exit.offer(store, snapshot.revision, cursor.leadReturn, last, local, directions):
        return
    if done := last.get("outcome") == "done":
        from seldon.lead2.walk import builder_proof
        from seldon.shared.processes import UncertainCleanup

        try:
            builder_proof.replay(store, cursor.leadReturn, last)
        except UncertainCleanup as error:
            pause_run(store, str(error))
    if not workspace.exists():
        gitwork.git(store.root.parent, "worktree", "add", "--detach", str(workspace), cursor.candidate)
        session = None
    elif gitwork.git(workspace, "rev-parse", "HEAD") != cursor.candidate:
        gitwork.checkout(workspace, cursor.candidate)
    before = spec.snapshot(last.get("acknowledged") or spec.pins()["B"])
    session = None if repairs else session
    offered = {row["demo"] for _, _, row in store.records("lead2_walk_target")}
    points = store.records("lead2_demo_point")
    demo = next((ref for ref, _, _ in points if ref not in offered), None)
    if demo and not repairs and not done:
        return _walk(store, store.read(demo).get("return", cursor.leadReturn), demo)
    if not (done or local or repairs or new_spec) and build_exit.remaining(last):
        return _walk(store, cursor.leadReturn, None, last.get("repairs", []), change, field_only=cursor.leadReturn)
    later = delivery_after(order, points[-1][2]) if last.get("demo") and points else None
    work, direction = {}, ""
    if repairs:
        work = local
    elif last and (local or not done):
        routed = _task(store, provider, last, snapshot, fields, deferred_fields(plan), new_spec, change, plan,
                       local, directions)
        if routed is None:
            return
        work, direction = routed
    task = "\n".join(f"{key}: {check}" for key, check in work.items())
    if later:
        task = "\n".join(filter(None, (f"Complete {later} · {order[later]}.", task)))
    ordered_ids = list(order)
    shown = {ordered_ids[delivery_index(order, row) - 1] for _, _, row in points}
    next_demo = _next_delivery(demos, shown)
    offered_demo = next_demo if next_demo and next_demo != ordered_ids[-1] and not (repairs or change) else None
    if done and not (local or later or repairs or new_spec) and snapshot.revision == before.revision:
        with store.transaction():
            if spec.snapshot().revision == snapshot.revision and not _scope_question(store, spec):
                _walk(store, cursor.leadReturn, None, last.get("repairs", []), change)
        return
    kickoff = store.read(cursor.kickoff)
    schema = build_brief.lean_work(build_brief.WORK)
    prompt = build_brief.brief(snapshot.graph, order, demos, kickoff["words"])
    facts = {
        "Plan work IDs": items.known(store, snapshot.graph),
        "Delivery references": order,
        "Chosen demo references": demos,
        "Field checks for C": fields,
        "Field checks agreed at B": access_fields(plan),
        **({"Owner-approved delivery exclusions": {key: row["check"] for key, row in dropped.items()}}
           if dropped else {}),
        **({"Local work to finish": task} if task else {}),
        **({"Owner's build direction": direction} if direction else {}),
        **({"Checks waiting for owner access": sorted(held)} if held else {}),
        **({"Last builder report": last["note"]} if last and not repairs else {}),
    }
    facts["QA handoff"] = (
        "Give one command that runs your suite from a fresh checkout, including disposable setup if needed. "
        "For node checks/all.cjs, use builder_test executable 'node' and arguments ['checks/all.cjs']. "
        "Leave executable empty if you have no suite. List its tracked scripts and fixtures "
        "in builder_test_files. Return the normal app entry points, "
        "disposable role accounts and starting records in product_map. On a repair, name the user "
        "journeys affected by shared save/state changes in shared_journeys; use [] for a local fix, "
        "or ['unknown'] if impact is uncertain."
    )
    if store.records("lead2_approved_mock") and (look := desktop.stage_mock(cursor.scratch, workspace)):
        facts["Approved look"] = look
    if offered_demo:
        facts["Next return"] = (
            f"Work toward {offered_demo}. When it is ready for an independent walk, return partial "
            f"with {offered_demo} in ready_delivery_id before starting later work. "
            "Leave ready_delivery_id empty while this delivery needs more work."
        )
        facts["Delivery stories"] = {
            ref: [
                snapshot.graph.nodes[s]["story"] for s in row.get("stories", ()) if s in snapshot.graph.nodes
            ]
            for ref, row in zip(order, plan["build_order"], strict=False)
        }
    if repairs:
        facts["Repair records"] = {ref: {**row, "findings": {
            key: store.read(obs) for key, obs in row["observations"].items() if key not in limits and key not in held
        }} for ref, row in repairs.items()}
    if (
        last.get("advice")
        and not last.get("handoff")
        and (not later or repairs)
        and session
        and session == last.get("session")
        and snapshot.revision == last.get("revision")
        and cursor.candidate == last.get("candidate")
        and gitwork.git(workspace, "rev-parse", "HEAD") == cursor.candidate
    ):
        facts["Candidate validation feedback"] = "\n".join((
            f"Build return {cursor.leadReturn}, writer {session}, candidate {cursor.candidate}, "
            f"spec revision {snapshot.revision}.",
            f"Work on product files in your assigned Git checkout at {workspace}. "
            "Code-map paths are relative to this Git root.",
            *last["advice"],
        ))
    if snapshot.revision != before.revision:
        facts["Accepted changes since your last acknowledgement"] = Delta(
            before.graph, snapshot.graph
        ).describe(references=True) or ["Apply the owner's current wording."]
    if change:
        direction = store.read(change)
        base = direction["subject"]
        words = owner_words(store, direction)
        facts["Owner's change"] = words[-1]
        if words[:-1]:
            facts["Earlier direction on this change"] = words[:-1]
        facts["Release being changed"] = base["candidate"]
        facts["Accepted revision"] = snapshot.revision
        facts["Agreed outcomes by change"] = Delta(spec.snapshot(base["lead2_revision"]).graph,
                                                   snapshot.graph).promises()
    work_ids = work | {key: row["reason"] for repair in facts.get("Repair records", {}).values()
                        for key, row in repair["findings"].items()}
    if not last or later or new_spec:
        work_ids = items.catalog(snapshot.graph) | work_ids
    work_ids = {key: check for key, check in work_ids.items() if key not in held | limits.keys() | dropped.keys()}
    facts["Assigned work IDs"] = list(work_ids)
    earlier = loop.context(store, snapshot.revision, work_ids, work=True)
    if earlier:
        facts["Earlier attempts"] = earlier
    question = build_brief.question("WORK", schema, prompt, **facts)
    question["execution"] = {
        "cwd": str(workspace),
        "session": session,
        "lead": cursor.B,
        "revision": snapshot.revision,
        "offeredDemo": offered_demo,
        "feedback": list(repairs),
        "workIds": work_ids,
        "evidence": str(Path(cursor.scratch) / "build-evidence"),
    }
    try:
        inference.call(
            store, provider, question, normalise=build_brief.normalise,
            consume=lambda ref, answer: _returned(store, spec, ref, answer),
        )
    except Frozen as error:
        if not error.cleanup_verified:
            raise
        attempt, _ = builder_attempts(store, cursor.B)[-1]
        answer = build_brief.normalise({"outcome": "blocked", "note": str(error)}, schema)
        with store.transaction():
            source = store.record("answer", {"attempt": attempt, "answer": answer, "interrupted": True})
            _returned(store, spec, source, answer, error.session)
            store.record("attempt_end", {"attempt": attempt, "result": source})
            rule_hits.hit(store, "provider-silence", attempt, 1, "retain-partial-build", source)
