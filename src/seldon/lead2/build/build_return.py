"""C9/C18/C23: recover and record builder returns against a captured Git candidate."""

import json
from dataclasses import replace
from pathlib import Path

from seldon.shared import gitwork
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.providers import recorded
from seldon.shared.schema import validate
from . import build_brief, environment, items
from .build_fields import _fields_for
from .build_exit import owner_items
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.common.delivery_plan import _deliveries


def builder_attempts(store, assignment):
    return [(ref, body) for ref, _, body in store.records("attempt")
            if store.read(body["question"]).get("execution", {}).get("lead") == assignment]


def recover_recording(question, folder):
    """Read the native return and recover the thread from a stopped builder."""
    receipt = folder / "result.json"
    result = json.loads(receipt.read_text("utf-8")) if receipt.is_file() else None
    if result is not None and not result["cleanupVerified"]:
        raise UncertainCleanup("Builder cleanup is unverified. Inspect " + str(receipt))
    stdout = folder / "stdout.bin"
    output = stdout.read_text("utf-8", errors="replace") if stdout.is_file() else ""
    native = recorded(folder)
    session = native.session(output) or question["execution"].get("session")
    if result is None or result["timedOut"]:
        return None, session
    try:
        return native.answer(output), session
    except RuntimeError:
        return None, session


def recover_return(store, attempt, question, folder):
    """Recover a finished builder receipt, or carry its recorded thread into the next turn."""
    question = store.read(question)
    answer, session = recover_recording(question, folder)
    if answer is None:
        return None, session
    try:
        try:
            body = json.loads(answer)
        except ValueError:
            body = answer
        raw = build_brief.normalise(body, question["schema"])
        validate(raw, question["schema"])
    except ValueError as error:
        store.record("invalid_lead_receipt", {"attempt": attempt, "error": str(error)})
        return None, session
    return store.record("answer", {"attempt": attempt, "kind": "WORK", "answer": raw,
                                   "recovered": True}), session


def _recover(store, spec, last):
    attempts = builder_attempts(store, store.cursor().B)
    if not attempts or any(row["attempt"] == attempts[-1][0] for _, _, row in store.records("attempt_end")):
        return last.get("session"), False
    ref, attempt = attempts[-1]
    reconcile_call(store, ref)
    folder = next(
        (Path(row["folder"]) for _, _, row in store.records("call_started") if row["attempt"] == ref), None
    )
    with store.transaction():
        result, session = (
            recover_return(store, ref, attempt["question"], folder)
            if folder
            else (None, None)
        )
        if result:
            _returned(store, spec, result, store.read(result)["answer"], session)
            store.record("attempt_end", {"attempt": ref, "result": result})
    return session or last.get("session"), bool(result)


