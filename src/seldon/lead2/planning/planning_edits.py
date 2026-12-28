"""C6/C10: apply planning answers and advance the accepted spec."""

from dataclasses import replace

from seldon.shared import inference
from . import alignment, required_proof, revisions
from .planner_check import plan_access, validate
from seldon.lead2.common import beads, chat, crossings, inbox
from seldon.lead2.common.delivery_plan import place
from .align_questions import decisions, display
from seldon.lead2.common.field_access import access_fields
from .planning_look import prepare_screens, resolve_look
from .planning_review import _finish_review
from seldon.shared.states import advance
from .prices import for_plan
from seldon.lead2.common.views import scope_review


def _add_words(spec, revision, words, reason):
    spec.apply(dict(revision=revision, reason=reason, mode="substantive",
                    edits=[dict(op="add", name=None, node=dict(kind="dream", words=words))]), author="owner")


def _propose(store, spec, snapshot, answer_ref, answer, size, context, look, align):
    cursor = store.cursor()
    if cursor.state == "L2-STACK":
        rows, choices, _ = revisions.present(answer, align, answer_ref)
        prior = revisions.previous_stack(store)
        stack_ref = prior if prior and choices else answer_ref
        stack = store.read(stack_ref)["answer"]["stack"]
        if prior:
            rows += revisions.comparison("Stack", [r["decision"] for r in store.read(prior)["answer"]["stack"]],
                                        [r["decision"] for r in stack])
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

    updated = snapshot

    def apply(edits, owner_answer):
        nonlocal updated
        qualification = cursor.state == "L2-SPEC" and cursor.requestedChange
        scope_edit = qualification and any(e["op"] == "retire" or e.get("node", {}).get("kind")
                                           in {"promise", "design"} for e in edits)
        words = context["requests"][cursor.requestedChange] if qualification else None
        if not words:
            source = align.get("replySource") if cursor.state == "ALIGN" else None
            targets = [e.get("name") or e.get("id") for e in edits
                       if e.get("node", {}).get("kind") == "story" and (source or e["op"] == "add")]
            edits = [*edits, *(dict(op="link", source=source or context["references"]["brief"], target=ref)
                               for ref in targets)]
        batch = dict(revision=snapshot.revision, reason=answer["reason"].strip() or "Plan the product",
                     mode="scope-proposal" if scope_edit else "substantive", edits=edits)
        review_changes = None
        if reviewing:
            refs = context["references"]
            review_changes = [frozenset(refs.get(label.strip().lstrip("$")) for label in row["refs"])
                              for row in answer["scope_changes"]]
        result = spec.apply(batch, author="reviewer" if reviewing else "planner",
                            owner_answer=owner_answer, reply=words, review_changes=review_changes)
        updated = spec.snapshot(result.revision)
        return updated.graph, result.names

    if cursor.state == "ALIGN" and align.get("previous") and any(r["needs_choice"] for r in answer["revisions"]):
        inbox.record(store, answer_ref, context, {}, {}, snapshot.revision)
        return alignment.offer(store, snapshot, answer_ref, answer, context["references"], size, align)
    references, groups, order, errors = validate(answer, context, apply)
    inbox.record(store, answer_ref, context, answer, references, updated.revision)
    if cursor.state == "ALIGN":
        owner = references.get(answer.get("owner_person", "").strip().lstrip("$"))
        if updated.graph.nodes.get(owner, {}).get("kind") == "person":
            store.record("lead2_owner_person", {"person": owner, "source": answer_ref})
        inference.correct(store, answer_ref, answer, errors)
        alignment.offer(store, updated, answer_ref, answer, references, size, align)
        return
    plan_ref = cursor.leadPlan
    previous = store.read(plan_ref) if plan_ref else {}
    stack = next((r for _, _, r in reversed(store.records("approval")) if r.get("stack_direction")), {})
    vision = store.read(cursor.A)
    plan = {
        "choices": [*(display(row) for _, row in decisions(align).values()),
                    *vision.get("visionNote", []), *stack.get("stack_direction", [])],
        **{key: align[key] for key in ("build_work", "inScope", "uses") if align.get(key)},
        "build_order": previous.get("build_order", []),
        "access": plan_access(previous, answer, references, errors),
    }
    if answer.get("beads"):
        plan["beads"] = beads.resolve(answer["beads"], references)
    elif "beads" in previous and "beads" not in answer:
        plan["beads"] = previous["beads"]
    if reviewing:
        if answer.get("crossings"):
            crossings.save(store, updated.revision, crossings.edges(plan["beads"]), answer_ref, answer)
        plan["investigations"] = required_proof.reviewed(answer, references, updated.graph)
    elif "investigations" in previous:
        plan["investigations"] = previous["investigations"]
    if "acceptance_base" in previous:
        plan["acceptance_base"] = previous["acceptance_base"]
    compact = vision["size"] in {"micro", "small"}
    if not plan_ref and (not order or compact and len(order) > 1 and not answer.get("owner_staged")):
        stories = [ref for ref, node in updated.graph.nodes.items() if node["kind"] == "story"]
        order = [dict(outcome="Complete product", stories=stories,
                      access=list(dict.fromkeys(key for row in order for key in row["access"])),
                      recommend_demo=any(row["recommend_demo"] for row in order),
                      demo="; ".join(row["demo"] for row in order if row["demo"]))]
    plan["build_order"] = place(updated.graph, order or plan["build_order"], previous=snapshot.graph if plan_ref else None)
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
            **scope_review(snapshot.graph, updated.graph, answer["scope_changes"], references),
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
