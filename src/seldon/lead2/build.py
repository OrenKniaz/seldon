"""C1/C16/C18/C23: run one plain builder from B to a captured candidate."""

from dataclasses import replace
from pathlib import Path

from .. import desktop, gitwork, inference, lead
from ..processes import reconcile_call
from ..providers import Frozen
from ..states import LEAD2_BUILT, LEAD2_READY, LEAD2_RUN, LEAD2_WALK, advance
from . import build_brief, chat
from .graph import Delta
from .views import changed_promises, delivery_name

def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        return _answer(store, spec, user, cursor.decision)
    if _scope_question(store, spec):
        return
    approval = store.read(cursor.B)
    workspace = Path(cursor.scratch) / "builder"
    if not workspace.exists():
        gitwork.git(store.root.parent, "worktree", "add", "--detach", str(workspace), cursor.candidate)
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    session, recovered = _recover(store, spec, last)
    if recovered:
        return
    before = spec.snapshot(last.get("acknowledged") or spec.pins()["B"])
    snapshot = spec.snapshot()
    repairs = {ref: row for ref, _, row in store.records("lead2_walk_repair")
               if ref not in last.get("feedback", [])}
    offered = {row["demo"] for _, _, row in store.records("lead2_walk_target")}
    points = store.records("lead2_demo_point")
    demo = next((ref for ref, _, _ in points if ref not in offered), None)
    if demo and not repairs and last.get("outcome") != "done":
        return _walk(store, store.read(demo).get("return", cursor.leadReturn), demo)
    done = last.get("outcome") == "done"
    task = "" if done else _task(store, provider, last, snapshot)
    if task is None:
        return
    if not task and snapshot.revision == before.revision and not repairs:
        with store.transaction():
            if spec.snapshot().revision == snapshot.revision and not _scope_question(store, spec):
                ref = cursor.leadReturn
                if not done:
                    ref = store.record("lead2_return", {**last, "outcome": "done", "remaining": [], "handoff": ref})
                    store.cursor(replace(store.cursor(), leadReturn=ref))
                _walk(store, ref, None, last.get("repairs", []))
        return
    task = task or "Apply only the approved changes or selected repairs below. Keep field checks for C."
    order, demos = _deliveries(store, approval)
    next_demo = next((ref for ref in demos if ref not in {row.get("delivery") for _, _, row in points}), None)
    intermediate = next_demo and next_demo != next(reversed(order)) and not repairs
    prompt = (f"Continue: {task}" if session else
              build_brief.brief(snapshot.graph, order, demos, store.read(cursor.kickoff)["words"]))
    facts = {"Delivery references": order, "Chosen demo references": demos,
             "Already declared field checks": build_brief.field_checks(last)}
    if store.records("lead2_approved_mock") and (look := desktop.stage_mock(cursor.scratch, workspace)):
        facts["Approved look"] = look
    if intermediate:
        facts["Next return"] = f"Return partial at {next_demo}, with that ID in delivery_id, before later work."
        plan = store.read(approval["subject"]["plan"])["build_order"]
        facts["Delivery stories"] = {ref: [snapshot.graph.nodes[s]["story"] for s in row.get("stories", ())
                                          if s in snapshot.graph.nodes] for ref, row in zip(order, plan)}
    if repairs:
        facts["Repair records"] = {ref: {**row, "findings": {key: store.read(obs) for key, obs in row["observations"].items()}}
                                   for ref, row in repairs.items()}
    if snapshot.revision != before.revision:
        facts["Accepted changes since your last acknowledgement"] = Delta(
            before.graph, snapshot.graph).describe(references=True) or ["Apply the owner's current wording."]
    question = build_brief.question("WORK", build_brief.WORK, prompt, **facts)
    question["execution"] = {"cwd": str(workspace), "session": session, "lead": cursor.B,
                             "revision": snapshot.revision, "feedback": list(repairs)}
    try:
        inference.call(store, provider, question, normalise=build_brief.normalise,
                       consume=lambda ref, answer: _returned(store, spec, ref, answer, session))
    except Frozen as error:
        if not error.cleanup_verified:
            raise
        attempt, _ = lead.attempts(store, cursor.B)[-1]
        answer = build_brief.normalise({"outcome": "blocked", "note": str(error)}, build_brief.WORK)
        with store.transaction():
            source = store.record("answer", {"attempt": attempt, "answer": answer, "interrupted": True})
            _returned(store, spec, source, answer, error.session or session)
            store.record("attempt_end", {"attempt": attempt, "result": source})

