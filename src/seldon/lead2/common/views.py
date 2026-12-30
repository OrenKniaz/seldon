"""C9/C19: person-facing and planner-facing views of the same spec."""

from seldon.shared.store import encode
from seldon.lead2.store.contracts import NODE_BODIES, TIMING
from .delivery_plan import ACCEPTANCE, delivery_name, demonstrations, wave_label, wave_number
from seldon.lead2.store.evidence import promise_status
from .field_access import access_fields
from seldon.lead2.store.graph import Delta, review_issues
from seldon.lead2.store import SpecStore

SPEC_COMPARISON = "Changed since you accepted"
_OLD_REVIEW_LIMIT = "The reviewer couldn’t finish checking the plan against your request."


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
        state = TIMING.get(node.get("timing"), status[ref])
        return f"- **{node['action']}** — {node['result']} ({state}){detail}"

    for story, roles, children in _stories(graph):
        lines += ["", f"## {story}", *roles]
        promises = children & status.keys()
        shown.update(promises)
        lines.extend(promise_line(ref) for ref in graph.nodes if ref in promises)
    if unlinked := status.keys() - shown:
        lines += ["", "## Promises without a feature"]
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


def replacement_line(node):
    return node["result"] + " → replaced by " + " · ".join(node["successors"].values())


def promise_notices(changes):
    yield from (replacement_line(n) for n in changes.get("replaced", {}).values())
    for node in changes.get("retired", {}).values():
        yield f"Retired · {node['result']}"


def change_rows(prior, current, *, complete=False):
    delta = Delta(prior, current)
    for _, row in _changes(delta, complete=complete):
        yield row
    if complete and delta.links:
        links = [text for _, text in delta.link_rows()]
        yield dict(title="Links", summary=links[0] if len(links) == 1 else f"{len(links)} changes",
                   text="\n".join(links))


def _changes(delta, *, complete=False):
    prior, current = delta.before, delta.after
    fields = {"story": "story", "promise": "result", "check": "expected", "walk": "interruption"}
    replacements = delta.promises()["replaced"]
    for ref in sorted(delta.nodes, key=lambda ref: (ref in prior.nodes, ref)):
        if ref in replacements:
            line = replacement_line(replacements[ref])
            yield ref, dict(title="Reissued", summary=line, text=line)
            continue
        old, new = prior.nodes.get(ref), current.nodes.get(ref)
        node = new or old
        field = fields.get(node["kind"])
        if not complete and (not field or field == "story" and old and new and old[field] == new[field]):
            continue
        verb = "Added" if old is None else "Removed" if new is None else "Updated"
        title = node.get("title") or node.get("action") or node.get("scenario") or "Feature"
        if old and new and old.get("timing") != new.get("timing"):
            verb = TIMING[new.get("timing", "resume")]
        previous = f"\nPreviously {_details(old)}" if old and new else ""
        text = _details(node) + previous
        if complete and old and new:
            for key in ("wave", "priority", "surface", "title", "name", "evidence"):
                if old.get(key) != new.get(key):
                    text += f" · {key.capitalize()} {old.get(key, '—')} → {new.get(key, '—')}"
        yield ref, dict(title=f"{verb} · {title if field else node['kind']}", summary=node.get(field, text),
                        text=text)


def scope_review(prior, current, changes, references):
    """Bind the planner's sentences to this proposal. Code owns every row and every removal."""
    delta = Delta(prior, current)
    touched = delta.nodes | {ref for link in delta.links for ref in link}
    covered, notices, rows = set(), [], []
    for change in changes or ():
        labels = (label.strip().lstrip("$") for label in change["refs"])
        refs = {references.get(label, label) for label in labels} & touched
        if refs and (sentence := change["sentence"].strip()):
            notices.append(sentence)
            covered.update(refs)
    other, obligations = 0, []
    for ref, row in _changes(delta, complete=True):
        rows.append(f"- {row['title']} · {row['text']}")
        if ref not in current.nodes:
            notices.append(row["summary"] if ref in current.replacements else
                           "Retired · " + (row["summary"] or row["text"]))
        elif ref not in covered:
            other += 1
            if not covered and current.nodes[ref]["kind"] in {"promise", "story"}:
                obligations.append(f"{row['title']} · {row['summary']}")
    if delta.links:
        rows.extend(("", "### Links"))
    for link, text in delta.link_rows():
        rows.append("- " + text)
        if link not in current.links and all(ref in current.nodes for ref in link):
            notices.append(text)
    noun = "change" if other == 1 else "changes"
    if other:
        qualifier = "other " if notices else ""
        notices.append(f"{other} {qualifier}{noun} to review")
        notices.extend(obligations)
    return dict(proposal="\n".join(rows), details={"notices": list(dict.fromkeys(notices))},
                summarized=covered)


