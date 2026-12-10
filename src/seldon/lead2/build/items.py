"""C9: label the approved plan IDs supplied to the builder."""


LABEL = {"person": "role", "story": "story", "promise": "result", "design": "decision",
         "interface": "contract", "check": "expected", "walk": "scenario"}


def catalog(graph, shown):
    return {ref: row.get(LABEL.get(row["kind"], ""), "") for ref, row in graph.nodes.items() if ref in shown}