def _walk(store, delivery, demo, repair_refs=()):
    request = {"delivery": delivery, "demo": demo}
    repairs = [store.read(ref) for ref in repair_refs]
    if repairs and "prior" in repairs[-1]:
        prior = store.read(repairs[-1]["prior"])
        last = store.read(delivery)
        previous = store.read(store.read(prior["target"])["delivery"])
        items = {key: obs for row in repairs for key, obs in row["observations"].items()}
        changed = set(gitwork.git(store.root.parent, "diff", "--name-only", "--no-renames", "-z",
                                  prior["candidate"], last["candidate"], binary=True).decode().split("\0")) - {""}
        paths = {}
        for row in previous["code_map"] + last["code_map"]:
            paths.setdefault(row["promise"], set()).update(row["modules"] + row["tests"])
        mapped = {ref: set().union(*(paths.get(p, ()) for p in row["promises"]))
                  for ref, row in prior["stories"].items()}
        selected = {story for row in repairs for story in row["stories"]}
        broad = changed - set().union(*(mapped.get(story, ()) for story in selected))
        touched = [ref for ref, files in mapped.items() if broad or not selected or ref in selected or changed & files]
        request.update(prior=repairs[-1]["prior"], stories=sorted(touched),
                       items=items, changed=sorted(changed))
    with store.transaction():
        target = store.record("lead2_walk_target", request)
        advance(store, "walk", target, transitions=LEAD2_RUN)

def _deliveries(store, approval):
    plan = store.read(approval["subject"]["plan"])["build_order"]
    order = {f"delivery-{i}": delivery_name(item) for i, item in enumerate(plan, 1)}
    demos = [ref for ref in order if ref in approval["demonstrations"]]
    return order, demos

def delivery_progress(order, last, shown, state, started):
    reached = max((i for i, ref in enumerate(order, 1) if ref in shown), default=0)
    if last.get("outcome") == "done":
        return dict.fromkeys(order, "under review" if state in (LEAD2_READY, LEAD2_WALK, LEAD2_BUILT) else "passed")
    return {ref: ("under review" if state == LEAD2_WALK else "passed") if i < reached else
            "building" if started and i == reached and state == LEAD2_READY else "planned"
            for i, ref in enumerate(order)}

def _scope_question(store, spec):
    head = spec.snapshot()
    declined = {row["proposal"] for _, _, row in store.records("lead2_scope_declined")}
    proposals = (p for p in spec.proposals() if p.parent == head.revision and p.revision not in declined)
    if proposal := next(proposals, None):
        chat.request(store, "scope", proposal.revision, [chat.gate_group("scope")],
                     proposal="\n".join(changed_promises(head.graph, proposal.graph, detailed=True)),
                     summary="Change the agreed scope during the build")
    return proposal is not None

def _answer(store, spec, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    revision = item["subject"]["lead2_revision"]
    with store.transaction():
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if item["gate"] == "Build question":
            field = item["subject"].get("field_question")
            store.record("lead2_build_direction", {"source": item["subject"]["source"], "reply": raw,
                "work": "" if field else words, "field_question": field})
        elif (spec.snapshot(revision).parent == spec.snapshot().revision and not reply.get("words")
              and not any(c["text"] for c in choices)
              and any(c["group"] == chat.ROUND and c["optionId"] == chat.APPROVE for c in choices)):
            setup = store.read(store.cursor().kickoff)["setup"]
            approval = store.record("approval", {"request": ref, "subject": item["subject"],
                "userWords": raw, "effect": "approve", "scripted": setup.get("scriptedUser", False)})
            spec.bind_decision("scope", revision, approval)
        else:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})

