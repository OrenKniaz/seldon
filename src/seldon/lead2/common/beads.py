"""Planner-sized work. Resolve local labels once, then schedule only by approved IDs."""

import os
from graphlib import CycleError, TopologicalSorter


def capacity():
    if "concurrent" in {key.strip() for key in os.getenv("SELDON_OFF", "").split(",")}:
        return 0
    try:
        return max(0, int(os.getenv("SELDON_CONCURRENT", "0")))
    except ValueError:
        return 0


def resolve(rows, references):
    def key(value):
        return value.strip().lstrip("$")

    names = {key(row["id"]) for row in rows}
    result = []
    for row in rows:
        after, consumes = [], {}
        for edge in row["after"]:
            label = key(edge["id"])
            parent = label if label in names else references.get(label, label)
            after.append(parent)
            if edge["kind"] == "contract":
                consumes[parent] = edge["contract"].strip()
        result.append(dict(id=key(row["id"]), area=row["area"], contracts=list(map(key, row["contracts"])),
                           outcomes=list(dict.fromkeys(references.get(key(x), key(x)) for x in row["outcomes"])),
                           after=after, consumes=consumes))
    return result


def schedule(rows, remaining, graph, job, previous, proof):
    """Project a standing proposal onto this delivery. Shared references do not order work."""
    owners, tasks = {}, {}
    blocked = {k for k, v in previous.items() if v["status"] == "blocked"}
    merged = set(job["preserve"]) - remaining.keys()
    merged.update(b for a, b in graph.links if a in job["preserve"] and b not in remaining)
    merged.update(k for row in proof.values() if row["status"] == "checked" for k in row["outcomes"])
    for row in rows:
        name = row["id"]
        if not name or name in tasks or not row["outcomes"]:
            return {}, f"Expected unique nonempty bead IDs with outcomes, got {row}. Give each group one ID."
        tasks[name] = dict(row, after=set(), outcomes=[k for k in row["outcomes"] if k in remaining])
        for key in row["outcomes"]:
            if key in owners or graph.nodes.get(key, {}).get("kind") not in ("story", "promise"):
                return {}, f"Expected one bead per known outcome, got duplicate or unknown {key}. Fix that ID."
            owners[key] = name
    if missing := remaining.keys() - owners.keys():
        return {}, f"Expected every open ID once, got missing {sorted(missing)}. Add these to beads."
    held = {r["id"] for r in rows if blocked.intersection(r["outcomes"])}
    done = {r["id"] for r in rows if merged.issuperset(r["outcomes"])}
    edges = ((story, dep) for wave in job["build"] for story in wave["stories"] for dep in wave.get("after", ()))
    for a, b in edges:
        if a in remaining and b in blocked:
            tasks[owners[a]]["held"] = True
        if a in remaining and (b in remaining or owners.get(b) in proof) and owners[a] != owners[b]:
            tasks[owners[a]]["after"].add(owners[b])
    for row in rows:
        task = tasks[row["id"]]
        for dep in row["after"]:
            parent = dep if dep in tasks else owners.get(dep)
            if dep in done or dep in merged:
                if parent in proof and parent != row["id"]:
                    task["after"].add(parent)
                continue
            if dep in blocked or parent in held:
                task["held"] = True
                continue
            if parent not in tasks or task["outcomes"] and not tasks[parent]["outcomes"]:
                return {}, (f"Expected after to name a known bead or merged work, got {dep} on {row['id']}. "
                            "Use the prerequisite bead ID or remove the stale edge.")
            task["after"].add(parent)
    try:
        order = TopologicalSorter({key: task["after"] for key, task in tasks.items()})
        for key in order.static_order():
            # A regressed input holds even an indirect consumer of an already checked bead.
            for parent in tuple(tasks[key]["after"]):
                tasks[key]["after"].update(tasks[parent]["after"])
    except CycleError as error:
        return {}, f"Expected acyclic after links, got {' -> '.join(error.args[1])}. Group the cycle or fix after."
    return {key: task for key, task in tasks.items() if task["outcomes"] and not task.get("held")}, ""


def revise(store, old_plan, before, after):
    """In the scope transaction, retire changed contracts and their downstream proof."""
    from dataclasses import replace
    from .delivery_plan import mission, scope
    from seldon.lead2.build import outcomes
    from seldon.lead2.store import SpecStore
    from seldon.lead2.store.graph import Delta

    cursor = store.cursor()
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    prior = store.read(old_plan)
    plan = store.read(cursor.leadPlan)
    previous = last.get("beads", prior.get("beads"))
    if not previous:
        return
    proposed = plan.get("beads") if plan.get("beads") != prior.get("beads") else previous
    delta = Delta(before.graph, after.graph)
    changed = delta.nodes | {a for a, _ in delta.links}
    for graph in (before.graph, after.graph):
        for key in tuple(changed & graph.nodes.keys()):
            changed.update(graph.follow(key, upstream=True))
    rows = [dict(row, outcomes=[k for k in row["outcomes"] if k in after.graph.nodes]) for row in proposed]
    rows = [row for row in rows if row["outcomes"]]
    known = {k for row in rows for k in row["outcomes"]}
    for key in sorted(after.graph.nodes.keys() - before.graph.nodes.keys() - known):
        if after.graph.nodes[key]["kind"] in ("story", "promise"):
            rows.append(dict(id=key, outcomes=[key], contracts=[], after=[], area=""))
    removed = {r["id"] for r in previous} - {r["id"] for r in rows}
    for row in rows:
        row["after"] = [k for k in row["after"] if k not in removed and
                        (k not in before.graph.nodes or k in after.graph.nodes)]
        if row.get("consumes"):
            row["consumes"] = {k: v for k, v in row["consumes"].items() if k in row["after"]}

    def prerequisites(plan):
        return {s: (i, wave.get("after", [])) for i, wave in enumerate(plan["build_order"])
                for s in wave["stories"]}

    old, new = prerequisites(prior), prerequisites(plan)
    changed.update(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    stale = set(removed)
    while True:
        size = len(stale)
        for row in rows:
            if (row not in previous or changed.intersection(row["outcomes"])
                    or (changed | stale).intersection(row["after"])
                    or any(changed.intersection(new[k][1]) for k in row["outcomes"] if k in new)):
                stale.add(row["id"])
                changed.update(row["outcomes"])
        if size == len(stale):
            break
    store.record("lead2_bead_revision", dict(revision=after.revision, stale=sorted(stale)))
    if rows != plan.get("beads"):
        ref = store.record("lead2_plan", dict(plan, beads=rows))
        store.cursor(replace(cursor, leadPlan=ref))
    if "beadStart" not in last:
        return
    job = mission(store, after)
    if not job["build"]:
        return
    scoped, _ = scope(after, plan, job)
    due = outcomes.assigned(store, SpecStore(store, readonly=True), scoped.graph, job)
    progress = {k: last["outcomes"][k] if k in last["outcomes"] and k not in changed
                else dict(label=label, status="not_yet", advanced=False, reported=False) for k, label in due.items()}
    proof = {k: v for k, v in last["beadProof"].items() if k not in stale}
    last.update(revision=after.revision, outcomes=progress, beads=rows, beadProof=proof, idle=0,
                beadIdle={k: v for k, v in last["beadIdle"].items() if k not in stale},
                ready=False, outcome="not_yet", asked=None)
    ref = store.record("lead2_bead_revision_state", last)
    store.cursor(replace(store.cursor(), leadReturn=ref))
