"""C8/C29: the decision shared by the inline card and its chat transcript."""

import re

from seldon.lead2.common.views import feature_order, reviewed_plan, sentence
from seldon.lead2.planning.align_turn import approval_label
from seldon.lead2.store import SpecStore
from seldon.lead2.store.contracts import TIMING
from seldon.lead2.store.graph import PROOF

from .owner_card_text import clean, titled


def _access(row):
    supplier = row.get("supplier", "")
    text = " · ".join(filter(None, (supplier, row["need"])))
    summary = row.get("owner_line") or sentence(text)
    if row.get("deferred"):
        summary = "After delivery · " + summary
    return dict(summary=summary, text=text)


def _agreed_changes(store, spec, start, revision, graph):
    # The scope decision carries the planner’s explanation and the exact feature handles.
    by_key = {key: ref for ref, key in graph.story_keys.items()}
    changes = {}
    for version in range(start + 1, revision + 1):
        if approval := spec.decision("scope", version):
            item = store.read(store.read(approval)["request"])
            subject = item["subject"]
            source = subject.get("plan_answer") or subject.get("review")
            if source:
                for row in store.read(source)["answer"].get("scope_changes", []):
                    for key in row["refs"]:
                        if ref := by_key.get(key.lstrip("$")):
                            changes[ref] = row["sentence"]
    return changes


def _changes(before, graph, agreed, filling, warnings):
    changed = set()
    parents = {}
    for source, target in graph.links:
        if graph.nodes[source]["kind"] == "story":
            parents.setdefault(target, []).append(source)
    for ref, old in before.nodes.items():
        new = graph.nodes.get(ref)
        if old == new:
            continue
        if old["kind"] == "story":
            label = old.get("title") or old["story"]
            if not new:
                warnings.append("Removed · " + label)
            elif (label != (new.get("title") or new["story"]) or
                  not filling and old["story"] != new["story"]):
                changed.add(ref)
            continue
        if old["kind"] != "promise" and not old.get("owner_choice"):
            continue
        field = "result" if old["kind"] == "promise" else "decision"
        if not new:
            warnings.append("Removed · " + old[field])
            continue
        if old.get("timing") != new.get("timing"):
            warnings.append(TIMING[new.get("timing", "resume")] + " · " + sentence(new[field]))
        for key in (field, "not_met_if", "action", "words"):
            if old.get(key) == new.get(key) or not new.get(key):
                continue
            if ref not in parents:
                warnings.append(sentence(new[key]))
            for story in parents.get(ref, []):
                changed.add(story)
                if story not in agreed:
                    sentences = re.split(r"(?<=[.!?])\s+", new[key].strip())
                    agreed[story] = next((s for s in sentences if s not in old.get(key, "")), sentences[0])
            break
    for ref, text in agreed.items():
        if text and ref in changed:
            node = graph.nodes[ref]
            warnings.append((node.get("title") or node["story"]) + " · " + text)
    return changed


def _features(mapped, before, changed, warnings):
    large = len(mapped["stories"]) > 10
    for area in mapped["tree"]:
        for part in area["parts"]:
            rows = [c for c in part["children"] if c["kind"] == "story"]
            if large and rows:
                label = part["label"] if any(part["id"]) else "Other features"
                yield dict(label=label, count=len(rows))
            for row in rows:
                ref = row["id"]
                change = "changed" if ref in changed else ""
                if before is not None and ref not in before.nodes:
                    change = "new"
                if row["scope"] and large and not change:
                    warnings.append(f"{row['scope']} · {row['label']}")
                if not large or change:
                    yield dict(id=ref, label=row["label"], change=change, scope=row["scope"])


