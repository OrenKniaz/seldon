"""Candidate-bound evidence and the required scenario projection used at C."""

from collections import defaultdict
from pathlib import Path

from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import PROOF

from .checker_execution import EXECUTION, assertion_result, output_receipt


def approved_scenarios(graph, promise):
    return {ref: row["scenario"] if row["kind"] == "walk" else row["action"]
            for ref in sorted(graph.follow(promise, PROOF))
            if (row := graph.nodes[ref])["kind"] in ("check", "walk")}


def same_walk(row, run):
    return all(row.get(key) == run[key] for key in ("target", "candidate", "revision"))


def _receipt_claims(store, executions, by_file):
    by_target = defaultdict(list)
    for ref, row in executions.items():
        if row["file"] in by_file:
            by_target[row["target"]].append((ref, row["file"]))

    claims = {}
    for _, _, turn in store.records("lead2_core_round"):
        if turn["target"] not in by_target:
            continue
        answer = turn["answer"]
        start = int(store.read(answer)["attempt"][1:])
        end = int(answer[1:])
        during = defaultdict(list)
        for ref, name in by_target[turn["target"]]:
            if start < int(ref[1:]) < end:
                during[name].append(ref)
        for name in during.keys() | turn["outputs"].keys():
            # Bind the answer to the final saved script. A held or declined check
            # can still have one unambiguous direct execution from the turn.
            ref = turn["outputs"].get(name)
            if not ref and len(during[name]) == 1:
                ref, = during[name]
            if ref in executions and (key := by_file.get(name)):
                claims[ref] = turn["metadata"].get(key, {})
    return claims


def record_results(store, stamp, required, scenarios, dispositions, by_file):
    executions = {ref: row for ref, _, row in store.records(EXECUTION)
                  if row["revision"] == stamp["revision"] and row["file"] in by_file}
    claims = _receipt_claims(store, executions, by_file)
    results = {key: dict(label=promise["result"], status="unexercised", setupVerified=False,
                         receipt=None, diagnostic="", severity=None,
                         reason=dispositions.get(key, {}).get("reason", "No independent check was available."))
               for key, promise in required.items()}
    evidence = {key: {ref: dict(label=label, status="unexercised", receipt=None)
                      for ref, label in labels.items()} for key, labels in scenarios.items()}
    rank = {"unexercised": 0, "partly evidenced": 1, "failed": 2}
    for ref, execution in executions.items():
        if not same_walk(execution, stamp):
            continue
        key = by_file[execution["file"]]
        meta = claims.get(execution.get("earlier") or ref, {})
        row = _witness(store, ref, execution, meta)
        status = row["status"]
        if status != "unexercised":
            for scenario in {value.strip() for value in meta.get("scenario_ids", ())} & evidence[key].keys():
                observed = evidence[key][scenario]
                if observed["status"] != "failing witness":
                    observed.update(status="proven" if status == "partly evidenced" else "failing witness",
                                    receipt=ref)
        if rank[status] >= rank[results[key]["status"]]:
            results[key].update(row)
    for key, row in results.items():
        row["scenarios"] = coverage = evidence[key]
        if row["status"] == "partly evidenced":
            if coverage and all(item["status"] == "proven" for item in coverage.values()):
                row["status"] = "proven"
            elif not any(item["status"] == "proven" for item in coverage.values()):
                row["reason"] = "Scoped evidence. " + row["reason"]
    return results


def _witness(store, ref, execution, meta):
    output = output_receipt(store, execution)
    setup = assertion_result(output, "setup")
    result = assertion_result(output, "result")
    ordered = output.get("assertionOrder", ())
    verified = setup.get("outcome") == "passed" and (
        "result" not in ordered or ordered.index("setup") < ordered.index("result"))
    status = "unexercised"
    if verified and output.get("outcomes", {}).get(Path(execution["file"]).name) == "passed":
        status = {"passed": "partly evidenced", "failed": "failed"}.get(result.get("outcome"), status)
    reason = meta.get("reason") or "The saved check verified setup and the observed result."
    if status == "failed":
        reason = meta.get("reason") or "The saved check observed a failure."
    if status == "unexercised":
        reason = setup.get("diagnostic") or output.get("reason") or "The saved check did not verify the result."
    return dict(status=status, setupVerified=verified, receipt=ref, reason=reason,
                severity=meta.get("severity"), diagnostic=result.get("diagnostic", ""), file=execution["file"])


def required_checks(store, run):
    if not run.get("leanQA"):
        return {}
    lean = store.read(run["leanQA"])
    if not same_walk(lean, run):
        return {}
    rows = lean["required"]
    if any("scenarios" not in row for row in rows.values()):
        graph = SpecStore(store, readonly=True).snapshot(run["revision"]).graph
        for promise, row in rows.items():
            if "scenarios" not in row:
                row["scenarios"] = {ref: dict(label=label, status="unexercised", receipt=None)
                                    for ref, label in approved_scenarios(graph, promise).items()}
    return {promise: _release_check(store, run, row) for promise, row in rows.items()}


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
