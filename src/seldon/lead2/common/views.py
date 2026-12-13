"""C9/C19: person-facing and planner-facing views of the same spec."""

from seldon.shared.store import encode
from seldon.lead2.store.contracts import NODE_BODIES
from .delivery_plan import delivery_name, demonstrations
from seldon.lead2.store.evidence import promise_status
from .field_access import access_fields
from seldon.lead2.store.graph import Delta, review_issues
from seldon.lead2.store import SpecStore


def render_person(spec: SpecStore, *, revision: int | None = None, commit: str | None = None,
                  since: int | None = None, detailed=False) -> str:
    snapshot = spec.snapshot(revision)
    graph = snapshot.graph
    status = promise_status(spec, snapshot.revision, commit)
    heading = "Spec" if snapshot.accepted else "Scope proposal"
    lines = [f"# {heading} · revision {snapshot.revision}"]
    if commit is not None:
        lines.append(f"Candidate {commit}")
    first = spec.snapshot(1).graph.nodes if snapshot.revision > 1 else graph.nodes
    replies = [n["words"] for ref, n in graph.nodes.items() if n["kind"] == "dream" and ref not in first]
    if replies:
        lines.extend(("", "## Your answers", *replies))
    shown = set()

    def promise_line(ref):
        node = graph.nodes[ref]
        detail = f"\n  Not met if {node['not_met_if']}" if detailed else ""
        return f"- **{node['action']}** — {node['result']} ({status[ref]}){detail}"

    for story, roles, children in _stories(graph):
        lines += ["", f"## {story}", *roles]
        promises = children & status.keys()
        shown.update(promises)
        lines.extend(promise_line(ref) for ref in graph.nodes if ref in promises)
    if unlinked := status.keys() - shown:
        lines += ["", "## Promises without a story"]
        lines.extend(promise_line(promise) for promise in sorted(unlinked))
    if detailed:
        lines += ["", "## Spec details"]
        lines.extend(f"- {_details(node)}" for node in graph.nodes.values()
                     if node["kind"] not in {"dream", "story", "promise"})
    if since is not None:
        changes = Delta(spec.snapshot(since).graph, graph).describe()
        lines += ["", f"## Changes since revision {since}"]
        lines += [f"- {change}" for change in changes] or ["No spec changes."]
    return "\n".join(lines)


def changed_promises(prior, current, *, detailed=False):
    for ref in sorted(Delta(prior, current).nodes, key=lambda ref: (ref in prior.nodes, ref)):
        old, new = prior.nodes.get(ref), current.nodes.get(ref)
        if (new or old)["kind"] == "story":
            if old and new and old["story"] == new["story"]:
                continue
            field = "story"
        elif (new or old)["kind"] == "promise":
            field = "result"
        else:
            continue
        verb = "Added" if old is None else "Removed" if new is None else "Updated"
        yield f"- {verb} · " + (_details(new or old) if detailed else (new or old)[field])
        if old and new:
            if detailed:
                yield f"  - Previously {_details(old)}"
            elif field == "result" and new["not_met_if"] != old["not_met_if"]:
                yield f"  - Not met if {new['not_met_if']}"


def promise_sections(promises, *, kept=False):
    headings = {"added": "New outcomes", "changed": "Changed outcomes", "retired": "Retired outcomes"}
    if kept:
        headings["kept"] = "What must still work"
    for kind, heading in headings.items():
        if nodes := promises.get(kind):
            yield from ("", f"### {heading}", *(f"- {ref} · {node['result']}" for ref, node in nodes.items()))