def _task(store, provider, last, snapshot):
    if not last or last["outcome"] == "done":
        return "finish the remaining work"
    if last["outcome"] == "partial" and last.get("demo"):
        return last["note"]
    source = store.cursor().leadReturn
    for _, _, advice in reversed(store.records("lead2_build_direction")):
        if advice["source"] == source and "work" in advice:
            return advice["work"] or ("" if advice.get("field_question") else "Continue the local work.")
    fields = build_brief.field_checks(last)
    local = {row["id"]: row["check"] for row in last.get("remaining", ()) if row["id"] not in fields}
    facts = {"Builder report": last["note"], "Local work": local, "Field checks": fields,
             "Accepted spec": list(snapshot.graph.nodes.values())}
    task = ("Return work by shown ID. Field checks go to the walk and C as limits. "
            "Do not propose the same proof in new words. Use new_checks only for distinct, necessary local checks. "
            "If nothing local remains, give empty lists. Ask a question with options only when the owner must "
            "decide. Name its field_id if asking the owner to test on their phone now or accept that limit. "
            "Either choice keeps field proof with the owner.")
    _, answer = inference.call(store, provider, build_brief.question("LEAD2-STEER", build_brief.STEER, task, **facts),
                               normalise=build_brief.normalise)
    fields_asked = {row["field_id"] for row in answer["questions"] if row["field_id"] in fields}
    groups = [g for g in chat.product_groups(answer["questions"]) if len(g["options"]) >= 2]
    if groups:
        chat.request(store, "Build question", snapshot.revision, groups, proposal=last["note"],
                     summary=groups[0]["question"], source=source, field_question=sorted(fields_asked))
        return None
    new = answer["new_checks"]
    if fields and new:
        ask = build_brief.question("LEAD2-STEER", build_brief.obj(matches=build_brief.MATCH),
            "For each proposed check in order, say equivalent true or false against the field checks. "
            "If true, return the existing field ID. A different wording does not make a check new.",
            **{"Proposed checks": new, "Field checks": fields})
        _, match = inference.call(store, provider, ask)
        new = [check for check, row in zip(new, match["matches"]) if not row["equivalent"] and not row["field_id"]]
    work = "\n".join([*(local[key] for key in answer["work"] if key in local), *new])
    store.record("lead2_build_direction", {"source": source, "work": work, "field_question": bool(fields)})
    return work if fields or work else "Continue the local work."

def _recover(store, spec, last):
    attempts = lead.attempts(store, store.cursor().B)
    if not attempts or any(row["attempt"] == attempts[-1][0] for _, _, row in store.records("attempt_end")):
        return last.get("session"), False
    ref, attempt = attempts[-1]
    reconcile_call(store, ref)
    folder = next((Path(row["folder"]) for _, _, row in store.records("call_started")
                   if row["attempt"] == ref), None)
    with store.transaction():
        result, session = (lead.recover_return(store, ref, attempt["question"], folder, build_brief.normalise)
                           if folder else (None, None))
        if result:
            _returned(store, spec, result, store.read(result)["answer"], session)
            store.record("attempt_end", {"attempt": ref, "result": result})
    return session or last.get("session"), bool(result)

