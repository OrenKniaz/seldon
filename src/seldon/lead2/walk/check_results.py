"""Candidate-bound evidence and the required scenario projection used at C."""

from seldon.lead2.store.graph import PROOF


def approved_scenarios(graph, promise):
    return {ref: row["scenario"] if row["kind"] == "walk" else row["action"]
            for ref in sorted(graph.follow(promise, PROOF))
            if (row := graph.nodes[ref])["kind"] in ("check", "walk")}


def same_walk(row, run):
    return all(row.get(key) == run[key] for key in ("target", "candidate", "revision"))


def evidence_scope(graph, stories, promises, target):
    scope = {}
    for promise in sorted(promises):
        owners = [key for key, story in stories.items() if promise in story["promises"]]
        for scenario, action in approved_scenarios(graph, promise).items():
            interruption = graph.nodes[scenario].get("interruption", "").strip()
            for story in owners or [None]:
                label = f"{stories[story]['title']} · {action}" if len(owners) > 1 else action
                step = dict(story=story, promise=promise, scenario=scenario)
                ordinary = f"{target}-e{len(scope) + 1}"
                scope[ordinary] = dict(step, phase="ordinary", label=label)
                if interruption:
                    recovery = f"{target}-e{len(scope) + 1}"
                    scope[recovery] = dict(step, phase="recovery", after=ordinary,
                                           label=f"Recovery · {label} — {interruption}")
    return scope


def step_id(step):
    return step["story"], step["promise"], step["scenario"], step["phase"]


def coverage_status(steps):
    if any(step["status"] == "failing witness" for step in steps):
        return "failed"
    if not any(step["receipt"] for step in steps):
        return "unexercised"
    return "proven" if all(step["status"] == "proven" for step in steps) else "partly evidenced"


def record_results(graph, required, scope, receipts, dispositions, open_ids):
    """Keep one witness per scoped step. A failure wins even over a disputed positive."""
    # A small fault has its own replay. It neither proves nor disproves the behaviour.
    receipts = [(ref, row) for ref, row in receipts if row.get("mustFix") is not False]
    observed = {}
    ordinary = {}
    for _, row in receipts:
        for key in row["evidenceIds"]:
            if scope[key]["phase"] == "ordinary":
                ordinary.setdefault(key, set()).add(row["identity"])
    for receipt, row in receipts:
        for key in row["evidenceIds"]:
            after = scope[key].get("after")
            reused = after and (after not in ordinary or row["identity"] in ordinary[after])
            if not row["failed"] and (key in observed or reused):
                continue
            observed[key] = dict(receipt=receipt, file=row["file"], reason=row["reason"],
                                 severity=row["severity"], modules=row["modules"], tests=row["tests"],
                                 status="failing witness" if row["failed"] else
                                 "open" if key in open_ids else "proven")
    by_promise = {promise: {} for promise in required}
    for key, step in scope.items():
        promise = step["promise"]
        if promise in by_promise:
            item = dict(step, status="unexercised", receipt=None)
            if promise not in dispositions and step["scenario"] not in dispositions:
                item.update(observed.get(key, {}))
            by_promise[promise][key] = item
    results = {}
    for promise, coverage in by_promise.items():
        seen = [item for item in coverage.values() if item["receipt"]]
        failure = next((item for item in seen if item["status"] == "failing witness"), None)
        best = failure or (seen[0] if seen else {})
        status = coverage_status(coverage.values())
        results[promise] = dict(label=graph.nodes[promise]["result"], status=status, scenarios=coverage,
                                receipt=best.get("receipt"), severity=best.get("severity"), diagnostic="",
                                reason=best.get("reason") or dispositions.get(promise)
                                or "No independent witness was available.")
    return results


def uses_current_qa(walk):
    return walk.get("tier") in {"w3", "unchecked"}


def required_checks(store, run):
    if not uses_current_qa(run) or not run.get("leanQA"):
        return {}
    lean = store.read(run["leanQA"])
    if not same_walk(lean, run):
        return {}
    return {promise: _release_check(store, run, row) for promise, row in lean["required"].items()}


def _release_check(store, run, row):
    coverage = row["scenarios"]
    if not row["receipt"]:
        return row
    if any("phase" not in item or item["receipt"] and not same_walk(store.read(item["receipt"]), run)
           for item in coverage.values()):
        return dict(row, receipt=None, status="unexercised",
                    scenarios={key: dict(label=item["label"], status="unexercised", receipt=None)
                               for key, item in coverage.items()},
                    reason="No matching phase evidence on this build.")
    status = "passed" if row["status"] == "proven" and coverage else row["status"]
    return dict(row, status=status, file=store.read(row["receipt"])["file"])
