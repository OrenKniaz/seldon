"""C15/R15: retry unfinished checker assignments by their promise IDs."""

from seldon.lead2.common import repeated_work as loop
from seldon.shared.decisions import Waiting
from seldon.shared.schema import obj
from . import checker_execution as checks, replay

TURN = "lead2_core_answer"
ROUND = "lead2_core_round"


def run(store, work, due, metadata, outputs, schema, prompt, dispatch, capture, name):
    target, scope = work["target"], work["revision"]
    turns = [row["answer"] for _, _, row in store.records(TURN) if row["target"] == target]
    completed = {row["answer"]: row for _, _, row in store.records(ROUND) if row["target"] == target}
    for row in completed.values():
        metadata.update(row["metadata"])
        outputs.update(row["outputs"])
    while True:
        limits = loop.limits(store, scope)
        pending = {key: row for key, row in due.items()
                   if replay.SUITE + name(key) not in outputs and key not in limits}
        if not pending:
            return
        waiting = loop.exhausted(store, scope, pending)
        rounds = loop.stagnant(store, scope, "core")
        if rounds:
            waiting.update(pending)
        active = {key: row for key, row in pending.items() if key not in waiting}
        if not active:
            loop.offer(store, scope, scope, {key: pending[key]["result"] for key in waiting},
                       "How should we handle these unfinished checks?", check_target=target, history_ids=rounds)
            raise Waiting()
        fact = {"Required promises": active}
        directions = [row["words"] for _, _, row in store.records("lead2_check_direction") if row["target"] == target]
        if directions:
            fact["Owner direction"] = directions[-1]
        unresolved = next((ref for ref in turns if ref not in completed), None)
        if unresolved:
            source = unresolved
            answer = store.read(source)["answer"]
        else:
            text, fact = loop.brief(store, scope, active, prompt, fact)
            source, answer = dispatch(obj(**loop.RETURN_FIELDS, **dict.fromkeys(active, schema)), text, fact,
                                      lambda ref, _: store.record(TURN, {"target": target, "answer": ref}))
        rows = {key: answer[key] for key in active}
        declined = loop.declared_limits(answer, active)
        files = capture([name(key) for key in active.keys() - declined.keys()])
        failed = {key: row["result"] for key, row in active.items() if replay.SUITE + name(key) not in files}
        verified = {key for key in active if (ref := files.get(replay.SUITE + name(key)))
                    and checks.assertion_result(checks.output_receipt(store, store.read(ref)), "result")
                    .get("outcome") == "passed"}
        attempts = (active.keys() - verified) | loop.context(store, scope, active).keys()
        with store.transaction():
            tried = {key: row["reason"] for key, row in rows.items()}
            loop.record(store, scope, source, attempts, answer, tried=tried, failed=failed)
            loop.round_result(store, scope, "core", source, active, verified)
            completed[source] = {"target": target, "answer": source, "metadata": rows, "outputs": files}
            store.record(ROUND, completed[source])
        metadata.update(rows)
        outputs.update(files)
