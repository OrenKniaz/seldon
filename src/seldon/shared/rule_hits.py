"""Durable routing decisions and their read-only projections."""

from time import time

RECORD = "rule_hit"
RESOLUTION = "rule_hit_resolution"
REPLAY_SECONDS = 15 * 60


def hit(store, rule, item, count, next_action, cause, *, request=None):
    return store.record(RECORD, {"ruleId": rule, "itemId": item, "count": count, "next": next_action,
                                 "cause": cause, "request": request, "at": time()})


def resolve(store, request, receipt, dispositions):
    if any(row.get("request") == request for _, _, row in store.records(RECORD)):
        store.record(RESOLUTION, {"request": request, "receipt": receipt, "items": dispositions})


def replay_reason(output):
    if output.get("executionStarted") and not output["cleanupVerified"]:
        return "Replay cleanup could not be verified. Inspect the process receipt before resuming."
    if output.get("timedOut"):
        cause = ("the replay reached its time limit" if output["processControl"]["timeoutReason"] == "ceiling"
                 else "the command stopped writing output")
        return f"Expected the command to exit. It was stopped because {cause}. Inspect the logs and rerun the check."
    return ""


def replay_result(store, kind, row, output, item, *, setup_timed_out=False):
    with store.transaction():
        ref = store.record(kind, row)
        unsafe = row["executionStarted"] and not row["cleanupVerified"]
        if unsafe or output.get("timedOut") or setup_timed_out:
            rule = ("git-worktree-timeout" if setup_timed_out else "replay-cleanup" if unsafe
                    else "replay-" + output["processControl"]["timeoutReason"])
            hit(store, rule, item or ref, 1, "pause-for-cleanup" if unsafe else "inspect-logs-and-rerun-check", ref)
    return ref


def rows(store):
    resolved = {(row["request"], key): (value, row["receipt"])
                for _, _, row in store.records(RESOLUTION) for key, value in row["items"].items()}
    return [dict(row, id=ref, disposition=disposition, receipt=receipt)
            for ref, _, row in store.records(RECORD)
            for disposition, receipt in [resolved.get((row.get("request"), row["itemId"]),
                                                       (row["next"], row["cause"]))]]


def label(row):
    action = row["disposition"].replace("-", " ")
    return f"{row['ruleId']} · {row['itemId']} · {row['count']} · {action} ({row['receipt']})"


def section(store, heading="###"):
    return ["", f"{heading} Limits Seldon hit", "",
            *(f"- {label(row)}" for row in rows(store))]
