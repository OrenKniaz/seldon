"""C6/C10: apply planning answers and advance the accepted spec."""

from dataclasses import replace

from seldon.shared import inference
from . import alignment, required_proof, revisions
from .planner_check import validate
from seldon.lead2.common import chat
from seldon.lead2.common.field_access import access_fields, merge_access
from .planning_look import prepare_screens, resolve_look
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
        rows, choices, _ = revisions.present(answer, align, answer_ref)
        prior = revisions.previous_stack(store)
        stack_ref = prior if prior and choices else answer_ref
        stack = store.read(stack_ref)["answer"]["stack"]
        if prior and not rows:
            rows = revisions.comparison("Stack", [r["decision"] for r in store.read(prior)["answer"]["stack"]],
                                        [r["decision"] for r in stack], answer["reason"])
        proposal = "\n".join(f"- {row['decision']} — {row['reason']}" for row in stack)
        if not prior and (changes := store.read(cursor.A).get("changes", [])):
            proposal = "\n".join(
                ["Vision approved with these answers.", *(f"- {line}" for line in changes), "", proposal]
            )
        groups = [*chat.product_groups([*answer["questions"], *choices]), chat.gate_group("Stack")]
        for group in groups:
            for option in group["options"]:
                option["note"] = True
        chat.request(
            store,
            "Stack",
            snapshot.revision,
            groups,
            proposal=proposal or answer["reason"],
            summary=answer["reason"],
            details={"changes": {revisions.HEADING: rows} if rows else {}},
            stack=stack_ref,
        )
        return
    if look:
        screens = prepare_screens(store, answer_ref, answer, align, snapshot.graph, context["references"])
        resolve_look(store, cursor, snapshot.revision, answer_ref, answer, screens)
        return
    reviewing = cursor.state == "L2-REVIEW" and not cursor.requestedChange

    proposed = snapshot

    def apply(edits, owner_answer):
        nonlocal proposed
        scope_edit = "amendments" in answer and any(answer.get(k) for k in ("amendments", "assumptions", "retire"))
        batch = {
            "revision": snapshot.revision,
            "reason": answer["reason"].strip() or "Plan the product",
            "mode": "scope-proposal" if scope_edit else "substantive",
            "edits": edits,
        }
        if "amendments" in answer:
            reply = store.read(store.read(cursor.requestedChange)["userWords"])
            batch["edits"] = [*edits, dict(op="add", name=None, node=dict(kind="dream", words=reply["words"]))]
        result = spec.apply(batch, author="reviewer" if reviewing else "planner", owner_answer=owner_answer)
        proposed = spec.snapshot(result.revision)
        return proposed.graph, result.names

    if cursor.state == "ALIGN" and align.get("previous") and any(r["needs_choice"] for r in answer["revisions"]):
        return alignment.offer(store, snapshot, answer_ref, answer, context["references"], size, align)
    references, groups, order, errors = validate(answer, context, apply)
    updated = proposed
    if cursor.state == "ALIGN":
        owner = references.get(answer.get("owner_person", "").strip().lstrip("$"))
        if updated.graph.nodes.get(owner, {}).get("kind") == "person":
            store.record("lead2_owner_person", {"person": owner, "source": answer_ref})
        inference.correct(store, answer_ref, answer, errors)
        alignment.offer(store, updated, answer_ref, answer, references, size, align)
        return
    plan_ref = cursor.leadPlan
    previous = store.read(plan_ref) if plan_ref else {}
    stack_notes = [note for _, _, row in store.records("approval") for note in row.get("stack_direction", ())]
    plan = {
        "choices": [*alignment.settled(align), *stack_notes],
        **{key: align.get(key, []) for key in ("build_work", "inScope", "uses") if align.get(key) or key in previous},
        "build_order": previous.get("build_order", []),
        "unapplied": answer.get("unapplied", previous.get("unapplied", [])),
        "access": merge_access(previous, answer.get("access", [])),
    }
    if reviewing:
        plan["investigations"] = required_proof.reviewed(answer, references, updated.graph)
    elif "investigations" in previous:
        plan["investigations"] = previous["investigations"]
    if "acceptance_base" in previous:
        plan["acceptance_base"] = previous["acceptance_base"]
    compact = store.read(cursor.A)["size"] in {"micro", "small"}
    if not plan_ref and (not order or compact and len(order) > 1 and not answer.get("owner_staged")):
        stories = [ref for ref, node in updated.graph.nodes.items() if node["kind"] == "story"]
        order = [dict(outcome="Complete product", stories=stories,
                      access=list(dict.fromkeys(key for row in order for key in row["access"])),
                      recommend_demo=any(row["recommend_demo"] for row in order),
                      demo="; ".join(row["demo"] for row in order if row["demo"]))]
    if order:
        plan["build_order"] = order
    due = {label.strip().lstrip("$") for wave in plan["build_order"]
           for label in (*wave.get("access", ()), *wave.get("after", ()))}
    plan["access"] = [dict(row, deferred=False) if key in due else row
                      for key, row in access_fields(plan).items()]
    plan.update(for_plan(previous, answer, references, updated.graph))
    screens = (prepare_screens(store, answer_ref, answer, align, updated.graph, references)
               if cursor.state == "L2-SPEC" and not cursor.requestedChange else [])
    inference.correct(store, answer_ref, answer, errors)
    if plan["build_order"] and any(value != previous.get(key) for key, value in plan.items()):
        plan_ref = store.record("lead2_plan", {**plan, "source": answer_ref})
    store.cursor(replace(cursor, leadPlan=plan_ref if updated.accepted else cursor.leadPlan, failure=""))
    if not updated.accepted:
        pending = ({"review": answer_ref, "review_groups": groups} if reviewing else
                   {"plan_answer": answer_ref, "mock_screens": screens})
        chat.request(
            store,
            "scope",
            updated.revision,
            [chat.gate_group("scope")],
            proposal="\n".join(changed_promises(snapshot.graph, updated.graph, detailed=True)),
            summary="Changes to the agreed scope",
            proposed_plan=plan_ref, **pending,
        )
    elif reviewing:
        _finish_review(store, updated.revision, answer_ref, groups)
    else:
        _finish_plan(store, updated.revision, answer_ref, screens=screens)


def _finish_plan(store, revision, source, answer_ref=None, screens=()):
    cursor = store.cursor()
    if cursor.state == "L2-REVIEW":
        if answer_ref:
            # The planner proposed a change to locked scope while resolving a review reply.
            advance(store, "focus", source, requestedChange=None, review=None)
        else:
            _finish_review(store, revision, cursor.review, source=source)
        return
    if cursor.requestedChange:
        offered = store.read(cursor.requestedChange)["subject"]
        if revision == offered["lead2_revision"]:
            advance(store, "resolved", source, requestedChange=None)
        else:
            advance(store, "planned", source, requestedChange=None, review=None)
        return
    answer = store.read(answer_ref or source).get("answer", {})
    if not resolve_look(store, cursor, revision, source, answer, screens, answer_ref):
        advance(store, "planned", source, review=None)
