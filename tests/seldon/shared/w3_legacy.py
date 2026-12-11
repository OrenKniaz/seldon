"""Pre-W3 post-build record shapes for a real, built golden-journey candidate."""

from seldon.lead2.common import chat
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store import SpecStore
from seldon.lead2.walk import coverage
from seldon.lead2.walk.check_results import approved_scenarios
from seldon.shared.states import advance


def checkpoint(store, case, promise):
    cursor = store.cursor()
    target = store.records("lead2_walk_target")[-1][0]
    snapshot = SpecStore(store).snapshot()
    stamp = dict(target=target, revision=snapshot.revision, candidate=cursor.candidate, source=cursor.leadReturn)
    file = f"checks/walk/lean-core-{promise}.cjs"
    labels = approved_scenarios(snapshot.graph, promise)
    attempt = store.record("lead2_lean_attempt", dict(stamp, workspace=str(store.project), evidence=cursor.scratch))
    execution = store.record("lead2_checker_output", dict(stamp, file=file, attempt=attempt))
    answer = store.record("answer", dict(attempt=attempt, kind="LEAD2-LEAN-CHECK", unit=None, binding=None,
                                       answer={promise: dict(reason="Q passed", scenario_ids=list(labels))}))
    store.record("lead2_core_round", dict(stamp, answer=answer, outputs={file: execution},
                                        metadata={promise: dict(scenario_ids=list(labels))}))
    if case == "legacy-check":
        return loop.offer(store, snapshot.revision, snapshot.revision, {promise: "The old check is unfinished."},
                          "How should we handle these unfinished checks?", check_target=target)
    required = {promise: dict(label="Current count", status="proven", reason="Q passed",
                              receipt=execution, setupVerified=True, diagnostic="", file=file,
                              scenarios={key: dict(label=label, status="proven", receipt=execution)
                                         for key, label in labels.items()})}
    proof = store.record("lead2_lean_proof", dict(stamp, required=required,
                                               builder=dict(label="builder test", status="unexercised")))
    stories = coverage.stories(snapshot.graph)
    walk = store.record("lead2_walk", dict(stamp, final=True, stories=stories, results={}, notes=[],
                                         evidence=[], history=[], changes={}, replays=[], guide_text="", launch=None,
                                         leanQA=proof))
    finding = store.record("lead2_release_item", dict(
        stamp, kind="rough", finding="q-old-finding", stories=list(stories), promises=[promise],
        reason="Q observed a stale display.", outcome="broken", wrong_or_lost_result=(case == "legacy-repair")))
    green = store.record("lead2_release_item", dict(
        stamp, kind="rough", finding="q-old-green", story=next(iter(stories)), stories=list(stories),
        promises=[promise], reason="Q saw the count.", outcome="works"))
    store.record("lead2_hunt", dict(walk=walk, revision=snapshot.revision, notes=[finding, green], sequences={}))
    release = store.record("lead2_release_notes", dict(walk=walk, source=cursor.leadReturn))
    if case == "legacy-repair":
        options = chat.options(("fix-now", "Keep going", "Try fixing the earlier finding."))
        return chat.request(store, "Related findings", snapshot.revision,
                            [chat.group(chat.ROUND, "How should we handle this finding?", options)],
                            proposal="Q observed a stale display.", summary="Q repair",
                            walk=walk, release=release, candidate=cursor.candidate, repairIds=["q-old-finding"])
    advance(store, "proved", target)
    return None
