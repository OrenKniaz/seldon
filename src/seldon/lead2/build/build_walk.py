"""C15/C16: hand a builder delivery and affected repair stories to the independent walk."""

from seldon.shared.states import advance
from seldon.lead2.common import repeated_work as loop


def repair_batches(store, agreed, graph, last, held):
    """The walk supplies outstanding work. A repair order can also select optional items."""
    from seldon.lead2.walk.findings import walk_findings, successors

    pending, closed = walk_findings(store, agreed)
    routes = {}
    for ref, _, order in store.records("lead2_walk_repair"):
        continuing = ref in last.get("repairs", ()) and not last["ready"]
        for key, obs in order["observations"].items():
            routes[obs] = (ref, order)
            if key not in pending and obs not in closed and (ref not in last.get("feedback", ()) or continuing):
                pending[key] = dict(store.read(obs), ref=obs, walk=order["prior"])
    if not pending:
        return {}
    _, waiting, _ = loop.work_guard(store, agreed.revision, pending)
    batches = {}
    for key, row in pending.items():
        promises = {p for old in row.get("promises", ()) for p in successors(graph, old) if p in graph.nodes}
        if key in held or key in waiting or row.get("promises") and not promises:
            continue
        ref, order = routes.get(row["ref"], (row["walk"], {"prior": row["walk"]}))
        batch = batches.setdefault(ref, dict(order, observations={}, findings={}, expected={}))
        if receipt := row.get("reproduction", {}).get("receipt"):
            witness = store.read(receipt)
            row = dict(row, modules=witness["modules"], tests=witness["tests"])
        batch["findings"][key] = row
        batch["observations"][key] = row["ref"]
        batch["expected"].update({p: graph.nodes[p] for p in sorted(promises)})
    return batches


def _walk(store, delivery, repair_refs=(), change=None, *, qa_now=False, interim=()):
    job = store.read(delivery).get("mission")
    request = {"delivery": delivery}
    if interim:
        request.update(interim=True, instruction={"only": sorted(interim)})
    if qa_now and (not job or job["final"]):
        request["qaNow"] = True
    if repair_refs:
        attempt = store.read(store.read(delivery)["attempt"])
        repairs = store.read(attempt["question"])["facts"]["Repair records"]
        request["items"] = {key: obs for row in repairs.values() for key, obs in row["observations"].items()}
    if change and not repair_refs:
        request["prior"] = store.read(change)["subject"]["walk"]
    elif prior := next((ref for ref, _, row in reversed(store.records("lead2_walk")) if "results" in row), None):
        request["prior"] = prior
    with store.transaction():
        target = store.record("lead2_walk_target", request)
        advance(store, "walk", target, failure="")
