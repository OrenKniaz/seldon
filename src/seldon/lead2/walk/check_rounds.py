"""C15/R15: retry unfinished checker assignments by their promise IDs."""

from seldon.lead2.common import repeated_work as loop
from seldon.lead2.common import work_marks
from seldon.shared import rule_hits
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
        held = work_marks.fields(store, scope)
        pending = {key: row for key, row in due.items()
                   if replay.SUITE + name(key) not in outputs and key not in limits and key not in held}
        if not pending:
            return
        waiting = loop.exhausted_counts(store, scope, pending)
        active = {key: row for key, row in pending.items() if key not in waiting}
        if not active:
            with store.transaction():
                request = loop.offer(store, scope, scope, {key: pending[key]["result"] for key in waiting},
                                     "How should we handle these unfinished checks?", check_target=target)
                if request:
                    for key, count in waiting.items():
                        rule_hits.hit(store, "core-attempts", key, count, "ask-owner", target, request=request)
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
        held = work_marks.fields(store, scope)
        # A limit stops launching checks. The execution ledger still supplies proof.
        files = capture([name(key) for key in active.keys() - declined.keys() - held.keys()])
        failed = {key: row["result"] for key, row in active.items() if replay.SUITE + name(key) not in files}
        verified = {key for key in active if (ref := files.get(replay.SUITE + name(key)))
                    and checks.assertion_result(checks.output_receipt(store, store.read(ref)), "result")
                    .get("outcome") == "passed"}
        retries = {row["id"] for row in answer.get("retry", ())} & active.keys()
        attempts = ((active.keys() - verified) | loop.context(store, scope, active).keys() | retries) - held.keys()
        with store.transaction():
            tried = {key: row["reason"] for key, row in rows.items()}
            loop.record(store, scope, source, attempts, answer, tried=tried, failed=failed, count_withheld=True)
            loop.round_result(store, scope, "core", source, active, verified)
            completed[source] = {"target": target, "answer": source, "metadata": rows, "outputs": files}
            ref = store.record(ROUND, completed[source])
            for key, count in waiting.items():
                rule_hits.hit(store, "core-attempts", key, count, "check-other-promises-first", ref)
        metadata.update(rows)
        outputs.update(files)
