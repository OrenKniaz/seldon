"""C15/C26: project stories and their accepted promises."""

from seldon.lead2.common.delivery_plan import placements


def commitments(agreed, plan, graph, runnable):
    """The same scoped graph as WORK determines what is due, including shared promises."""
    waves = placements(agreed, plan)
    active = {step["promise"] for step in runnable.values()}
    due, later = {}, {}
    owners = {}
    for source, target in agreed.links:
        if agreed.kinds((source, target)) == ("promise", "design"):
            owners.setdefault(target, set()).add(source)
    for ref, node in agreed.nodes.items():
        if node["kind"] == "promise" and not node.get("timing"):
            if ref in active:
                due[ref] = dict(wave=waves.get(ref), result=node["result"])
            elif ref not in graph.nodes and ref in waves:
                later[ref] = dict(wave=waves[ref], result=node["result"])
        elif node["kind"] == "design" and ref in graph.nodes:
            # The scoped graph keeps stack decisions, even ones linked only to future work.
            linked = owners.get(ref, set())
            if not linked or linked & active or node.get("owner_choice"):
                due[ref] = dict(decision=node["decision"])
            elif linked.isdisjoint(graph.nodes):
                later[ref] = dict(decision=node["decision"])
    return dict(due=due, later=later)


def stories(graph):
    rows = {}
    for ref, node in graph.nodes.items():
        if node["kind"] != "story":
            continue
        promises = {p for p in graph.follow(ref) if graph.nodes[p]["kind"] == "promise"}
        walks = {w for p in promises for w in graph.follow(p) if graph.nodes[w]["kind"] == "walk"}
        walks |= {b for a, b in graph.links if a == ref and graph.nodes[b]["kind"] == "walk"}
        roles = {p["role"] for a, b in graph.links if b in walks | {ref}
                 and (p := graph.nodes[a])["kind"] == "person"}
        rows[ref] = dict(title=node.get("title") or node["story"], story=node["story"],
                         priority=node.get("priority", "must"), roles=sorted(roles),
                         promises=sorted(promises), walks=sorted(walks))
    return rows
