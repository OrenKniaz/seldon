"""C8/C15: the owner approves which promises need evidence at B."""

from seldon.lead2.build import build_brief
from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import Delta
from seldon.shared import inference
from seldon.shared.schema import REFS, array, choice, obj

KIND = "LEAD2-REQUIRED-PROOF"


def add_to_plan(store, provider, snapshot, plan):
    if plan.get("required_proof_revision") == snapshot.revision:
        return plan
    promises = {ref: row for ref, row in snapshot.graph.nodes.items() if row["kind"] == "promise"}
    unresolved = []

    def bind(body, schema):
        picks = body.get("required") if isinstance(body, dict) else None
        if not isinstance(picks, list) or not all(isinstance(ref, str) for ref in picks):
            return body
        refs = dict.fromkeys(ref.strip().lstrip("$") for ref in picks)
        unresolved[:] = [ref or "(empty)" for ref in refs if ref not in promises]
        return {**body, "required": [ref for ref in promises if ref in refs]}

    question = build_brief.question(
        KIND, obj(required=array(choice(*promises)) if promises else REFS),
        "Select the promise IDs that need behavioral evidence before recommending acceptance. "
        "Use the owner's actual stakes and the accepted design. Include material promises even if "
        "proving them will need field access. Return only IDs from the supplied promises.",
        **{"Owner's words": store.read(store.cursor().kickoff)["words"], "Promises": promises},
    )
    source, answer = inference.call(store, provider, question, normalise=bind)
    return {**plan, "required_proof_revision": snapshot.revision, "required_proof_source": source,
            "required_proof": answer["required"], "required_proof_unresolved": unresolved}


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
