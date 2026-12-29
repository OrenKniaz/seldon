"""C20: read live build progress for the front door."""

from pathlib import Path

from seldon.shared.states import LEAD2_BUILT, LEAD2_WALK
from .delivery_plan import _deliveries, delivery_progress


def build_status(spec, store) -> dict:
    cursor = store.cursor()
    if not cursor.B:
        return {}
    _, order, _ = _deliveries(store, store.read(cursor.B))
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    head, workspace = spec.snapshot(), Path(cursor.scratch) / "builder"
    points = [row for _, _, row in store.records("lead2_demo_point")]
    features = {
        order[ref]: state
        for ref, state in delivery_progress(
            order, last, {row.get("delivery") for row in points}, cursor.state, workspace.is_dir(),
            store.read(cursor.checkin) if cursor.checkin else {}
        ).items()
    }
    # A dispatched brief and a returned candidate can be on different revisions.
    work = next((row for _, _, row in reversed(store.records("attempt")) if row["operation"] == "WORK"), None)
    brief = store.read(work["question"])["execution"] if work else {}
    demos = [row["outcome"] for row in points]
    stages = {
        LEAD2_BUILT: "built",
        LEAD2_WALK: "walking",
        "C": "awaiting acceptance",
        "ACCEPTED": "accepted",
        "SCRIPTED_C": "scripted acceptance",
        "STOPPED": "stopped",
    }
    proof = last.get("beadProof", {})
    if proof and last["revision"] == head.revision and last["candidate"] == cursor.candidate:
        from seldon.lead2.walk.walk_record import current_walk, required_checks

        walk = current_walk(store, head.revision)
        required = required_checks(store, walk) if walk else {}
        for row in proof.values():
            promises = {k for root in row["outcomes"] for k in head.graph.follow(root)
                        if head.graph.nodes[k]["kind"] == "promise"}
            if (row["status"] == "checked" and promises and
                    all(required.get(k, {}).get("status") == "passed" for k in promises)):
                row["status"] = "independently-verified"
    else:
        proof = {}
    return {
        **({"beads": proof} if proof else {}),
        "stage": stages.get(cursor.state, "building"),
        "features": features,
        **{key: last.get(key) for key in ("candidate", "session", "note")},
        "acceptedRevision": head.revision,
        "builderRevision": brief.get("revision", last.get("acknowledged")),
        "acknowledgedRevision": last.get("acknowledged"),
        "demos": demos,
        "codeMap": last.get("code_map", []),
        "workspace": str(workspace) if workspace.is_dir() else None,
    }
