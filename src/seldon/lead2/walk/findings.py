"""C10/C15/C23: a finished walk owns a finding until proof or an owner decision."""

from seldon.lead2.store import SpecStore
from .check_results import same_walk, uses_current_qa
from .observations import observation
from .owner_guide import owner_text


def successors(graph, promise):
    return [promise] if promise in graph.nodes else graph.replacements.get(promise, ())


def repair_rounds(store):
    """A walk card starts a new answer. Automatic rounds carry the outstanding requests forward."""
    shown = {row["subject"].get("walk") for _, _, row in store.records("decision_request")}
    orders = {}
    for _, _, row in store.records("lead2_walk_repair"):
        orders.setdefault(row["prior"], {}).update(row["observations"])
    rounds, items = {}, {}
    for target, _, row in store.records("lead2_walk_target"):
        prior = row.get("prior")
        if prior in shown:
            items = {}
        items.update(orders.get(prior, {}))
        items.update(row.get("items", {}))
        rounds[target] = items.copy()
    return rounds


def _matches(graph, old, witness):
    # The walker identifies the case. Code binds it to an affected step, including its phase.
    return any([story, target, scenario, phase] in witness["steps"]
               for story, promise, scenario, phase in old.get("steps", ())
               for target in successors(graph, promise))


def _results(store, requested, rows, closed, run):
    results = {}
    for key, ref in requested.items():
        old = store.read(ref)
        text = old.get("reproduction", {}).get("observed") or old["reason"]
        result = dict(text=owner_text(text, store.cursor().scratch), status="unverified", receipt=None)
        if rows.get(key, {}).get("outcome") == "broken":
            result.update(status="open")
        elif receipt := closed.get(ref, {}).get("verification"):
            witness = store.read(receipt)
            if same_walk(witness, run):
                result.update(status="verified", receipt=receipt)
            else:
                result.update(earlierCandidate=witness["candidate"], earlierReceipt=receipt)
        results[key] = result
    return results


def walk_findings(store, snapshot, through=None):
    """Project against the full accepted graph. A delivery can omit a promise without retiring it."""
    pending, closed, repairs = {}, {}, {}
    spec = SpecStore(store, readonly=True)
    rounds = repair_rounds(store)
    witnesses = {}
    for ref, _, row in store.records("lead2_w3_witness"):
        if row.get("rechecked") and not row["failed"]:
            witnesses.setdefault(row["target"], []).append((ref, row))
    for walk, _, run in store.records("lead2_walk"):
        rows = {}
        requested = rounds.get(run["target"], {})
        if uses_current_qa(run):
            for ref in run["notes"]:
                row = observation(store, ref)
                key = row["id"]
                rows[key] = row
                if row.get("wrong_or_lost_result") and not row.get("deviation"):
                    opened = pending.get(key, {}).get("opened", walk)
                    pending[key] = dict(row, walk=walk, opened=opened)
        if (uses_current_qa(run) and (checks := witnesses.get(run["target"]))
                and run.get("leanQA") and same_walk(store.read(run["leanQA"]), run)):
            graph = spec.snapshot(run["revision"]).graph
            for receipt, witness in checks:
                if not same_walk(witness, run):
                    continue
                for key in set(witness["rechecked"]) - rows.keys():
                    ref = requested.get(key)
                    if not ref or key in pending and pending[key]["ref"] != ref:
                        continue
                    if _matches(graph, store.read(ref), witness):
                        closed[ref] = dict(resolution="verified", verification=receipt)
                        pending.pop(key, None)
        if walk == through:
            repairs = _results(store, requested, rows, closed, run)
            break
    decisions = {key: int(ref[1:]) for ref, _, decision in store.records("lead2_repair_disposition")
                 for key in decision["findings"]}
    for key, row in list(pending.items()):
        current = sorted({p for old in row["promises"] for p in successors(snapshot.graph, old)})
        row["currentPromises"] = current
        if row["promises"] and not current:
            closed[row["ref"]] = dict(resolution="promise-retired")
            del pending[key]
        elif decisions.get(key, 0) > int(row["opened"][1:]):
            closed[row["ref"]] = dict(resolution="owner-deferred")
            del pending[key]
    return pending, closed, repairs
