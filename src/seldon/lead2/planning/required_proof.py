"""C8/C15: every promised outcome needs evidence, including an agreed investigation."""

from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import Delta


def reviewed(answer, references, graph):
    """Negative findings are possible only for investigations. All promises still need proof."""
    reasons = {references.get(row["ref"].strip().lstrip("$"), row["ref"]): row["reason"]
               for row in answer["investigations"] if row["reason"].strip()}
    return {ref: why for ref, why in reasons.items() if graph.nodes.get(ref, {}).get("kind") == "promise"}


def for_revision(store, snapshot, plan):
    """Owner-approved release changes carry proof for their new and changed promises."""
    spec = SpecStore(store, readonly=True)
    base = spec.pins().get("B")
    required = dict.fromkeys(plan.get("required_proof", ()))
    if base is not None and snapshot.revision != base:
        original = spec.snapshot(base)
        changes = Delta(original.graph, snapshot.graph).promises()
        required.update(dict.fromkeys((*changes["added"], *changes["changed"])))
    return required.keys() & snapshot.graph.nodes.keys()
