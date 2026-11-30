"""C1/C23: route the fresh Lead planning step and ask the next planning question."""

from seldon.shared import inference
from seldon.shared.answers import ConsumptionFailure
from .planner_check import check_context
from seldon.shared.processes import reconcile_call
from seldon.shared.questions import AnswerRejected
from seldon.shared.states import TERMINAL
from seldon.lead2.common import chat
from . import correction, prompts
from seldon.lead2.store.contracts import typed_reply
from seldon.lead2.store.graph import review_issues
from .planning_answers import _answer
from .planning_edits import _add_words, _propose
from .planning_gates import _offer_b
from .planning_look import _look_reply
from .planning_review import focused_findings
from seldon.lead2.store import SpecStore
from seldon.lead2.common.views import planning_facts


class UnusableAnswer(ValueError):
    pass


def step(store, provider, user):
    cursor = store.cursor()
    if cursor.state in TERMINAL:
        return cursor.state
    spec = SpecStore(store)
    if cursor.decision:
        _answer(store, spec, user, cursor)
    elif cursor.state == "B":
        _offer_b(store, spec, cursor)
    else:
        _plan(store, spec, provider, cursor)
    return store.cursor().state


def _plan(store, spec, provider, cursor):
    reconcile_call(store)
    snapshot = spec.snapshot()
    kickoff = store.read(cursor.kickoff)["words"]
    if not snapshot.revision:
        _add_words(spec, snapshot.revision, kickoff, "Record the initial brief")
        snapshot = spec.snapshot()
    kind = {
        "ALIGN": "LEAD2-ALIGN",
        "L2-STACK": "LEAD2-STACK",
        "L2-SPEC": "LEAD2-SPEC",
        "L2-REVIEW": "REVIEW",
    }[cursor.state]
    requested = cursor.requestedChange
    if requested:
        kind = "LEAD2-SPEC"
    proposal, quoted_replies, refs = planning_facts(snapshot.graph, kickoff)
    size = next((item["size"] for _, _, item in reversed(store.records("approval")) if "size" in item), None)
    facts = {"Earlier replies": quoted_replies, "Owner's chosen size": size}
    if kind == "LEAD2-ALIGN" and cursor.vision:
        facts["Previous questions and options"] = store.read(cursor.vision)["answer"]["questions"]
    elif cursor.leadPlan and kind != "LEAD2-ALIGN":
        plan = store.read(cursor.leadPlan)
        handles = {ref: label for label, ref in refs.items()}
        facts["Proposed build order"] = [
            {
                "outcome": row["outcome"],
                "stories": [handles[ref] for ref in row.get("stories", ()) if ref in handles],
            }
            for row in plan["build_order"]
        ]
        facts["Proposed access needs"] = plan.get("access")
    if kind == "REVIEW":
        facts["Missing proof links"] = review_issues(snapshot.graph)
        if cursor.review:
            last_review = store.read(cursor.review)["answer"]
            facts["Focus on this unresolved issue"] = last_review.get("unresolved_issue")
            previous = focused_findings(store)
            facts["Previous finding ID"] = next(iter(previous), None)
            facts["Previously focused findings by ID"] = previous
    if requested:
        reply = store.read(store.read(requested)["userWords"])
        facts["Owner answer ID"] = requested
        if cursor.state == "L2-SPEC":
            facts["qualification"] = reply["words"]
        else:
            facts["Resolve only this review reply"] = reply["words"]
            offered = store.read(reply["request"])["ask"]["groups"]
            facts["Review choices offered"] = chat.visible_groups(offered)
    look = _look_reply(store) if kind == "LEAD2-SPEC" else None
    if look:
        facts["Mockups shown, to redraw with the owner's reply"] = [
            {key: row[key] for key in ("id", "label", "screen_missing")} for row in look["mocks"]
        ]
        if look.get("design"):
            facts["Previous mock design"] = look["design"]
        facts["Owner's look reply"] = look["words"]
        facts["She asked you to choose the look"] = look["choice"] == "choose"
    question = prompts.question(kind, kickoff, proposal, **{k: v for k, v in facts.items() if v})
    context = question["renderContext"]["answerCheck"] = check_context(spec, snapshot, refs, requested)
    try:
        inference.call(
            store,
            provider,
            question,
            normalise=typed_reply,
            repair=correction.question,
            consume=lambda ref, answer: _propose(store, spec, snapshot, ref, answer, size, context, look),
        )
    except (AnswerRejected, ConsumptionFailure) as error:
        reason = (
            str(error).partition("; ")[2]
            if isinstance(error, AnswerRejected)
            else str(error.__cause__ or error)
        )
        store.record("lead2_unusable_answer", {"reason": reason})
        raise UnusableAnswer(f"Planning paused. {reason}") from error