def changed_promises(prior, current, *, detailed=False):
    rows = list(change_rows(prior, current))
    if not rows:
        yield from Delta(prior, current).describe(references=False)
    for row in rows:
        yield f"- {row['title']} · " + row["text" if detailed else "summary"]


def promise_sections(promises, *, kept=False):
    if replaced := promises.get("replaced"):
        yield from ("", "### Reissued outcomes", *(f"- {replacement_line(n)}" for n in replaced.values()))
    headings = {"added": "New outcomes", "changed": "Changed outcomes", "retired": "Retired outcomes"}
    if kept:
        headings["kept"] = "What must still work"
    for kind, heading in headings.items():
        if nodes := promises.get(kind):
            yield from ("", f"### {heading}")
            for ref, node in nodes.items():
                label = TIMING.get(node.get("timing"), "")
                yield f"- {ref} · {node['result']}" + (f" · {label}" if label else "")


def b_changes(before, after, prior, current):
    yield from change_rows(before, after)
    for ref, node in after.nodes.items():
        if node.get("owner_choice") and node != before.nodes.get(ref):
            yield dict(title="Updated choice", summary=node["decision"], text=_details(node))
    labels = {"build_order": "Build order", "build_work": "Development work",
              "access": "Access needs", "investigations": "Investigation terms"}
    for field, label in labels.items():
        if prior.get(field) != current.get(field):
            yield dict(title=label, summary="Updated", text="See the revised proposal.")


def scope_text(vision):
    sections = (("inScope", "What we build"), ("uses", "What you'll do with it (outside this plan)"))
    return "\n".join(f"### {title}\n" + "\n".join(f"- {line}" for line in (vision.get(key) or ["None yet."]))
                     for key, title in sections)


def reviewed_plan(store, subject):
    plan = store.read(subject["plan"])
    if _OLD_REVIEW_LIMIT in plan.get("open", ()) and (review := subject.get("review")):
        # Older offers replaced every local limit with the same review failure.
        answer = store.read(review)["answer"]
        reasons = {row["id"]: row["reason"] for row in answer.get("cannot_complete", ())}
        if issue := answer.get("unresolved_issue"):
            reasons[answer.get("finding_id")] = issue
        points = (reasons.get(row["id"], row["reason"]) if row["reason"] == _OLD_REVIEW_LIMIT
                  else row["reason"] for _, _, row in store.records("lead2_planning_note")
                  if row["review"] == review)
        plan = dict(plan, open=list(dict.fromkeys(points)) or plan["open"])
    return plan


def decision_view(store, item):
    """Read the requested revision, never the live head. Keep the complete offer for Details."""
    subject, ask = item["subject"], item["ask"]
    spec = SpecStore(store, readonly=True)
    snapshot = spec.snapshot(subject["lead2_revision"])
    graph = snapshot.graph
    if item["gate"] == "B":
        plan = reviewed_plan(store, subject)
        picked = {row["group"]: row for row in ask["retained"]}
        return b_summary(graph, plan, ask["groups"], picked, brief=True)
    before = spec.snapshot(snapshot.parent).graph
    delta = Delta(before, graph)
    lines = []
    for ref, row in _changes(delta, complete=True):
        old, node = before.nodes.get(ref), graph.nodes.get(ref)
        if not node:
            continue  # Retirements and replacements are always in notices.
        if node["kind"] == "promise":
            lines.append(f"- {row['title']} · " + row["text" if old else "summary"])
        elif node["kind"] == "story":
            changes = [f"{key.capitalize()} {old.get(key, '—')} → {node.get(key, '—')}"
                       for key in ("priority", "wave") if old and old.get(key) != node.get(key)]
            lines.append(" · ".join([f"- {row['title']}", row["summary"], *changes]))
        elif node.get("owner_choice"):
            lines.append("- " + node["decision"])
        elif node.get("owner_try"):
            lines.append("- For you to try · " + node["owner_try"])
    if subject.get("change"):
        kept = delta.promises()["kept"]
        if kept:
            lines.extend(["### What must still work", *("- " + n["result"] for n in kept.values())])
    return "\n".join(lines)


