"""Read historical candidate-bound Q receipts."""

EXECUTION = "lead2_checker_output"


def output_receipt(store, execution):
    return store.read(execution["output"]) if execution.get("output") else execution


def assertion_result(output, assertion):
    return output.get("assertions", {}).get(assertion, {}) if output.get("cleanupVerified") else {}