def _returned(store, spec, source, answer, session=None):
    cursor = store.cursor()
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    attempt = store.read(source)["attempt"]
    execution = store.read(store.read(attempt)["question"])["execution"]
    delivered = [] if store.read(source).get("interrupted") else execution["feedback"]
    selected = {key for ref in delivered for key in store.read(ref)["defects"]}
    session = next(
        (
            row["session"]
            for _, _, row in reversed(store.records("call_session"))
            if row["attempt"] == attempt
        ),
        session or execution.get("session"),
    )
    revision = execution["revision"]
    workspace = execution["cwd"]
    candidate = _capture(workspace, pin=True)
    acknowledged = revision if answer["acknowledged"] else last.get("acknowledged") or spec.pins()["B"]
    plan, order, _ = _deliveries(store, store.read(cursor.B))
    graph = spec.snapshot(revision).graph
    trace = _legacy_trace(graph, workspace, candidate, answer, last, selected)
    assigned = execution.get("workIds", {})
    verified = items.normalise(store, graph, answer, assigned)
    statuses = {row["id"]: row for row in answer["remaining"] if "status" in row}
    outcome = "partial" if statuses else answer["outcome"]
    demo = execution.get("offeredDemo")
    if outcome != "partial" or answer.get("ready_delivery_id") != demo:
        demo = None
    remaining = {row["id"]: row["check"] for row in answer["remaining"] if row["id"]}
    declined = {row["id"] for row in answer.get("cannot_complete", ())}
    reported_limits = declined | {row["id"] for row in answer.get("retry", ()) if row["different"] is False}
    tried = {key: " ".join(filter(None, (answer["note"], trace["fixes"].get(key, {}).get("cause"))))
             for key in remaining.keys() | assigned.keys() | selected | declined}
    unresolved = {key: assigned[key] for key in assigned.keys() & reported_limits}
    unresolved.update({key: "Pending independent recheck: " + assigned[key]
                       for key in (selected & assigned.keys()) - reported_limits})
    limited = (loop.record(store, revision, source, tried, answer, tried=tried, failed=unresolved | remaining,
                           statuses=statuses)
               if not store.read(source).get("interrupted") else set())
    continuing_repair = last.get("loopPhase") == "repair" and last["outcome"] != "done"
    phase = "repair" if selected or continuing_repair else "build"
    if statuses or verified:
        loop.round_result(store, revision, phase, source, statuses or assigned, verified - remaining.keys())
    for row in answer["remaining"]:
        if row.get("status") == items.ENV:
            environment.offer(store, revision, row)
    fields = _fields_for(plan, last, answer) | owner_items(store, revision, "field")
    body = {
        "candidate": candidate,
        "session": session,
        "workspace": workspace,
        "revision": revision,
        "acknowledged": acknowledged,
        "outcome": outcome,
        "loopSource": source,
        "loopPhase": phase,
        "note": answer["note"],
        "field_checks": [{"id": key, **row} for key, row in fields.items()],
        "remaining": answer["remaining"],
        **({"limited": sorted(limited)} if limited else {}),
        **({"prerequisites": answer["prerequisites"]} if answer.get("prerequisites") else {}),
        "demo": demo,
        "repairs": delivered or (last.get("repairs", []) if last.get("outcome") != "done" else []),
        "feedback": sorted(set(last.get("feedback", []) + delivered)),
        **trace,
        **({"builder_test_files": answer["builder_test_files"] or last.get("builder_test_files", [])}
           if "builder_test_files" in answer else {}),
        **{key: answer[key] for key in ("shared_journeys", "product_map") if key in answer},
    }
    if command := answer.get("builder_test"):
        executable = command["executable"]
        body["builder_test"] = ([executable, *command["arguments"]] if executable
                                else last.get("builder_test", []))
    ref = store.record("lead2_return", body)
    if demo:
        store.record(
            "lead2_demo_point",
            dict(delivery=demo, index=list(order).index(demo) + 1, outcome=order[demo], **{"return": ref}),
        )
    store.cursor(replace(cursor, leadReturn=ref, candidate=candidate, failure=""))


def _legacy_trace(graph, workspace, candidate, answer, last, selected):
    entries = {
        entry.decode().split("\t", 1)[1]
        for entry in gitwork.tree_entries(workspace, candidate)
        if entry.startswith((b"100644 blob ", b"100755 blob "))
    }
    code_map, errors = _code_map(graph, entries, answer["code_map"])
    updated = {row["promise"] for row in code_map}
    retained, _ = _code_map(
        graph, entries, [row for row in last.get("code_map", []) if row["promise"] not in updated]
    )
    if answer.get("correction_note"):
        errors.append(answer["correction_note"])
    fixes = {key: {"candidate": candidate} for key in sorted(selected)}
    paths = {key: {p for row in retained + code_map for p in row[key]} for key in ("modules", "tests")}
    for row in answer["fixes"]:
        if row["finding"] in fixes:
            fixes[row["finding"]].update(
                cause=row["cause"], **{key: sorted(paths[key].intersection(row[key])) for key in paths}
            )
    return dict(fixes={**last.get("fixes", {}), **fixes}, code_map=retained + code_map, advice=errors)


def _capture(workspace, *, pin=False):
    head = gitwork.git(workspace, "rev-parse", "HEAD")
    gitwork.git(workspace, "add", "-A")
    tree = gitwork.git(workspace, "write-tree")
    candidate = head
    if tree != gitwork.git(workspace, "rev-parse", f"{head}^{{tree}}"):
        candidate = gitwork.commit(workspace, tree, head)
        gitwork.git(workspace, "update-ref", "HEAD", candidate, head)
    if pin:
        gitwork.git(workspace, "update-ref", f"refs/seldon/product/{candidate}", candidate)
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
