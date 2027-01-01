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
    original = store.read(approval["subject"]["plan"])["build_order"]
    selected = {wave_number(i, wave) for i, wave in enumerate(original, 1)
                if f"delivery-{i}" in approval["demonstrations"]}
    return plan, order, [f"delivery-{i}" for i, wave in enumerate(plan["build_order"], 1)
                         if wave_number(i, wave) in selected]


def _next_delivery(order, shown=()):
    return next((ref for ref in order if ref not in shown), None)


def _holds(graph, plan):
    held = {ref for ref, node in graph.nodes.items() if node.get("timing")}
    if not held:
        return {}, set()
    links = [(a, b) for a, b in graph.links if graph.nodes[b]["kind"] == "promise"]
    waiting = {a for a, b in links if b in held} - {a for a, b in links if b not in held}
    # The approved order puts prerequisites first, including access supplied by a held wave.
    unavailable = {key for key, row in access_fields(plan).items()
                   if row.get("promises") and set(row["promises"]) <= held}
    for wave in plan["build_order"]:
        if (waiting | unavailable).intersection(wave.get("after", ())):
            waiting.update(wave["stories"])
    held |= {b for a, b in links if a in waiting} - {b for a, b in links if a not in waiting}
    return {ref: graph.nodes[ref]["result"] for ref in sorted(held)}, waiting


def _pending(count, closed, parked):
    return [i for i in range(1, count + 1) if i not in closed and f"delivery-{i}" not in parked]


def covered(record):
    """Older handoffs closed the prefix. At C the assignment itself names any skipped waves."""
    if "covered" in record:
        return set(record["covered"])
    return set(_pending(record.get("through", 0), (), record.get("on_hold", {})))


def completed_numbers(store, handoff):
    if not handoff:
        return set()
    point = store.read(handoff["point"])
    waves = store.read(point["plan"])["build_order"]
    return {wave_number(i, waves[i - 1]) for i in covered(handoff)}


def mission(store, snapshot, change=None, *, plan_ref=None):
    cursor = store.cursor()
    approval = store.read(cursor.B)
    plan_ref = plan_ref or cursor.leadPlan
    plan, order, selected = _deliveries(store, approval, plan_ref)
    previous = store.read(cursor.checkin) if cursor.checkin else {}
    finished = completed_numbers(store, previous)
    closed = {i for i, wave in enumerate(plan["build_order"], 1) if wave_number(i, wave) in finished}
    point = store.read(previous["point"]) if previous else {}
    waves = plan["build_order"]
    _, waiting = _holds(snapshot.graph, plan)
    parked = {ref: order[ref] for ref, row in zip(order, waves, strict=True) if row["stories"]
              and set(row["stories"]) <= waiting}
    # C has no Continue handoff. Releasing an earlier wave preserves the reviewed build.
    released = {}
    if change and point.get("revision") != snapshot.revision:
        walk = store.read(store.read(change)["subject"]["walk"])
        prior = store.read(walk["source"])["mission"]
        if prior["final"] and prior.get("on_hold", {}).keys() - parked.keys():
            point = walk
            old = store.read(prior["plan"])["build_order"]
            finished = {wave_number(i, old[i - 1]) for i in covered(prior)}
            closed = {i for i, row in enumerate(waves, 1) if wave_number(i, row) in finished}
            released = dict(preserveRevision=walk["revision"])
    shown = set(point.get("stories", ())) - waiting
    preserve = [ref for row in waves for ref in row["stories"] if ref in shown]
    pending = _pending(len(waves), closed, parked)
    if not pending:
        if parked or not waves:
            return dict(build=[], on_hold=parked, preserve=preserve)
        # With the pending stages removed, prove the amended product cumulatively at C.
        pending = [len(waves)]
    end = next((i for i in pending if f"delivery-{i}" in selected), pending[-1])
    destination = f"delivery-{end}"
    build = [i for i in pending if i <= end]
    positions = closed.union(build)
    future = [i for i in pending if i > end]
    demo = waves[end - 1].get("demo") or delivery_name(waves[end - 1])
    return dict(acceptance=ACCEPTANCE, investigations=plan.get("investigations", {}),
                choices=plan.get("choices", []), approval=cursor.B, revision=snapshot.revision,
                plan=plan_ref,
                base=cursor.candidate, previous=cursor.checkin, destination=destination,
                through=end, final=not future, build=[waves[i - 1] for i in build],
                preserve=preserve,
                demo=demo if destination in selected else "", **released,
                **(dict(on_hold=parked) if parked else {}),
                **(dict(covered=sorted(positions)) if positions != set(range(1, end + 1)) else {}),
                future=[delivery_name(waves[i - 1]) for i in future])


def mission_brief(job, plan, graph):
    """Number the displayed waves without changing the saved assignment used for recovery."""
    waves = plan["build_order"]
    future = _pending(len(waves), covered(job), job.get("on_hold", {}))
    job = {key: value for key, value in job.items() if key != "choices"}
    return dict(job, investigations={k: v for k, v in job["investigations"].items() if k in graph.nodes},
                **(dict(following=future[0]) if future else {}),
                build=[dict(row, outcome=wave_label(i, row),
                            stories=[s for s in row["stories"] if s in graph.nodes])
                       for i, row in enumerate(waves, 1) if row in job["build"]],
                future=[wave_label(i, waves[i - 1]) for i in future])


def scope(snapshot, plan, job):
    """Use the same accepted prefix for WORK and W3. Final includes post-B edits."""
    graph = snapshot.graph
    held, waiting = _holds(graph, plan)
    if held:
        # Keep shared proof for active siblings. The stored graph retains the whole branch.
        excluded = {child for ref in held for child in graph.follow(ref)}
        for ref in tuple(excluded):
            if any(parent not in held and graph.nodes[parent]["kind"] == "promise"
                   for parent in graph.follow(ref, upstream=True)):
                excluded.discard(ref)
        excluded.update(waiting)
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
    positions = covered(job)
    waves = [row for i, row in enumerate(plan["build_order"], 1)
             if i <= job["through"] or i in positions]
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


def delivery_progress(order, last, shown, state, started, handoff):
    reached = max((i for i, ref in enumerate(order, 1) if ref in shown), default=0)
    job = last.get("mission", {})
    through = job.get("through", 0)
    # Showing a demo doesn't close it. Only Continue hands work to the following wave.
    building = None
    if state == LEAD2_READY and (started or last):
        pending = _pending(len(order), covered(handoff), job.get("on_hold", {}))
        building = next(iter(pending), None)
    progress = {}
    for index, ref in enumerate(order, 1):
        if ref in job.get("on_hold", {}):
            progress[ref] = "on hold"
        elif index == building:
            progress[ref] = "building"
        elif index <= reached:
            current = through == reached or job.get("final")
            progress[ref] = "built" if current and state != LEAD2_READY else "stale"
        elif index <= through and state != LEAD2_READY:
            progress[ref] = "under review" if state == LEAD2_WALK else "built"
        else:
            progress[ref] = "planned"
    return progress
