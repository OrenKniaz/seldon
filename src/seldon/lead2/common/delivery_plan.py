"""C8/C17: read the approved delivery order and project its build progress."""

import re
from dataclasses import replace

from seldon.shared.states import LEAD2_READY, LEAD2_WALK

from .field_access import access_fields


ACCEPTANCE = ("The builder delivers each result, its checks and a fresh-copy guide. "
              "Independent review checks all deliveries so far. A missing result fails even if recorded. "
              "Only a named investigation can end with a negative finding.")


# Older approved plans encoded the ID in the title. Keep it separate from execution order.
_PREFIX = re.compile(r"^wave\s+#?(\d+)\b[\s.:,·)–—-]*", re.I)


def wave_number(position, delivery):
    if "number" in delivery:
        return delivery["number"]
    prefix = _PREFIX.match(delivery["outcome"].strip())
    return int(prefix[1]) if prefix else position


def delivery_name(delivery, field="outcome"):
    outcome = " ".join(delivery[field].split())
    outcome = re.sub(r"^\d+[.)]\s+", "", outcome)
    return _PREFIX.sub("", outcome) or "Delivery"


def wave_label(number, delivery):
    return f"Wave {wave_number(number, delivery)} · {delivery_name(delivery)}"


def demonstrations(plan, groups, picked):
    return [g["id"] for g in groups if g["id"].startswith("delivery-")
            and picked.get(g["id"], {}).get("optionId") == "show"]


def place(graph, order, start=1, previous=None):
    """Move only explicitly placed stories. Keep the approved stage and demo identities."""
    positions = {wave_number(i, row): i for i, row in enumerate(order, 1)}
    moves = {ref: max(start, positions[n]) for ref, node in graph.nodes.items()
             if (n := node.get("wave")) and n in positions and
             (previous is None or previous.nodes.get(ref, {}).get("wave") != n)}
    return [dict(row, stories=[ref for ref in row["stories"] if ref in graph.nodes and ref not in moves]
                 + [ref for ref, wave in moves.items() if wave == i]) for i, row in enumerate(order, 1)]


def placements(graph, plan, start=1):
    waves = {ref: max(start, i) for i, row in enumerate(plan.get("build_order", ()), 1)
             for ref in row["stories"] if ref in graph.nodes}
    for story, promise in graph.links:
        if story in waves and graph.nodes[promise]["kind"] == "promise":
            waves[promise] = min(waves.get(promise, waves[story]), waves[story])
    order = plan.get("build_order", ())
    return {ref: wave_number(pos, order[pos - 1]) for ref, pos in waves.items()}


def _deliveries(store, approval, plan_ref=None):
    plan = store.read(plan_ref or approval["subject"]["plan"])
    order = {f"delivery-{i}": wave_label(i, item) for i, item in enumerate(plan["build_order"], 1)}
    return plan, order, [ref for ref in order if ref in approval["demonstrations"]]


def _next_delivery(order, shown=()):
    return next((ref for ref in order if ref not in shown), None)


def mission(store, revision):
    cursor = store.cursor()
    approval = store.read(cursor.B)
    plan, order, selected = _deliveries(store, approval, cursor.leadPlan)
    previous = store.read(cursor.checkin) if cursor.checkin else {}
    start = previous.get("through", 0)
    destination = next((ref for ref in list(order)[start:] if ref in selected), next(reversed(order)))
    end = list(order).index(destination) + 1
    waves = plan["build_order"]
    demo = waves[end - 1].get("demo") or delivery_name(waves[end - 1])
    return dict(acceptance=ACCEPTANCE, investigations=plan.get("investigations", {}),
                choices=plan.get("choices", []), approval=cursor.B, revision=revision,
                plan=cursor.leadPlan,
                base=cursor.candidate, previous=cursor.checkin, destination=destination,
                through=end, final=end == len(order), build=waves[start:end],
                preserve=[ref for row in waves[:start] for ref in row["stories"]],
                demo=demo if destination in selected else "",
                future=[delivery_name(row) for row in waves[end:]])


