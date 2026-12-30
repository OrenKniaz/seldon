"""C6/C8: present the vision at A and the reviewed delivery plan at B."""

from dataclasses import replace

from .prices import overview
from .waves import delivery_plan
from seldon.lead2.common import chat
from seldon.lead2.common.delivery_plan import wave_number
from seldon.lead2.common.priorities import priority_rows
from seldon.lead2.common.views import SPEC_COMPARISON, b_changes, b_summary, change_rows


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
        if any(change_rows(before.graph, spec.snapshot().graph)):
            plan = {**plan, "acceptance_base": before.revision}
    return plan


def _offer_b(store, spec, cursor, provider, *, refresh=False):
    snapshot = spec.snapshot()
    original = store.read(cursor.leadPlan)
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
        ("split", "Build in stages", "Ask the planner for working stages and their demos."),
        ("single", "Build it all together", "Approve the build order shown."))
    for i, wave in enumerate(order, 1):
        demos = chat.options(("skip", "Skip demonstration", "Keep this in the build order."),
                             ("show", "Show me this working", wave.get("demo") or wave["outcome"]))
        if wave.get("recommend_demo"):
            demos.reverse()
        if compact and len(order) == 1:
            demos.append(split)
        groups.append(chat.group(f"delivery-{i}", f"Show a demo of build {wave_number(i, wave)}?", demos))
    if len(order) == 1 and not compact:
        groups.append(chat.group("waves", "How should we stage the work?", [split, single]))
    if priorities:
        accept, change = chat.options(
            ("accept", "Use the planner's priorities", "Clear any priority changes you selected."),
            ("change", "Change priorities", "Pick or give story codes (M Must, S Should, N Nice)."),
        )
        groups.append(chat.group("priorities", "Story priorities", [accept, {**change, "note": True}]))
    offers = reversed(store.records("decision_request"))
    prior = next((r["subject"] for _, _, r in offers if r["gate"] == "B"), None)
    consent = spec.scope_revision() or 0
    sections = {}
    if prior and prior["lead2_revision"] >= consent:
        before = spec.snapshot(prior["lead2_revision"]).graph
        sections["Changes since the last offer"] = list(
            b_changes(before, snapshot.graph, store.read(prior["plan"]), plan))
    elif consent:
        sections[SPEC_COMPARISON] = list(
            change_rows(spec.snapshot(consent).graph, snapshot.graph, complete=True))
    if base:
        sections["Earlier acceptance changes — decide separately"] = list(
            change_rows(spec.snapshot(base).graph, snapshot.graph))
    plan["open"] = list(dict.fromkeys(row["reason"] for _, _, row in store.records("lead2_planning_note")
                                      if row["review"] == cursor.review))
    retained = []
    if refresh:
        retained = [row for row in store.read(cursor.decision)["ask"]["retained"]
                    if row["group"].startswith("priority-")]
    elif prior:
        # A request to revise the plan does not discard pending picks for surviving stories.
        picks = next((row["priorities"] for _, _, row in reversed(store.records("approval"))
                      if row.get("subject") == prior and "priorities" in row), {})
        retained = [dict(group="priority-" + row["id"], optionId=picks[row["id"]], label=row["story"])
                    for row in priorities if row["id"] in picks and row["priority"] != picks[row["id"]]]
    with store.transaction():
        if store.cursor() != cursor or spec.snapshot().revision != snapshot.revision:
            return
        plan_ref = store.record("lead2_plan", plan) if plan != original else cursor.leadPlan
        store.cursor(replace(cursor, leadPlan=plan_ref, decision=None, failure=""))
        chat.request(
            store, "B", snapshot.revision, [*groups, chat.gate_group("B")],
            proposal=b_summary(snapshot.graph, plan, groups, {}),
            summary="Plan with open checks" if plan["open"] else "Review the plan",
            plan=plan_ref, review=cursor.review,
            details={"overview": overview(snapshot.graph, plan), "priorities": priorities, "notices": plan["access_warnings"],
                     "changes": {title: rows for title, rows in sections.items() if rows},
                     "retained": retained,
                     **({"prices": plan["prices"]} if plan.get("prices") else {})},
        )
