"""C15/C26: project stories and their accepted promises."""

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
