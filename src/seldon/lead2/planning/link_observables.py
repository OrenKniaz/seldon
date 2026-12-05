"""C8/C26: author the link observations that the owner sees and approves at B."""

from seldon.lead2.build import build_brief
from seldon.lead2.store import SpecStore
from seldon.lead2.walk import coverage
from seldon.shared import inference
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import TEXT, choice, obj

KIND = "LEAD2-LINK-OBSERVABLES"
ROW = {"anyOf": [obj(surface=choice("state", "screen", "not_applicable"), observable=TEXT, procedure=choice("")),
                 obj(surface=choice("owner"), observable=TEXT, procedure=TEXT)]}
BRIEF = (
    "Define the one outcome that decides each promise, scenario and role link. Work from the promise's "
    "result and failure condition. A step or screen label by itself is insufficient if the promise could "
    "still fail as described. Give one checkable outcome for this role and keep the conditions required to "
    "observe it in the accepted journey. Do not repeat the whole scenario or combine several assertions. "
    "Use state when an API or persisted readback decides the claim, and screen when the role must see "
    "the result. Name the readback or visible result. Use local proof when the accepted condition can be "
    "reached with ordinary local actions. Choose owner when deciding the claim requires real devices, "
    "real networks, real external services, off-machine actions, or conditions excluded from local testing. "
    "Actual machine reboot, VM setup and host network isolation are owner field conditions. "
    "Keep the conditions essential to the observation. Give a short procedure for each owner check and "
    "leave procedure empty for local checks. If a linked promise has no outcome for that role in that scenario, choose not_applicable "
    "and give the concrete reason in observable. A hard or inconvenient check is still applicable. "
    "Return one entry for every supplied link ID."
)


def add_to_plan(store, provider, snapshot, plan):
    if plan.get("link_observables_revision") == snapshot.revision:
        return plan
    graph = snapshot.graph
    links = coverage.checklist(graph, coverage.stories(graph))
    if not links:
        return {**plan, "link_observables_revision": snapshot.revision, "link_observables": {}}
    nodes = {ref: graph.nodes[ref] for scope in links.values()
             for ref in (scope["promise"], scope["scenario"], scope["role"], *scope["stories"])}
    question = build_brief.question(KIND, obj(observables=obj(**dict.fromkeys(links, ROW))), BRIEF,
        **{"Owner's words": store.read(store.cursor().kickoff)["words"],
           "Nodes": nodes, "Link IDs": links})
    reconcile_call(store)
    source, answer = inference.call(store, provider, question)
    return {**plan, "link_observables_revision": snapshot.revision, "link_observables_source": source,
            "link_observables": answer["observables"]}


def active(store, snapshot, plan, scopes):
    revision = plan.get("link_observables_revision")
    definitions = plan.get("link_observables", {})
    if not definitions or revision == snapshot.revision:
        return definitions
    approved = SpecStore(store, readonly=True).snapshot(revision).graph.nodes
    return {key: row for key, row in definitions.items() if key in scopes
            and all(approved.get(ref) == snapshot.graph.nodes[ref] for ref in key.split("/"))}