def summary(store, request, item, mapped, turn):
    subject, ask = item["subject"], item["ask"]
    spec = SpecStore(store, readonly=True)
    revision = subject["lead2_revision"]
    graph = spec.snapshot(revision).graph
    nodes = graph.nodes
    prior = next((row for ref, _, row in reversed(store.records("decision_request"))
                  if int(ref[1:]) < int(request[1:]) and row["gate"] in {"A", "B"}), None)
    before, changed, warnings, access = None, set(), [], []
    scope = turn or reviewed_plan(store, subject)
    if prior:
        start = prior["subject"]["lead2_revision"]
        before = spec.snapshot(start).graph
        filling = item["gate"] == "B" and prior["gate"] == "A"
        updates = scope.get("updates", {})
        warnings.extend(updates)
        agreed = {ref: "" for refs in updates.values() for ref in refs}
        if not filling and not updates:
            agreed = _agreed_changes(store, spec, start, revision, graph)
        changed = _changes(before, graph, agreed, filling, warnings)
    out = [r["label"] for r in mapped["outOfScope"]]
    out.extend(t["label"] for t in mapped["tiles"] if t["scope"] in {"out", "later"})
    if turn:
        checks = turn["quality"]
        out.extend(turn["deferred"])
        warnings.extend(turn["ownerItems"])
        for row in mapped["changes"]:
            if row["kind"] == "stories" and row["change"] == "changed":
                if row["before"]["scope"] != mapped["stories"][row["id"]]["scope"]:
                    changed.add(row["id"])
            if row["kind"] == "tiles" and row["change"] == "dropped":
                warnings.append("Removed · " + row["label"])
        for move in turn["moves"]:
            if move["kind"] in {"answer", "challenge"}:
                warnings.append(move["text"])
    else:
        warnings.extend(scope.get("open", []))
        warnings.extend(scope.get("delivery_issues", []))
        for ref, (why, start) in scope.get("first", {}).items():
            if ref not in scope["build_order"][0]["stories"]:
                label = nodes[ref].get("title") or nodes[ref]["story"]
                warnings.append(f"You asked for {label} first · {why} {start}")
        for row in scope.get("prices", {}).values():
            if row["estimated"]:
                warnings.append("Estimate · " + row["text"])
        access = [_access(row) for row in scope.get("access", [])]
        for reason in scope.get("investigations", {}).values():
            warnings.append("Investigation only · " + reason)
        outcomes = {source for source, target in graph.links if nodes[target]["kind"] == "promise"}
        missing = len(mapped["stories"].keys() - outcomes)
        if missing:
            count = "One feature has" if missing == 1 else f"{missing} features have"
            warnings.append(f"{count} no result to check yet.")
        promises = [ref for ref, node in nodes.items() if node["kind"] == "promise"]
        if any(not any(nodes[c]["kind"] == "check" for c in graph.follow(ref, PROOF)) for ref in promises):
            warnings.append("Some promised results still have no test.")
        checks = [w["demo"] for w in scope["build_order"] if w.get("demo")]
        if not checks:
            checks = [n.get("owner_try") or n["action"] for n in nodes.values() if n["kind"] == "check"]
    surfaces = mapped["surfaces"]
    lead = turn["ambition"] if turn else scope["build_order"][0]["outcome"]
    if len(surfaces) == 1:
        lead = surfaces[0]["outcome"] or lead
    elif scope.get("inScope"):
        lead = scope["inScope"][0]
    rows = list(_features(mapped, before, changed, warnings))
    if not turn and len(mapped["stories"]) <= 10:
        order = {ref: i for i, ref in enumerate(feature_order(store, subject, scope))}
        rows.sort(key=lambda row: order.get(row["id"], len(order)))
    data = dict(title="Did I understand you?" if turn else "Shall I build this?",
                revision=revision, summary=lead, features=rows, risks=list(dict.fromkeys(warnings)),
                excluded=list(dict.fromkeys(out)), checks=checks, more=ask.get("moreQuestions", 0),
                access=access, later=scope.get("later_ideas", []))
    if turn:
        data["yes"] = approval_label(turn["ownerItems"])
    return titled(clean(data, store), store, revision)


def describe(card):
    brief = card["approval"]
    lines = [brief["title"], brief["summary"]]
    if brief["features"]:
        lines.append("You will be able to")
        for row in brief["features"]:
            tag = str(row["count"]) if "count" in row else row["change"]
            label = row.get("chat", row["label"])
            lines.append("- " + " · ".join(filter(None, [label, tag, row.get("scope")])))
    notices = card.get("notices", [])
    if notes := brief.get("notes"):
        lines.append(notes["heading"])
        for row in notes["rows"]:
            lines.extend([row["words"], row["result"]])
    if later := brief.get("later"):
        lines.extend(["Later ideas", *later])
    lines.extend(brief["risks"])
    for row in brief["access"]:
        lines.append(row["summary"] + " · Ask for details")
    lines.extend(notices[:-1] if card.get("storyState") else notices)
    groups = {g["id"]: g for g in card["groups"]}

    def options(group):
        for o in group["options"]:
            label = o["code"] + (" + words" if o.get("note") else "") + " " + o["label"]
            if o["id"] == group["recommended"]:
                label += " — " + o["means"]
            yield label

    if "acceptance" in groups:
        lines.extend([groups["acceptance"]["question"], *options(groups["acceptance"])])
    optional = [g for key, g in groups.items() if key.startswith("day:")]
    if optional:
        lines.append("Optional questions · My pick comes first")
    for g in optional:
        lines.extend([g["question"], " · ".join(options(g))])
    if brief["more"]:
        lines.append(f"+{brief['more']} more on the Map page")
    if card.get("storyState") in {"drawing", "failed"}:
        lines.append(notices[-1])
    lines.append("Reply in chat with a code or your own words.")
    lines.append(" · ".join(brief["actions"]))
    lines.extend(["What I left out · Ask for details", "How I will check it · Ask for details",
                  "Everything in this plan · Open Map or ask for the full plan."])
    if any("chat" in row for row in brief["features"]):
        lines.append(card["priorityGuide"][0])
    return "\n".join(lines)
