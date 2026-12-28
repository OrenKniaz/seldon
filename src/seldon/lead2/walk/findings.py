"""C10/C15/C23: a finished walk owns a finding until proof or an owner decision."""

from seldon.lead2.store import SpecStore
from .check_results import required_checks, step_id, uses_current_qa
from .observations import observation


def successors(graph, promise):
    return [promise] if promise in graph.nodes else graph.replacements.get(promise, ())


def walk_findings(store, snapshot, through=None):
    """Project against the full accepted graph. A delivery can omit a promise without retiring it."""
    pending, closed = {}, {}
    spec = SpecStore(store, readonly=True)
    for walk, _, run in store.records("lead2_walk"):
        if pending and run.get("leanQA"):
            proven = {step_id(step) for check in required_checks(store, run).values()
                      for step in check["scenarios"].values() if step["status"] == "proven"}
            if proven:
                graph = spec.snapshot(run["revision"]).graph
                for key, row in list(pending.items()):
                    steps = {(story, target, scenario, phase)
                             for story, promise, scenario, phase in row["steps"]
                             for target in successors(graph, promise)}
                    if steps and steps <= proven:
                        closed[row["ref"]] = "verified"
                        del pending[key]
        if uses_current_qa(run):
            for ref in run["notes"]:
                row = observation(store, ref)
                if row.get("wrong_or_lost_result") and not row.get("deviation"):
                    opened = pending.get(row["id"], {}).get("opened", walk)
                    pending[row["id"]] = dict(row, walk=walk, opened=opened)
        if walk == through:
            break
    decisions = {key: int(ref[1:]) for ref, _, decision in store.records("lead2_repair_disposition")
                 for key in decision["findings"]}
    for key, row in list(pending.items()):
        current = sorted({p for old in row["promises"] for p in successors(snapshot.graph, old)})
        row["currentPromises"] = current
        if row["promises"] and not current:
            closed[row["ref"]] = "promise-retired"
            del pending[key]
        elif decisions.get(key, 0) > int(row["opened"][1:]):
            closed[row["ref"]] = "owner-deferred"
            del pending[key]
    return pending, closed
