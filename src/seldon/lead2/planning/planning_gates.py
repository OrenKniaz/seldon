"""C6/C8: present the vision at A and the reviewed delivery plan at B."""

from dataclasses import replace

from .planner_check import delivery_plan
from seldon.lead2.common import chat
from seldon.lead2.store.contracts import PRIORITY
from seldon.lead2.common.views import b_changes, b_summary, delivery_name


def _offer_b(store, spec, cursor, provider):
    snapshot = spec.snapshot()
    plan_ref = cursor.leadPlan
    plan = store.read(plan_ref)
    active = [
        dict(row, stories=stories)
        for row in plan["build_order"]
        if (stories := [ref for ref in row["stories"] if ref in snapshot.graph.nodes])
    ]
    order, issues = delivery_plan(active, snapshot.graph, {})
    original = plan
    if issues or order != plan["build_order"]:
        plan = {**plan, "build_order": order, "delivery_issues": issues}
    from . import required_proof

    plan = required_proof.add_to_plan(store, provider, snapshot, plan)
    if plan != original:
        plan_ref = store.record("lead2_plan", plan)
        store.cursor(replace(cursor, leadPlan=plan_ref))
    skip, show = chat.options(
        ("skip", "Skip demonstration", "Keep this in the build order."),
        ("show", "Show me this working", "Demonstrate this delivery."),
    )
    groups = [
        chat.group(f"delivery-{i}", f"Demonstrate this delivery? {delivery_name(delivery)}", [skip, show])
        for i, delivery in enumerate(plan["build_order"], 1)
    ]
    for ref, node in snapshot.graph.nodes.items():
        if node["kind"] == "story":
            current = node.get("priority", "must")
            tags = [current, *(p for p in PRIORITY["enum"] if p != current)]
            groups.append(
                chat.group(
                    f"priority-{ref}",
                    node.get("title") or node["story"],
                    chat.options(*((p, p.capitalize(), "") for p in tags)),
                )
            )
    offers = reversed(store.records("decision_request"))
    prior = next((r["subject"] for _, _, r in offers if r["gate"] == "B"), None)
    changes = (
        b_changes(spec.snapshot(prior["lead2_revision"]), snapshot, store.read(prior["plan"]), plan)
        if prior
        else ""
    )
    note = next((row["reason"] for _, _, row in reversed(store.records("lead2_planning_note"))
                 if row["review"] == cursor.review), "")
    chat.request(
        store,
        "B",
        snapshot.revision,
        [*groups, chat.gate_group("B")],
        proposal=b_summary(snapshot.graph, plan, groups, {}, changes=changes),
        summary=changes or note or "Reviewed spec",
        plan=plan_ref,
        review=cursor.review,
        details={"prices": plan["prices"]} if plan.get("prices") else None,
    )
