"""C6/C8: present the vision at A and the reviewed delivery plan at B."""

from dataclasses import replace

from .prices import overview
from .waves import delivery_plan
from seldon.lead2.common import chat
from seldon.lead2.common.priorities import priority_rows
from seldon.lead2.common.views import b_changes, b_summary, changed_promises


def _recover(store, spec, cursor, plan):
    """Follow the last reviewed B lineage back through a legacy collapse."""
    history = [row for ref, _, row in store.records("lead2_plan") if int(ref[1:]) > int(cursor.A[1:])]
    for i in range(len(history) - 1, 0, -1):
        current, previous = history[i], history[i - 1]
        if current["build_order"] != plan["build_order"]:
            break
        if current.get("delivery_issues") and len(previous["build_order"]) > 1:
            plan = {**plan, "build_order": previous["build_order"], "delivery_issues": []}
            break
    first = next((item["subject"] for _, _, item in store.records("decision_request")
                  if item["gate"] == "B" and item["subject"].get("review") == cursor.review), None)
    if first:
        before = spec.snapshot(first["lead2_revision"])
        if list(changed_promises(before.graph, spec.snapshot().graph)):
            plan = {**plan, "acceptance_base": before.revision}
    return plan


def _offer_b(store, spec, cursor, provider, *, refresh=False):
    snapshot = spec.snapshot()
    plan_ref = cursor.leadPlan
    original = store.read(plan_ref)
    compact = store.read(cursor.A)["size"] in {"micro", "small"}
    plan = _recover(store, spec, cursor, original) if refresh else original
    plan = delivery_plan(store, provider, plan, snapshot.graph)
    plan["required_proof"] = [ref for ref, node in snapshot.graph.nodes.items() if node["kind"] == "promise"]
    plan["required_proof_revision"] = snapshot.revision
    order = plan["build_order"]
    priorities = priority_rows(snapshot.graph)
    groups = []
    if base := plan.get("acceptance_base"):
        keep, revise = chat.options(
            ("keep", "Keep the displayed changes", "Confirm the earlier acceptance edits separately."),
            ("revise", "Change acceptance", "Describe what should count as working."),
        )
        groups.append(chat.group("acceptance", "Earlier acceptance changes need your decision",
                                 [keep, {**revise, "note": True}]))
    split, single = chat.options(
        ("split", "Split into waves", "Ask the planner for working stages and their demos."),
        ("single", "Keep a single wave", "Approve the build order shown."))
    for i, wave in enumerate(order, 1):
        demos = chat.options(("skip", "Skip demonstration", "Keep this in the build order."),
                             ("show", "Show me this working", wave.get("demo") or wave["outcome"]))
        if compact and len(order) == 1:
            demos.append(split)
        groups.append(chat.group(f"delivery-{i}", f"Demonstrate wave {i}?", demos))
    if len(order) == 1 and not compact:
        groups.append(chat.group("waves", "How should we stage the work?", [split, single]))
    if priorities:
        accept, change = chat.options(
            ("accept", "Accept priorities as shown", "Use the planner's picks."),
            ("change", "Change some", "Choose a priority beside each story you want to change."),
        )
        groups.append(chat.group("priorities", "Story priorities", [accept, {**change, "note": True}]))
    offers = reversed(store.records("decision_request"))
    prior = next((r["subject"] for _, _, r in offers if r["gate"] == "B"), None)
    changes = ""
    if prior:
        delta = b_changes(spec.snapshot(prior["lead2_revision"]), snapshot, store.read(prior["plan"]), plan)
        changes = "### Changes since the last offer\n" + delta
    elif consent := spec.scope_revision(before_review=True):
        delta = list(changed_promises(spec.snapshot(consent).graph, snapshot.graph, detailed=True))
        if delta:
            changes = "\n".join(["### Changes since scope consent", *delta])
    if base:
        changes = "\n".join([changes, "### Earlier acceptance changes — decide separately",
                             *changed_promises(spec.snapshot(base).graph, snapshot.graph, detailed=True)])
    note = next((row["reason"] for _, _, row in reversed(store.records("lead2_planning_note"))
                 if row["review"] == cursor.review), "")
    changes = "\n".join(filter(None, (changes, note)))
    retained = []
    if refresh:
        old = store.read(cursor.decision)["ask"]
        retained = [row for row in old["retained"] if row["group"].startswith("priority-")]
    with store.transaction():
        if store.cursor() != cursor or spec.snapshot().revision != snapshot.revision:
            return
        if plan != original:
            plan_ref = store.record("lead2_plan", plan)
        store.cursor(replace(cursor, leadPlan=plan_ref, decision=None, failure=""))
        chat.request(
            store, "B", snapshot.revision, [*groups, chat.gate_group("B")],
            proposal=b_summary(snapshot.graph, plan, groups, {}, changes=changes),
            summary=changes or "Reviewed spec", plan=plan_ref, review=cursor.review,
            details={"overview": overview(snapshot.graph, plan), "priorities": priorities, "retained": retained,
                     **({"prices": plan["prices"]} if plan.get("prices") else {})},
        )