def _returned(store, spec, source, answer, session):
    cursor = store.cursor()
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    attempt = store.read(source)["attempt"]
    execution = store.read(store.read(attempt)["question"])["execution"]
    delivered = [] if store.read(source).get("interrupted") else execution["feedback"]
    selected = {key for ref in delivered for key in store.read(ref)["defects"]}
    if any(row["finding"] not in selected for row in answer["fixes"]):
        inference.correct(store, source, answer, ["Use the exact finding IDs: " + ", ".join(sorted(selected))])
    session = next((row["session"] for _, _, row in reversed(store.records("call_session"))
                    if row["attempt"] == attempt), session)
    revision = execution["revision"]
    graph = spec.snapshot(revision).graph
    workspace = execution["cwd"]
    candidate = _capture(workspace)
    acknowledged = (revision if answer["acknowledged"] else
                    last.get("acknowledged") or spec.pins()["B"])
    order, demos = _deliveries(store, store.read(cursor.B))
    demo = answer.get("delivery_id")
    shown = {row.get("delivery", row["outcome"]) for _, _, row in store.records("lead2_demo_point")}
    if demo not in demos or demo in shown or order[demo] in shown:
        demo = None
    entries = {entry.decode().split("\t", 1)[1] for entry in gitwork.tree_entries(workspace, candidate)
               if entry.startswith((b"100644 blob ", b"100755 blob "))}
    code_map, errors = _code_map(graph, entries, answer["code_map"])
    updated = {row["promise"] for row in code_map}
    retained, _ = _code_map(graph, entries, [row for row in last.get("code_map", []) if row["promise"] not in updated])
    outcome = answer["outcome"]
    fields = build_brief.field_checks(last) | build_brief.field_checks(answer)
    if fields and not answer["remaining"] and not demo and outcome == "partial":
        outcome = "done"
    if outcome == "partial" and not demo and not answer["remaining"]:
        inference.correct(store, source, answer,
                          ["Keep going: return done, or blocked only with a question the person must answer."])
    if answer.get("correction_note"):
        errors.append(answer["correction_note"])
    fixes = {key: {"candidate": candidate} for key in sorted(selected)}
    paths = {key: {p for row in retained + code_map for p in row[key]} for key in ("modules", "tests")}
    for row in answer["fixes"]:
        if row["finding"] in fixes:
            fixes[row["finding"]].update(cause=row["cause"], **{key: sorted(paths[key].intersection(row[key])) for key in paths})
    body = {"candidate": candidate, "session": session, "revision": revision,
            "acknowledged": acknowledged, "outcome": outcome, "note": answer["note"],
            "field_checks": [{"id": key, **row} for key, row in fields.items()],
            "remaining": answer["remaining"],
            "fixes": {**last.get("fixes", {}), **fixes},
            "demo": demo,
            "code_map": retained + code_map, "advice": errors,
            "repairs": delivered or (last.get("repairs", []) if last.get("outcome") != "done" else []),
            "feedback": sorted(set(last.get("feedback", []) + delivered))}
    ref = store.record("lead2_return", body)
    if demo:
        store.record("lead2_demo_point", dict(delivery=demo, index=list(order).index(demo) + 1,
                                              outcome=order[demo], **{"return": ref}))
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))

def _capture(workspace):
    head = gitwork.git(workspace, "rev-parse", "HEAD")
    gitwork.git(workspace, "add", "-A")
    tree = gitwork.git(workspace, "write-tree")
    if tree == gitwork.git(workspace, "rev-parse", f"{head}^{{tree}}"):
        return head
    candidate = gitwork.commit(workspace, tree, head)
    gitwork.git(workspace, "update-ref", "HEAD", candidate, head)
    return candidate

def _code_map(graph, files, rows):
    aliases = build_brief.promise_refs(graph)
    promises = set(aliases.values())
    entries, errors = {}, []
    for row in rows:
        label = row["promise"]
        ref = aliases.get(label, label)
        if ref not in promises:
            errors.append(f"Map row {label!r}: give one shown promise ID for those files.")
            continue
        entry = entries.setdefault(ref, {"promise": ref, "modules": [], "tests": []})
        for key in ("modules", "tests"):
            for raw in row[key]:
                path = raw.replace("\\", "/").removeprefix("./")
                if path not in files:
                    errors.append(f"{ref} {key}: replace {raw!r} with a tracked repository-relative path.")
                elif path not in entry[key]:
                    entry[key].append(path)
    return list(entries.values()), errors
