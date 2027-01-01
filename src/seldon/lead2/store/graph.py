"""C9/C10: typed links, edits, and the impact of a snapshot delta."""

from dataclasses import dataclass, field
from uuid import uuid4

from .contracts import NODE_BODIES

PROOF = {
    ("promise", "design"), ("promise", "interface"), ("design", "interface"),
    ("design", "check"), ("design", "walk"), ("interface", "check"), ("interface", "walk"),
    ("promise", "check"), ("promise", "walk"), ("check", "walk"),
}
LINEAGE = PROOF | {("dream", "story"), ("story", "promise")}
CONTEXT = {("person", "story"), ("person", "walk"), ("story", "walk"), ("design", "person")}


@dataclass(frozen=True)
class Graph:
    nodes: dict[str, dict] = field(default_factory=dict)
    links: tuple[tuple[str, str], ...] = ()

    # Keep retired numbers reserved. JSON key order must never assign planner handles.
    story_keys: dict[str, str] = field(default_factory=dict)
    replacements: dict[str, list[str]] = field(default_factory=dict)

    def __post_init__(self):
        for ref, node in self.nodes.items():
            if node["kind"] == "story" and ref not in self.story_keys:
                self.story_keys[ref] = f"s{len(self.story_keys) + 1}"

    def kinds(self, link: tuple[str, str]) -> tuple[str, str]:
        source, target = link
        return self.nodes[source]["kind"], self.nodes[target]["kind"]

    def follow(self, node: str, edges=LINEAGE, *, upstream: bool = False) -> set[str]:
        """Follow one direction at a time so a shared check does not pull in sibling promises."""
        neighbors: dict[str, list[str]] = {}
        for link in self.links:
            if self.kinds(link) in edges:
                source, target = reversed(link) if upstream else link
                neighbors.setdefault(source, []).append(target)
        seen = {node}
        pending = [node]
        while pending:
            for target in neighbors.get(pending.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    pending.append(target)
        return seen

    def select(self, refs: set[str]) -> "Graph":
        refs = refs | {source for source, target in self.links
                       if target in refs and self.kinds((source, target)) == ("story", "walk")}
        refs |= {target for source, target in self.links if source in refs
                 and self.kinds((source, target)) == ("story", "design")}
        people = set()
        for link in self.links:
            source, target = link
            kinds = self.kinds(link)
            if target in refs and kinds in {("person", "story"), ("person", "walk")}:
                people.add(source)
            if source in refs and kinds == ("design", "person"):
                people.add(target)
        refs |= people
        return Graph({ref: self.nodes[ref] for ref in sorted(refs)},
                     tuple(link for link in self.links if set(link) <= refs), self.story_keys.copy())


def review_issues(graph, *, planner=True):
    """Count missing trace relationships separately so review can measure progress."""
    issues = []
    for ref, node in graph.nodes.items():
        if node["kind"] == "story":
            sources = {graph.nodes[source]["kind"] for source, target in graph.links if target == ref}
            missing = {"role": "person"}
            if not planner:
                missing["owner's words"] = "dream"
            issues.extend(f"Feature has no {label} linked yet: {node['story']}"
                          for label, kind in missing.items() if kind not in sources)
            if graph.follow(ref) == {ref}:
                issues.append(f"Feature has no promise linked yet: {node['story']}")
        elif planner and node["kind"] == "design":
            if not any(graph.nodes[key]["kind"] == "promise" for key in graph.follow(ref, upstream=True)):
                issues.append(f"Trace this design to a promise or explain deferral: {node['decision']}")
        elif node["kind"] == "promise":
            roots = {graph.nodes[parent]["kind"] for parent in graph.follow(ref, upstream=True)}
            witnesses = {graph.nodes[child]["kind"] for child in graph.follow(ref, PROOF)}
            missing = {"design", "check", "walk"} - witnesses
            if planner and "story" not in roots:
                missing.add("feature")
            if not planner and "dream" not in roots:
                missing.add("link to the owner's words")
            issues.extend(f"Promise has no {kind} yet: {node['result']}" for kind in sorted(missing))
    return issues or (["The spec has no features yet."] if not any(
        node["kind"] == "story" for node in graph.nodes.values()) else [])


def edited(graph: Graph, batch: dict) -> tuple[Graph, dict[str, str]]:
    nodes = graph.nodes.copy()
    links = set(graph.links)
    successors = {}
    names: dict[str, str] = {}
    additions = {}
    for index, edit in enumerate(batch["edits"]):
        if edit["op"] == "add":
            ref = uuid4().hex
            additions[index] = ref
            if edit["name"] is not None:
                name = "$" + edit["name"].strip().lstrip("$")
                if name == "$" or name in names:
                    raise ValueError(f"Give each named addition a distinct name, found {name!r}")
                names[name] = ref

    kinds = {ref: node["kind"] for ref, node in nodes.items()}
    kinds.update((ref, batch["edits"][index]["node"]["kind"]) for index, ref in additions.items())

    def resolve(name):
        ref = name if name in kinds else names.get("$" + name.strip().lstrip("$"), name)
        if ref not in kinds:
            raise ValueError(f"Unknown node {name!r}. Use an existing ID or a batch-local $name.")
        return ref

    # Declare additions first so links can refer forward to any named node in the batch.
    nodes.update((ref, batch["edits"][index]["node"]) for index, ref in additions.items())
    for edit in batch["edits"]:
        op = edit["op"]
        if op == "amend":
            ref = resolve(edit["id"])
            if ref not in nodes or kinds[ref] != edit["node"]["kind"]:
                raise ValueError(f"Amend an active node of kind {kinds[ref]} at {edit['id']}.")
            nodes[ref] = edit["node"]
        elif op == "retire":
            nodes.pop(resolve(edit["id"]), None)
        elif op == "replace":
            source, target = resolve(edit["source"]), resolve(edit["target"])
            if kinds[source] == kinds[target] == "promise":
                successors.setdefault(source, []).append(target)
        elif op in {"link", "unlink"}:
            source, target = resolve(edit["source"]), resolve(edit["target"])
            pair = (kinds[source], kinds[target])
            allowed = LINEAGE | CONTEXT
            if pair not in allowed:
                if pair[::-1] not in allowed:
                    raise ValueError(f"Connect nodes with a trace relation. {pair[0]} to {pair[1]} has none.")
                source, target = target, source
            if op == "link":
                links.add((source, target))
            else:
                links.discard((source, target))
    # Follow reissues across successive accepted revisions between walks.
    replacements = {}
    for old, targets in (graph.replacements | successors).items():
        active = [ref for target in targets for ref in successors.get(target, [target]) if ref in nodes]
        if old not in nodes and active:
            replacements[old] = list(dict.fromkeys(active))
    return Graph(nodes, tuple(sorted(link for link in links if set(link) <= nodes.keys())),
                 graph.story_keys.copy(), replacements), names


@dataclass(frozen=True)
class Delta:
    before: Graph
    after: Graph

    @property
    def nodes(self) -> set[str]:
        old, new = self.before.nodes, self.after.nodes
        return {ref for ref in old.keys() | new.keys() if old.get(ref) != new.get(ref)}

    @property
    def links(self) -> set[tuple[str, str]]:
        return set(self.before.links) ^ set(self.after.links)

    def affected_stories(self) -> set[str]:
        touched = self.nodes | {ref for link in self.links for ref in link}
        return {ref for graph in (self.before, self.after) for ref, node in graph.nodes.items()
                if node["kind"] == "story" and (graph.select(graph.follow(ref)).nodes.keys() & touched)}

    def promises(self):
        old, new = ({ref: node for ref, node in graph.nodes.items() if node["kind"] == "promise"}
                    for graph in (self.before, self.after))
        shared = old.keys() & new.keys()
        removed = old.keys() - new.keys()
        replaced = {ref: dict(old[ref], successors={key: new[key]["result"] for key in targets})
                    for ref in sorted(removed) if (targets := self.after.replacements.get(ref))}
        return {
            "added": {ref: new[ref] for ref in sorted(new.keys() - old.keys())},
            "changed": {ref: new[ref] for ref in sorted(shared & self.nodes)},
            "replaced": replaced,
            "retired": {ref: old[ref] for ref in sorted(removed - replaced.keys())},
            "kept": {ref: new[ref] for ref in sorted(shared - self.nodes)},
        }

    def describe(self, *, references=True, refs=None) -> tuple[str, ...]:
        changes = []
        for ref in sorted(self.nodes if refs is None else self.nodes & refs):
            old, new = self.before.nodes.get(ref), self.after.nodes.get(ref)
            label = f" {ref}" if references else ""
            if old is None:
                changes.append(f"Added {_label_kind(new['kind'])}{label}: {_body(new)}")
            elif targets := self.after.replacements.get(ref):
                names = ", ".join(_label(self.after, key, references) for key in targets)
                changes.append(f"Promise{label} replaced by {names}")
            elif new is None:
                changes.append(f"Retired {_label_kind(old['kind'])}{label}: {_body(old)}")
            else:
                fields = [f"{_label_kind(key)} from {old.get(key)!r} to {new.get(key)!r}"
                          for key in sorted(old.keys() | new.keys()) if old.get(key) != new.get(key)]
                changes.append(f"Amended {_label_kind(new['kind'])}{label}: " + ", ".join(fields))
        changes.extend(text for link, text in self.link_rows(references=references)
                       if refs is None or set(link) <= refs)
        return tuple(changes)

    def link_rows(self, *, references=False):
        for source, target in sorted(self.links):
            verb = "Linked" if (source, target) in self.after.links else "Unlinked"
            graph = self.after if verb == "Linked" else self.before
            left, right = (_label(graph, ref, references) for ref in (source, target))
            yield (source, target), f"{verb} {left} → {right}"


def _label_kind(name):
    return "feature" if name == "story" else name


def _body(node: dict) -> str:
    return " / ".join(str(value) for key, value in sorted(node.items()) if key != "kind")


def _label(graph: Graph, ref: str, references: bool) -> str:
    node = graph.nodes[ref]
    kind = node["kind"]
    field = next(iter(NODE_BODIES[kind]["properties"]))
    return f"{_label_kind(kind)} {node[field]!r}" + (f" ({ref})" if references else "")
