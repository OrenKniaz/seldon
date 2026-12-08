"""C9: label the approved plan IDs supplied to the builder."""


def catalog(graph):
    return {ref: row.get("result", row.get("story", row.get("purpose", row.get("scenario", ""))))
            for ref, row in graph.nodes.items() if row["kind"] in {"promise", "story", "check", "walk"}}
