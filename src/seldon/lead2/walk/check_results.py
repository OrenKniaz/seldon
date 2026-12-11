"""Candidate-bound evidence and the required scenario projection used at C."""

from seldon.lead2.store.graph import PROOF


def approved_scenarios(graph, promise):
    return {ref: row["scenario"] if row["kind"] == "walk" else row["action"]
            for ref in sorted(graph.follow(promise, PROOF))
            if (row := graph.nodes[ref])["kind"] in ("check", "walk")}


def same_walk(row, run):
    return all(row.get(key) == run[key] for key in ("target", "candidate", "revision"))


def record_results(graph, scenarios, receipts, dispositions):
    """Join candidate witnesses to approved scenario IDs. A failing witness takes precedence."""
    observed = {}
    for receipt, row in receipts:
        for scenario in row["scenarioIds"]:
            if scenario not in observed or row["failed"]:
                observed[scenario] = receipt, row
    results = {}
    for promise, labels in scenarios.items():
        coverage = {ref: dict(label=label, status="unexercised", receipt=None) for ref, label in labels.items()}
        result = dict(label=graph.nodes[promise]["result"], status="unexercised", receipt=None, setupVerified=False,
                      diagnostic="", severity=None, scenarios=coverage, reason=dispositions.get(promise, "No independent witness was available."))
        if promise not in dispositions:
            for ref in labels.keys() & observed.keys():
                receipt, row = observed[ref]
                coverage[ref].update(status="failing witness" if row["failed"] else "proven", receipt=receipt)
            seen = [observed[ref] for ref in labels if coverage[ref]["receipt"]]
            if seen:
                receipt, row = next((item for item in seen if item[1]["failed"]), seen[0])
                status = "failed" if row["failed"] else "proven" if len(seen) == len(labels) else "partly evidenced"
                result.update(status=status, receipt=receipt, reason=row["reason"],
                              file=row["file"], severity=row["severity"])
        results[promise] = result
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
    row = dict(row)
    if not (ref := row["receipt"]):
        return row
    execution = store.read(ref)
    if not same_walk(execution, run):
        return dict(row, receipt=None, status="unexercised", setupVerified=False, diagnostic="",
                    scenarios={ref: dict(item, status="unexercised", receipt=None) for ref, item in coverage.items()},
                    reason="No matching check receipt on this build.")
    row["file"] = execution["file"]
    if row["status"] == "failed":
        row["reason"] = row["diagnostic"] or row["reason"]
    if row["status"] == "proven":
        if coverage and all(item["status"] == "proven" for item in coverage.values()):
            row["status"] = "passed"
        else:
            row.update(status="partly evidenced", reason="Scoped evidence. " + row["reason"])
    return row
