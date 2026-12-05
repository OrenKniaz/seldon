"""C9/C18/C23: recover and record builder returns against a captured Git candidate."""

from dataclasses import replace
from pathlib import Path

from seldon.shared import gitwork
from seldon.orchestrator import lead
from seldon.shared.processes import reconcile_call
from . import build_brief
from .build_fields import _fields_for
from seldon.lead2.common.delivery_plan import _deliveries


def _recover(store, spec, last):
    attempts = lead.attempts(store, store.cursor().B)
    if not attempts or any(row["attempt"] == attempts[-1][0] for _, _, row in store.records("attempt_end")):
        return last.get("session"), False
    ref, attempt = attempts[-1]
    reconcile_call(store, ref)
    folder = next(
        (Path(row["folder"]) for _, _, row in store.records("call_started") if row["attempt"] == ref), None
    )
    with store.transaction():
        result, session = (
            lead.recover_return(store, ref, attempt["question"], folder, build_brief.normalise)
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
    demo = execution.get("offeredDemo")
    if answer["outcome"] != "partial" or answer.get("ready_delivery_id") != demo:
        demo = None
    plan_tool = bool(execution.get("planTool"))
    trace = (dict(plan_tool=True, code_map=[], fixes={}, advice=[]) if plan_tool else
             _legacy_trace(spec.snapshot(revision).graph, workspace, candidate, answer, last, selected))
    fields = _fields_for(plan, last, answer)
    body = {
        "candidate": candidate,
        "session": session,
        "workspace": workspace,
        "revision": revision,
        "acknowledged": acknowledged,
        "outcome": answer["outcome"],
        "note": answer["note"],
        "field_checks": [{"id": key, **row} for key, row in fields.items()],
        "remaining": answer["remaining"],
        "demo": demo,
        "repairs": delivered or (last.get("repairs", []) if last.get("outcome") != "done" else []),
        "feedback": sorted(set(last.get("feedback", []) + delivered)),
        **trace,
    }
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
