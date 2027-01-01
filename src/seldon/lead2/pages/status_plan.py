"""C9/C20: read the Plan timeline and promise trace from saved revisions."""

from collections import deque
from datetime import datetime

from seldon.shared import owner_cards, rule_hits
from seldon.lead2.common.chat import manually_paused
from seldon.shared.states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK
from seldon.lead2.common.delivery_plan import _deliveries, delivery_progress, demonstrations, wave_number
from seldon.lead2.store.evidence import promise_status
from .status_common import BUILD_STATES, HOME_STAGES, STAGE, _cell, _chunk, record_number
from .status_walk import walk_frame, walk_rows

ACTIVITY = [
    "Your idea",
    "Planning round {round}",
    "Agreeing the stack",
    "Writing the plan",
    "Review round {review}",
    "Preparing your approval",
]


EVENTS = (
    "transition",
    "attempt",
    "answer",
    "attempt_end",
    "decision_request",
    "user_words",
    "lead2_demo_point",
    "lead2_delivery_handoff",
    "lead2_return",
    "lead2_walk",
    "lead2_walk_repair",
    "lead2_alignment",
    "lead2_plan",
    "lead2_directed_scope",
    "approval",
    rule_hits.RECORD,
)


def interruption(store, cursor):
    if cursor.state == "STOPPED":
        return "Stopped"
    if manually_paused(store) or cursor.failure:
        return "Paused"
    if cursor.decision and owner_cards.pending(store, cursor.decision):
        return "Recording reply"
    return ""


def _frame(state, revision, rounds, reviews, gate="", detail=""):
    stage = 2 if gate.casefold() == "stack" else STAGE.get(state, 0)
    if state not in STAGE:
        activity = state
    elif stage < len(ACTIVITY):
        activity = ACTIVITY[stage].format(round=rounds, review=max(1, reviews))
    else:
        activity = ""
    if gate:
        detail = {
            "A": detail or f"Align · round {rounds}",
            "B": "Approve the plan at B",
            "C": "Try this build",
        }.get(gate, gate)
    return dict(
        stage=stage,
        revision=revision,
        rounds=rounds,
        reviews=reviews,
        activity="Waiting on you" if gate else detail or activity,
        detail=detail if gate else "",
        approved=False,
    )


def _build_activity(state, detail, repair, started, last):
    if state not in (LEAD2_READY, LEAD2_BUILT):
        return detail or HOME_STAGES[STAGE[state]]
    if repair:
        return "Fixing walk findings"
    if state == LEAD2_BUILT:
        return "Build complete"
    if not started:
        return "Ready to build"
    return "Checking deliveries" if last.get("outcome") == "done" else "Building"


def _delivery_stems(order, plan, graph):
    stems = {}
    for ref, row in zip(order, plan["build_order"], strict=False):
        stems[ref] = {
            descendant
            for story in row.get("stories", ())
            for descendant in graph.follow(story)
            if graph.nodes.get(descendant, {}).get("kind") == "promise"
        }
    return stems