def mission_brief(job, plan, graph):
    """Number the displayed waves without changing the saved assignment used for recovery."""
    end = job["through"]
    start = end - len(job["build"])
    waves = plan["build_order"]
    return dict(job, investigations={k: v for k, v in job["investigations"].items() if k in graph.nodes},
                build=[dict(row, outcome=wave_label(i, row),
                            stories=[s for s in row["stories"] if s in graph.nodes])
                       for i, row in enumerate(job["build"], start + 1)],
                future=[wave_label(i, row) for i, row in enumerate(waves[end:], end + 1)])


def scope(snapshot, plan, job):
    """Use the same accepted prefix for WORK and W3. Final includes post-B edits."""
    graph = snapshot.graph
    held = {ref: node["result"] for ref, node in graph.nodes.items() if node.get("timing")}
    if held:
        # Keep shared proof for active siblings. The stored graph retains the whole branch.
        excluded = {child for ref in held for child in graph.follow(ref)}
        for ref in tuple(excluded):
            if any(parent not in held and graph.nodes[parent]["kind"] == "promise"
                   for parent in graph.follow(ref, upstream=True)):
                excluded.discard(ref)
        parents = {a for a, b in graph.links if b in held}
        active_parents = {a for a, b in graph.links if b not in held and graph.nodes[b]["kind"] == "promise"}
        excluded.update(parents - active_parents)
        active = graph.nodes.keys() - excluded
        snapshot = replace(snapshot, graph=replace(graph,
            nodes={k: v for k, v in graph.nodes.items() if k in active},
            links=tuple(link for link in graph.links if set(link) <= active)))
        fields = []
        for key, row in access_fields(plan).items():
            if promises := row.get("promises"):
                if not (remaining := [ref for ref in promises if ref in active]):
                    continue
                row = dict(row, promises=remaining)
            fields.append(dict(row, id=key))
        plan = dict(plan, access=fields, excluded=held,
                    required_proof=[k for k in plan.get("required_proof", ()) if k in active])
    return agreement(snapshot, plan, job)


def agreement(snapshot, plan, job):
    """The accepted prefix keeps even promises that are temporarily on hold."""
    if not job or len(plan["build_order"]) == 1:
        return snapshot, plan
    waves = plan["build_order"][:job["through"]]
    graph = snapshot.graph
    if not job["final"]:
        stories = {ref for row in waves for ref in row["stories"] if ref in graph.nodes}
        refs = {key for ref in stories for key in graph.follow(ref)}
        # Stack decisions apply across deliveries even without a link to this wave.
        refs.update(ref for ref, node in graph.nodes.items() if node["kind"] == "design" or node.get("owner_choice"))
        refs.update(b for a, b in graph.links if a in stories and graph.nodes[b]["kind"] == "walk")
        # A shared walk must not bring a future sibling story into this assignment.
        refs.update(a for a, b in graph.links if b in refs and graph.nodes[a]["kind"] == "person")
        graph = replace(graph, nodes={k: v for k, v in graph.nodes.items() if k in refs},
                        links=tuple(link for link in graph.links if set(link) <= refs))
        snapshot = replace(snapshot, graph=graph)
    access = access_fields(plan)
    due = {key for row in waves for key in row.get("access", ())}
    fields = [dict(row, id=key) for key, row in access.items() if key in due]
    return snapshot, dict(plan, build_order=waves, access=fields,
                          required_proof=[ref for ref in plan.get("required_proof", ()) if ref in graph.nodes])


def delivery_progress(order, last, shown, state, started):
    reached = max((i for i, ref in enumerate(order, 1) if ref in shown), default=0)
    through = last.get("mission", {}).get("through", 0)
    progress = {}
    for index, ref in enumerate(order, 1):
        if index <= reached:
            progress[ref] = "built" if through == reached and state != LEAD2_READY else "stale"
        elif index <= through and state != LEAD2_READY:
            progress[ref] = "under review" if state == LEAD2_WALK else "built"
        elif index == reached + 1 and started and state == LEAD2_READY:
            progress[ref] = "building"
        else:
            progress[ref] = "planned"
    return progress
