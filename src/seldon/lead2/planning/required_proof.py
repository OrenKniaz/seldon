"""C8/C15: every promised outcome needs evidence, including an agreed investigation."""

from seldon.lead2.store import SpecStore


def reviewed(answer, references, graph):
    """Negative findings are possible only for investigations. All promises still need proof."""
    reasons = {references.get(row["ref"].strip().lstrip("$"), row["ref"]): row["reason"]
               for row in answer["investigations"] if row["reason"].strip()}
    return {ref: why for ref, why in reasons.items() if graph.nodes.get(ref, {}).get("kind") == "promise"}


def for_revision(store, snapshot, plan):
    """Owner-approved release changes carry proof for their new and changed promises."""
    spec = SpecStore(store, readonly=True)
    base = spec.pins().get("B")
    required = set(plan.get("required_proof", ()))
    if base is not None and snapshot.revision != base:
        original = spec.snapshot(base)
        required.update(ref for ref, node in snapshot.graph.nodes.items()
                        if node["kind"] == "promise" and node != original.graph.nodes.get(ref))
    return required & snapshot.graph.nodes.keys()
