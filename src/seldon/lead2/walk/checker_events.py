"""Append-only operational trace. Checker receipts remain the evidence authority."""

from time import time

from seldon.shared.store import encode

EVENTS = "tuple-events.jsonl"


def emit(store, target, attempt, kind, tuples, *, at=None, **details):
    when = time() if at is None else at
    lines = "".join(encode(dict(tuple=key, time=when, kind=kind, target=target,
                                attempt=attempt, **details)) + "\n" for key in sorted(set(tuples)))
    if not lines:
        return
    # The run's write transaction serializes MCP processes as well as driver threads.
    with store.transaction():
        try:
            with (store.root / EVENTS).open("ab") as stream:
                stream.write(lines.encode("utf-8"))
        except OSError as error:
            store.record("lead2_diagnostic_failure", dict(target=target, artifact=EVENTS, reason=str(error)))


def report(store, ref, row):
    key = row["tuple"]
    kind = ("credited" if row["credited"] else "refused" if row["rejected"] else
            row["disposition"] if row["disposition"] in {"partial", "blocked", "not_applicable"} else "observed")
    emit(store, row["target"], row["attempt"], kind, (key,), report=ref, reason=row["detail"],
         reason_code=row["reason"], gap=row.get("gap", ""), output_ref=row["outputRef"])