def b_summary(graph, plan, groups, picked, *, brief=False):
    order = plan["build_order"]
    results = {ref: node for ref, node in graph.nodes.items() if node["kind"] == "promise"}
    promises = []
    for story, _, children in (*_stories(graph), ("Promises without a feature", [], results.keys())):
        if refs := children & results.keys():
            if not brief:
                promises += ["", f"#### {story}"]
            for ref in sorted(refs):
                node = results.pop(ref)
                reason = plan.get("investigations", {}).get(ref)
                rule = f"Investigation · a negative finding is allowed · {reason}" if reason else "Must work"
                if brief:
                    timing = TIMING.get(node.get("timing"), "")
                    parts = ["- " + node["result"], timing, reason and rule]
                    promises.append(" · ".join(filter(None, parts)))
                    continue
                promises.append(f"- **{node['action']}** → {node['result']} · {rule}. "
                                f"Fail if {node['not_met_if']}")
    selected = set(demonstrations(plan, groups, picked))
    demos = [f"- Wave {wave_number(i, item)} · {item.get('demo') or delivery_name(item)}"
             for i, item in enumerate(order, 1) if f"delivery-{i}" in selected]
    choices = list(plan.get("choices", []))
    defaults, access = [], []
    for node in graph.nodes.values():
        if "owner_choice" in node:
            (choices if node["owner_choice"] else defaults).append(f"{node['decision']} — {node['words']}")
    for ref, row in access_fields(plan).items():
        when = "Field check after delivery" if row.get("deferred") else "Needed for this check"
        supplier = row["supplier"].strip() or "Supplier undecided"
        local = row.get("stand_in") or "No local substitute"
        access.append(f"- {ref}: {row['need']} — {when} · {supplier}. Local only: {local}")
    gaps = review_issues(graph, planner=False)
    issues = [f"- {issue}" for issue in plan.get("delivery_issues", [])]
    if brief:
        sections = [("What you get", promises), ("Demonstrations", demos),
                    ("Still open", [*issues, *plan.get("open", [])]), ("Access needs", access),
                    ("Your choices", choices), ("Trace gaps", gaps)]
        return "\n".join(line for title, rows in sections if rows for line in (f"### {title}", *rows))
    checks = [f"- {_details(n)}" for n in graph.nodes.values() if n["kind"] == "check"]
    stages = []
    for i, row in enumerate(order, 1):
        stages.append(f"- {wave_label(i, row)}")
        needs = [graph.nodes[ref]["story"] for ref in row.get("after", ()) if ref in graph.story_keys
                 and ref in graph.nodes]
        if needs:
            stages.append("   Needs · " + ", ".join(needs))
        if row.get("access"):
            stages.append("   External checks · " + ", ".join(row["access"]))
    return "\n".join(["### Promises", ACCEPTANCE, *promises,
                      *(["", "### Build order issues", *issues] if issues else []),
                      "", "### Build order", *stages,
                      *(["", "### Development work", *(f"- {row}" for row in plan["build_work"])]
                        if plan.get("build_work") else []),
                      "", "### Demonstrations", *(demos or ["None selected."]),
                      *(["", "### Still open", *(f"- {line}" for line in plan["open"])]
                        if plan.get("open") else []),
                      "", "### Checks", *(checks or ["None planned."]),
                      "", "### Access needs", *(access or ["None identified."]),
                      *(["", "### Your choices", *(f"- {line}" for line in choices)] if choices else []),
                      "", "### Assumptions", *(defaults or ["None."]),
                      *(["", "### Trace gaps", *(f"- {gap}" for gap in gaps)] if gaps else [])]).strip()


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
    """Bind handles to node identity, independent of ordering, edits and retirement."""
    from base64 import urlsafe_b64encode

    prefixes = {"person": "p", "story": "s", "dream": "reply-", "promise": "v",
                "design": "d", "interface": "i", "check": "c", "walk": "w"}
    aliases, replies, proposal, locked = {}, [], [], []
    for ref, node in graph.nodes.items():
        prefix = "locked-" if "owner_choice" in node else prefixes[node["kind"]]
        if node.get("words") == kickoff and prefix == "reply-":
            aliases[ref] = "brief"
            continue
        handle = (graph.story_keys[ref] if prefix == "s" else
                  prefix + urlsafe_b64encode(bytes.fromhex(ref)).decode().rstrip("="))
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


def _details(node, *, local=False):
    if node["kind"] == "story":
        return f"Feature · {node['story']}"
    fields = NODE_BODIES[node["kind"]]["properties"]
    details = " · ".join(f"{field.replace('_', ' ').capitalize()} — {value}"
                         for field in fields if (value := node[field]).strip())
    if not local and (step := node.get("owner_try")):
        details += f" · Try at the demonstration — {step}"
    return f"{node['kind'].capitalize()} · {details}"