def b_changes(before, after, prior, current):
    changes = [f"- Your request · {node['words']}" for ref, node in after.graph.nodes.items()
               if node["kind"] == "dream" and ref not in before.graph.nodes]
    changes.extend(changed_promises(before.graph, after.graph))
    changes.extend(f"- Updated choice · {node['decision']}" for ref, node in after.graph.nodes.items()
                   if node.get("owner_choice") is True and node != before.graph.nodes.get(ref))
    labels = {"build_order": "Build order", "build_work": "Development work",
              "access": "Access needs", "link_observables": "Role observations"}
    changes.extend(f"- {label} updated." for field, label in labels.items()
                   if prior.get(field, []) != current.get(field, []))
    for plan, other, graph, action, issue in (
        (prior, current, before.graph, "No longer required", "Previously unmatched"),
        (current, prior, after.graph, "Now required", "Unmatched"),
    ):
        for ref in sorted(set(plan.get("required_proof", ())) - set(other.get("required_proof", ()))):
            changes.append(f"- Evidence · {action} · {graph.nodes[ref]['result']}")
        unmatched = set(plan.get("required_proof_unresolved", ()))
        for ref in sorted(unmatched.difference(other.get("required_proof_unresolved", ()))):
            changes.append(f"- Evidence · {issue} target · {ref}")
    return "\n".join(changes) or "No changes to promises, build order, access or evidence."


def b_summary(graph, plan, groups, picked, *, changes=""):
    order = plan["build_order"]
    results = {ref: node for ref, node in graph.nodes.items() if node["kind"] == "promise"}
    promises = []
    for story, _, children in (*_stories(graph), ("Promises without a story", [], results.keys())):
        if refs := children & results.keys():
            headings = sorted(results.pop(ref)["result"] for ref in refs)
            promises += ["", f"#### {story.split('. ', 1)[0]}", *(f"- {line}" for line in headings)]
    selected = set(demonstrations(plan, groups, picked))
    demos = [f"- Delivery {i} · {item.get('demo') or delivery_name(item)}"
             for i, item in enumerate(order, 1) if f"delivery-{i}" in selected]
    defaults = [f"- {node['decision']} — {node['words']}" for node in graph.nodes.values()
                if node.get("owner_choice") is False]
    gaps = review_issues(graph)
    access = []
    for ref, row in access_fields(plan).items():
        text = f"- {ref}: {row['need']} — "
        if row.get("deferred"):
            text += "Field check after delivery"
            if row["supplier"]:
                text += f". Requires {row['supplier']}"
        else:
            text += row["supplier"].strip() or "Can't test here"
        if stand_in := row.get("stand_in"):
            text += f". Local check: {stand_in}"
        access.append(text)
    observations = []
    surfaces = {"state": "API or state", "screen": "Role's screen", "owner": "Owner field check",
                "not_applicable": "Does not apply"}
    for key, row in plan.get("link_observables", {}).items():
        if label := observation_label(graph, key):
            procedure = f" {row['procedure']}" if row["procedure"] else ""
            observations.append(f"- {label} · {surfaces[row['surface']]} — {row['observable']}{procedure}")
    required = [graph.nodes[ref]["result"] for ref in plan.get("required_proof", ()) if ref in graph.nodes]
    evidence = [f"- {line}" for line in required]
    for ref in plan.get("required_proof_unresolved", ()):
        evidence.append(f"- Unmatched proof target · {ref} — not covered. Ask for a correction.")
    return "\n".join(["### Promises", *promises,
                      "", "### Evidence required before recommending acceptance",
                      *(evidence or ["None selected."]),
                      *(["", "### Build order issues", *(f"- {issue}" for issue in plan["delivery_issues"])]
                        if plan.get("delivery_issues") else []),
                      "", "### Build order",
                      *(f"{i}. {delivery_name(item)}" for i, item in enumerate(order, 1)),
                      *(["", "### Development work", *(f"- {row}" for row in plan["build_work"])]
                        if plan.get("build_work") else []),
                      "", "### Demonstrations", *(demos or ["None selected."]),
                      "", "### Local proof", *(f"- {_details(n)}" for n in graph.nodes.values() if n["kind"] == "check"),
                      *(["", "### What each role will check", *observations] if observations else []),
                      "", "### Access needs", *(access or ["None identified."]),
                      "", "### Assumptions", *(defaults or ["None."]),
                      *(["", "### Changes since the last offer", changes] if changes else []),
                      *(["", "### Trace gaps", *(f"- {gap}" for gap in gaps)] if gaps else [])])


