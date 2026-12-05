"""C14/C26: replay the exact saved assertion before asking for new work."""

from collections import defaultdict

from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import Delta
from . import checker_batches as batches, checker_events, checker_execution as checks, checker_expectations


def replay_saved(store, attempt, session, graph, prior, *, integrated=False):
    if not prior or not prior.get("checker2"):
        return {}
    old = SpecStore(store).snapshot(prior["revision"]).graph
    changed = Delta(old, graph).affected_stories()
    scopes = {key: value for batch, group in session["batches"].items()
              if (batch == batches.INTEGRATED) == integrated for key, value in group.items()}
    current_expectations = checker_expectations.for_target(store, session["target"])
    previous = defaultdict(list)
    for ref, row in batches.reports(store, prior["target"]):
        scope = scopes.get(row["tuple"])
        expected = row.get("expectedObservation") or {}
        current = current_expectations.get(row["tuple"], {})
        if not row.get("assertionScoped") or current.get("planner") != expected.get("planner"):
            continue
        if row["credited"] and expected and (integrated and row["tuple"] == batches.INTEGRATED
                                and prior["revision"] == session["revision"]
                                or scope and not changed.intersection(scope["stories"])):
            previous[row["outputRef"]].append((ref, row))
    diagnosis = {}
    for old_output, observations in previous.items():
        saved = store.read(old_output)
        with store.transaction():
            expectations = checker_expectations.bind(store, session["target"], {
                row["tuple"]: row["expectedObservation"]["text"] for _, row in observations
            })
        ref = next((ref for ref, _, row in store.records(checks.EXECUTION)
                    if row["target"] == session["target"] and row["earlier"] == old_output), None)
        if not ref:
            ref = checks.execute(store, attempt, session, saved["suite"], saved["candidate"],
                                 checks.filename(saved["file"]), earlier=old_output,
                                 expectations={key: value["id"] for key, value in expectations.items()})
        execution = store.read(ref)
        output = checks.output_receipt(store, execution)
        with store.transaction():
            current = {row.get("earlier") for _, row in batches.reports(store, session["target"])}
            for earlier, row in observations:
                label = row["tuple"]
                expected = expectations[label]
                pinned = execution.get("expectations", {}).get(label) == expected["id"]
                if not pinned:
                    continue
                assertion = checks.assertion_result(output, row["assertion"])
                scoped = label in assertion.get("tupleIds", ())
                outcome = assertion["outcome"] if scoped else "unavailable"
                if outcome != "passed":
                    diagnosis[earlier] = dict(tuple=label, output_ref=ref, test_file=execution["file"],
                                              assertion=row["assertion"], expected_observation=expected,
                                              outcome=outcome, prior=row["repro"])
                if earlier not in current:
                    passed = outcome == "passed"
                    witnessed = outcome in {"passed", "failed"}
                    reason = f"Saved assertion {row['assertion']} recorded {outcome} on the current candidate."
                    current_row = {**row, "target": session["target"],
                        "attempt": attempt, "revision": session["revision"], "candidate": session["candidate"],
                        "expectationRef": expected["id"], "expectedObservation": expected,
                        "earlier": earlier, "outputRef": ref, "outcome": outcome,
                        "disposition": "pass" if passed else "replay", "artifact": None,
                        "assertionScoped": scoped,
                        "credited": passed, "settled": passed, "witnessed": witnessed, "bound": True, "rejected": False,
                        "attempted": output.get("executionStarted", False),
                        "reason": "" if passed else "saved_recheck", "detail": reason,
                        "finding": row.get("finding") or (earlier if row["disposition"] == "defect" else ""),
                        "repro": {**row["repro"], "reason": reason, "observed": reason}}
                    report_ref = store.record(batches.REPORT, current_row)
                    checker_events.report(store, report_ref, current_row)
    return diagnosis
