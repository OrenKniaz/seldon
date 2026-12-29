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


def rechecks(orders, pending):
    """A repair order assigns work. Every open serious finding needs another look."""
    return orders | {key: row["ref"] for key, row in pending.items()}


def _matches(graph, old, witness):
    # The walker identifies the case. Code binds it to an affected step, including its phase.
    return any([story, target, scenario, phase] in witness["steps"]
               for story, promise, scenario, phase in old.get("steps", ())
               for target in successors(graph, promise))


def _results(store, requested, orders, rows, closed, run):
    results = {}
    for key, ref in requested.items():
        if ref in closed and (key not in orders or "verification" not in closed[ref]):
            continue
        old = store.read(ref)
        text = old.get("reproduction", {}).get("observed") or old["reason"]
        result = dict(text=owner_text(text, store.cursor().scratch), status="unverified", receipt=None,
                      ordered=key in orders)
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
        if not row["failed"]:
            witnesses.setdefault(row["target"], []).append((ref, row))
    for walk, _, run in store.records("lead2_walk"):
        rows = {}
        orders = rounds.get(run["target"], {})
        requested = rechecks(orders, pending)
        if uses_current_qa(run):
            for ref in run["notes"]:
                row = observation(store, ref)
                key = row["id"]
                rows[key] = row
                if row.get("wrong_or_lost_result") and not row.get("deviation"):
                    opened = pending.get(key, {}).get("opened", walk)
                    pending[key] = dict(row, walk=walk, opened=opened)
        if (requested and uses_current_qa(run) and (checks := witnesses.get(run["target"]))
                and run.get("leanQA") and same_walk(proof := store.read(run["leanQA"]), run)):
            graph = spec.snapshot(run["revision"]).graph
            for key in requested.keys() - rows.keys():
                ref = requested[key]
                old = store.read(ref)
                # Pre-guide walks identified only the step. Preserve the group of
                # receipts without crediting any one of them as a case-specific fix.
                legacy = "tryIt" not in proof and "mustFix" not in old
                matches = [receipt for receipt, witness in checks if same_walk(witness, run)
                           and (legacy or key in witness.get("rechecked", ()))
                           and _matches(graph, old, witness)]
                if matches:
                    closed[ref] = (dict(resolution="legacy-step-evidence", receipts=matches) if legacy else
                                   dict(resolution="verified", verification=matches[0]))
                    pending.pop(key, None)
        if walk == through:
            repairs = _results(store, requested, orders, rows, closed, run)
            break
    decisions = {key: int(ref[1:]) for ref, _, decision in store.records("lead2_repair_disposition")
                 for key in decision["findings"]}
    for key, row in list(pending.items()):
        current = sorted({p for old in row["promises"] for p in successors(snapshot.graph, old)})
        row["currentPromises"] = current
        if row["promises"] and not current:
            closed[row["ref"]] = dict(resolution="promise-retired")
        elif decisions.get(key, 0) > int(row["opened"][1:]):
            closed[row["ref"]] = dict(resolution="owner-deferred")
        else:
            continue
        repairs.pop(key, None)
        del pending[key]
    return pending, closed, repairs
