"""C6/C10: apply planning answers and advance the accepted spec."""

from dataclasses import replace

from seldon.shared import inference
from seldon.shared.answers import Mismatch
from . import alignment
from .planner_check import validate
from seldon.lead2.common import chat
from seldon.lead2.common.field_access import merge_access
from .planning_look import _mock_options, _picked_mock, resolve_look
from .planning_review import _finish_review
from seldon.shared.states import advance
from .prices import for_plan
from seldon.lead2.common.views import changed_promises


def _add_words(spec, revision, words, reason):
    spec.apply(
        {
            "revision": revision,
            "reason": reason,
            "mode": "substantive",
            "edits": [{"op": "add", "name": None, "node": {"kind": "dream", "words": words}}],
        },
        author="owner",
    )


def _propose(store, spec, snapshot, answer_ref, answer, size, context, look, align):
    cursor = store.cursor()
    if cursor.state == "L2-STACK":
        proposal = "\n".join(f"- {row['decision']} — {row['reason']}" for row in answer["stack"])
        if changes := store.read(cursor.A).get("changes", []):
            proposal = "\n".join(
                ["Vision approved with these answers.", *(f"- {line}" for line in changes), "", proposal]
            )
        groups = [*chat.product_groups(answer["questions"]), chat.gate_group("Stack")]
        chat.request(
            store,
            "Stack",
            snapshot.revision,
            groups,
            proposal=proposal or answer["reason"],
            summary=answer["reason"],
            stack=answer_ref,
        )
        return
    reviewing = cursor.state == "L2-REVIEW" and not cursor.requestedChange

    def apply(edits, owner_answer):
        batch = {
            "revision": snapshot.revision,
            "reason": answer["reason"].strip() or "Plan the product",
            "mode": "substantive",
            "edits": edits,
        }
        result = spec.apply(batch, author="reviewer" if reviewing else "planner", owner_answer=owner_answer)
        return spec.snapshot(result.revision).graph, result.names

    references, groups, order, issues, errors = validate(answer, context, apply)
    updated = spec.snapshot()
    if cursor.state == "ALIGN":
        owner = references.get(answer.get("owner_person", "").strip().lstrip("$"))
        if updated.graph.nodes.get(owner, {}).get("kind") == "person":
            store.record("lead2_owner_person", {"person": owner, "source": answer_ref})
        inference.correct(store, answer_ref, answer, errors)
        alignment.offer(store, updated, answer_ref, answer, references, size, align)
        return
    plan_ref = cursor.leadPlan
    previous = store.read(plan_ref) if plan_ref else {}
    plan = {
        "build_order": previous.get("build_order", []),
        "access": merge_access(previous, answer.get("access", [])),
    }
    if align.get("build_work") or "build_work" in previous:
        plan["build_work"] = align.get("build_work", [])
    if order:
        plan.update(build_order=order, delivery_issues=issues)
    plan.update(for_plan(previous, answer, references, updated.graph))
    if answer.get("mockups") and len(_mock_options(answer)) != 3:
        errors.append("Use one populated mock_content block and all three looks with different IDs and CSS.")
    if look and not (
        answer.get("mockups") or look["choice"] == "choose" and _picked_mock(answer, look["mocks"])
    ):
        errors.append(
            "Redraw the looks, or give a shown choice with a screen and a reason if she asked you to pick."
        )
    inference.correct(store, answer_ref, answer, errors)
    if plan["build_order"] and any(value != previous.get(key) for key, value in plan.items()):
        plan_ref = store.record("lead2_plan", {**plan, "source": answer_ref})
    if not plan_ref and cursor.state == "L2-SPEC" and not cursor.requestedChange:
        raise Mismatch("build_order", "Give the plan a delivery and link the approved stories to it.")
    store.cursor(replace(cursor, leadPlan=plan_ref, failure=""))
    if not updated.accepted:
        pending = (
            {"review": answer_ref, "review_groups": groups} if reviewing else {"plan_answer": answer_ref}
        )
        chat.request(
            store,
            "scope",
            updated.revision,
            [chat.gate_group("scope")],
            proposal="\n".join(changed_promises(snapshot.graph, updated.graph, detailed=True)),
            summary="Changes to the agreed scope",
            **pending,
        )
    elif reviewing:
        _finish_review(store, updated.revision, answer_ref, groups)
    else:
        _finish_plan(store, updated.revision, answer_ref)


def _finish_plan(store, revision, source, answer_ref=None):
    cursor = store.cursor()
    if cursor.state == "L2-REVIEW":
        _finish_review(store, revision, cursor.review, source=source)
        return
    if cursor.requestedChange:
        advance(store, "resolved", source, requestedChange=None)
        return
    answer = store.read(answer_ref or source).get("answer", {})
    if not resolve_look(store, cursor, revision, source, answer):
        advance(store, "planned", source, review=None)
