"""C9/C26: read the selected required-check receipt for one walk."""

from collections import defaultdict

from .checker_execution import EXECUTION, assertion_result, output_receipt


def required_checks(store, run):
    if not run.get("leanQA"):
        return {}
    lean = store.read(run["leanQA"])
    if not same_walk(lean, run):
        return {}
    explanations = {}
    executions = [(ref, row) for ref, _, row in store.records(EXECUTION) if same_walk(row, run)]
    for _, _, turn in store.records("lead2_core_round"):
        if turn["target"] != run["target"]:
            continue
        answer = turn["answer"]
        attempt = store.read(answer)["attempt"]
        during = defaultdict(list)
        for ref, row in executions:
            if int(attempt[1:]) < int(ref[1:]) < int(answer[1:]):
                during[row["file"]].append(ref)
        # A turn can explain a direct execution or the script captured after it.
        # Multiple executions of the same file leave the narrative ambiguous.
        for name in during.keys() | turn["outputs"].keys():
            refs = during.get(name) or [turn["outputs"][name]]
            if len(refs) == 1:
                explanations[refs[0]] = (name, turn["metadata"])
    return {promise: check_result(store, run, promise, row, explanations)
            for promise, row in lean["required"].items()}


def same_walk(row, run):
    return all(row.get(key) == run[key] for key in ("target", "candidate", "revision"))


def check_result(store, run, promise, row, explanations):
    ref = row["receipt"]
    if not ref:
        return row
    execution = store.read(ref)
    if not same_walk(execution, run):
        return dict(row, receipt=None, status="unexercised", setupVerified=False, diagnostic="",
                    reason="No matching check receipt on this build.")
    output = output_receipt(store, execution)
    status = "passed" if row["status"] == "proven" else row["status"]
    assertion = assertion_result(output, "result")
    name, metadata = explanations.get(ref, (None, {}))
    summary = metadata.get(promise, {}).get("reason") if name == execution["file"] else ""
    reason = {
        "passed": summary or "The saved check verified setup and the promised result.",
        "failed": (assertion.get("diagnostic") or summary
                   or "The saved check observed a failure after verifying setup."),
        "unexercised": (assertion_result(output, "setup").get("diagnostic") or output.get("reason")
                        or "The saved check did not verify the result."),
    }[status]
    return dict(row, status=status, reason=reason, diagnostic=assertion.get("diagnostic", ""),
                file=execution["file"])