def _timeline(store, spec, revisions):
    state, gate, revision, rounds, reviews = "NEW", "", 0, 1, 0
    request = alignment = plan_ref = approval = None
    demos = []
    align_phase, align_offer = "understand", None
    history = deque((ref, datetime.fromisoformat(when).timestamp()) for ref, when in revisions)
    records = sorted(
        (record_number(ref), kind, body) for kind in EVENTS for ref, _, body in store.records(kind)
    )
    finished = {
        body["result"]: body["finishedAt"]
        for _, kind, body in records
        if kind == "attempt_end" and "finishedAt" in body
    }
    order, last, stems, shown = {}, {}, {}, set()
    handoff = {}
    started, walking, repair = False, None, False

    def frame(detail=""):
        projected = _frame(state, revision, rounds, reviews, gate, detail)
        if alignment:
            projected.update(request=request, alignment=alignment)
        if projected["stage"] <= 1:
            projected["alignStep"] = align_offer or align_phase
        if plan_ref:
            projected.update(plan=plan_ref, demos=demos)
        if state in BUILD_STATES:
            progress = delivery_progress(order, last, shown, state, started, handoff)
            complete = state == LEAD2_BUILT
            projected.update(
                chunk=_chunk(order, progress),
                built=complete,
                features=[(order[ref], value) for ref, value in progress.items()],
                deliveryStates=progress,
                deliveryTrace={
                    ref: value for delivery, value in progress.items() for ref in stems.get(delivery, ())
                },
            )
            if not gate:
                projected["activity"] = _build_activity(state, detail, repair, started, last)
        if walking or state == LEAD2_WALK:
            projected.update(walk_frame(walking, state, repair, last.get("candidate"), revision))
        return projected

    hits = {row["id"]: row for row in rule_hits.rows(store)}
    frames = [frame()]
    for number, kind, event in records:
        detail = ""
        # A revision written by the answer belongs before the transition it caused.
        cause = event.get("source") if kind == "lead2_plan" else event.get("cause")
        before = finished.get(cause, event.get("startedAt", event.get("finishedAt", 0)))
        subject = event.get("subject", {}).get("lead2_revision", 0) or 0
        while history and (history[0][1] <= before or history[0][0] <= subject):
            revision, _ = history.popleft()
            frames.append(frame())

        if kind == "transition" and event["unit"] is None:
            if state == "A" and event["next"] == "ALIGN":
                rounds += 1
            if state == "B" and event["next"] == "L2-SPEC":
                reviews = 0
            gate = ""
            if event["next"] not in (state, "STOPPED"):
                align_offer = None
            state = state if event["next"] == "STOPPED" else event["next"]
            if state == "ALIGN":
                plan_ref = None
            if state == LEAD2_WALK and event["input"] == LEAD2_READY:
                repair = False
            if state == LEAD2_READY and event["input"] == "B":
                revision = spec.pins()["B"]
                while history and history[0][0] <= revision:
                    history.popleft()
                approval = store.read(event["cause"])
                plan, order, demos = _deliveries(store, approval)
                graph = spec.snapshot(revision).graph
                stems = _delivery_stems(order, plan, graph)
                frames.append({**_frame("B", revision, rounds, reviews), "activity": "Plan approved at B",
                               "approved": True, "plan": plan_ref, "demos": demos,
                               "request": request, "alignment": alignment})
        elif kind == "decision_request":
            gate = event["gate"]
            if gate == "A":
                align_offer = event["subject"].get("alignStage")
                if alignment := event["subject"].get("alignment"):
                    request = f"r{number}"
                    revision = subject
            elif gate == "B":
                plan_ref = event["subject"]["plan"]
                ask = event["ask"]
                demos = demonstrations(store.read(plan_ref), ask["groups"],
                                       {row["group"]: row for row in ask["retained"]})
        elif kind == "lead2_alignment":
            align_phase = event.get("phase", align_phase)
        elif kind == "lead2_plan" and not approval:
            plan_ref, demos = f"r{number}", []
        elif approval and (kind == "lead2_directed_scope" or
                           kind == "approval" and event.get("effect") == "approve"):
            subject = event.get("subject", {})
            if proposed := subject.get("proposed_plan"):
                pin = subject["lead2_revision"]
                if spec.decision("scope", pin) == f"r{number}":
                    old_waves = plan["build_order"]
                    completed = {wave_number(i, row) for i, row in enumerate(old_waves, 1)
                                 if f"delivery-{i}" in shown}
                    plan_ref = proposed
                    plan, order, demos = _deliveries(store, approval, plan_ref)
                    shown = {f"delivery-{i}" for i, row in enumerate(plan["build_order"], 1)
                             if wave_number(i, row) in completed}
                    stems = _delivery_stems(order, plan, spec.snapshot(pin).graph)
        elif kind == "user_words" and not event.get("rejected"):
            gate = ""
        elif kind == "attempt" and event["operation"] == "REVIEW" and not event.get("retryOf"):
            reviews += 1
        elif kind == "attempt" and state == "L2-REVIEW" and event["operation"] == "LEAD2-SPEC":
            detail = f"Review round {reviews} · applying your choice"
        elif kind == "attempt" and state == LEAD2_READY and event["operation"] == "WORK":
            started = True
        elif kind == "lead2_demo_point":
            shown.add(event.get("delivery"))
        elif kind == "lead2_delivery_handoff":
            handoff = event
        elif kind == "lead2_return":
            last = event
        elif kind == "lead2_walk" and "results" in event:
            walking = walk_rows(store, event)
        elif kind == "lead2_walk_repair":
            repair = True
        projected = frame(detail)
        if kind == rule_hits.RECORD:
            hit = hits[f"r{number}"]
            frames.append({**projected, "activity": "Limits Seldon hit",
                           "detail": rule_hits.label(hit), "ruleHit": hit})
        if projected != frames[-1]:
            frames.append(projected)
        if kind == "answer" and state == "L2-STACK" and (choices := event["answer"].get("stack")):
            frames.append(
                {
                    **projected,
                    "activity": "Stack recommendations recorded",
                    "detail": " · ".join(choice["decision"] for choice in choices),
                }
            )
    for pending in history:
        revision, _ = pending
        frames.append(frame())
    return state, frames


def _rows(spec, revision, commit, checker_states=None):
    if not revision:
        return []
    graph = spec.snapshot(revision).graph
    nodes, rows = graph.nodes, []
    for ref, status in promise_status(spec, revision, commit).items():
        ancestors, descendants = graph.follow(ref, upstream=True), graph.follow(ref)
        stories = {key: node for key, node in nodes.items() if key in ancestors and node["kind"] == "story"}
        children = {key: node for key, node in nodes.items() if key in descendants}
        rows.append(
            dict(
                promise=ref,
                status=(checker_states or {}).get(ref, status),
                group=next(iter(stories), ""),
                feature=_cell(nodes[ref], "result", "action", "not_met_if"),
                stories=[
                    {"id": key, **_cell(node, "story"), "priority": node.get("priority", "must")}
                    for key, node in stories.items()
                ],
                checks=[
                    _cell(node, "action", "expected") for node in children.values() if node["kind"] == "check"
                ],
                walks=[
                    _cell(node, "scenario", "interruption")
                    for node in children.values()
                    if node["kind"] == "walk"
                ],
                modules=[
                    {"id": key, **_cell(node, "decision", "reason", "words")}
                    for key, node in children.items()
                    if node["kind"] == "design"
                ],
            )
        )
    return rows


def story_cards(graph):
    return [{"id": ref, **_cell(node, "story"), "priority": node.get("priority", "must"),
             "plannerPriority": node.get("planner_priority"), "priorityReason": node.get("priority_reason", ""),
             **({"surface": node["surface"]} if "surface" in node else {}),
             "people": [source for source, target in graph.links
                        if target == ref and graph.nodes[source]["kind"] == "person"]}
            for ref, node in graph.nodes.items() if node["kind"] == "story"]