def observation_label(graph, key):
    promise, scenario, role = key.split("/")
    if {promise, scenario, role} <= graph.nodes.keys():
        person, flow = graph.nodes[role], graph.nodes[scenario]
        return f"{person.get('name') or person['role']} · {flow.get('title') or flow['scenario']}"


def render_prompt(spec: SpecStore, *, revision: int | None = None, node: str | None = None,
                  commit: str | None = None) -> str:
    snapshot = spec.snapshot(revision)
    graph = snapshot.graph if node is None else spec.read_slice(node, snapshot.revision)[1]
    status = promise_status(spec, snapshot.revision, commit)
    # List words first, with stable references and each link rendered only once.
    lines = [f"Revision {snapshot.revision} ({'accepted' if snapshot.accepted else 'proposed'})"]
    for ref, body in sorted(graph.nodes.items(), key=lambda pair: pair[1]["kind"] != "dream"):
        state = f" [{status[ref]}]" if ref in status else ""
        lines.append(f"{ref}{state} {encode(body)}")
    lines.extend(f"{source} -> {target}" for source, target in graph.links)
    return "\n".join(lines)


def planning_facts(graph, kickoff):
    """Render durable story handles and call-local context. The corresponding IDs never leave the store."""
    prefixes = {"person": "p", "story": "s", "dream": "reply-", "promise": "v",
                "design": "d", "interface": "i", "check": "c", "walk": "w"}
    counts, aliases, replies, proposal, locked = {}, {}, [], [], []
    for ref, node in graph.nodes.items():
        prefix = "locked-" if "owner_choice" in node else prefixes[node["kind"]]
        if node.get("words") == kickoff and prefix == "reply-":
            aliases[ref] = "brief"
            continue
        if prefix == "s":
            handle = graph.story_keys[ref]
        else:
            counts[prefix] = counts.get(prefix, 0) + 1
            handle = f"{prefix}{counts[prefix]}"
        aliases[ref] = handle
        if prefix == "reply-":
            replies.append(f"{handle}\n{node['words']}")
        else:
            (locked if prefix == "locked-" else proposal).append(f"[{handle}] {encode(node)}")
    children = {}
    for source, target in graph.links:
        children.setdefault(aliases[source], []).append(aliases[target])
    proposal.extend(f"{source} → {', '.join(targets)}" for source, targets in children.items())
    if locked:
        proposal.extend(["Locked choices already in the plan", *locked])
    refs = {label: ref for ref, label in aliases.items()}
    return "\n".join(proposal) or "New product.", "\n\n".join(replies), refs


def planning_view(graph):
    lines = []
    for story, roles, children in _stories(graph):
        lines += [f"### {story}", *roles]
        lines.extend(f"- {_details(node)}" for ref, node in graph.nodes.items()
                     if ref in children and node["kind"] != "design")
    designs = [f"- {node['decision']} — {node['reason']}" for node in graph.nodes.values()
               if node["kind"] == "design" and node.get("owner_choice") is not False]
    if designs:
        lines += ["", "### Design choices", *designs]
    return "\n".join(lines)


def _stories(graph):
    for ref, story in graph.nodes.items():
        if story["kind"] == "story":
            roles = [graph.nodes[source]["role"] for source, target in graph.links
                     if target == ref and graph.nodes[source]["kind"] == "person"]
            direct = {target for source, target in graph.links if source == ref}
            yield story["story"], [" · ".join(roles)] if roles else [], (graph.follow(ref) - {ref}) | direct


def _details(node):
    fields = NODE_BODIES[node["kind"]]["properties"]
    details = " · ".join(f"{field.replace('_', ' ').capitalize()} — {value}"
                         for field in fields if (value := node[field]).strip())
    return f"**{node['kind'].capitalize()}** · {details}"
