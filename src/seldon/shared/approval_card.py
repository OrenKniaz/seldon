"""C8/C29: the decision shared by the inline card and its chat transcript."""

from seldon.lead2.common.views import reviewed_plan
from seldon.lead2.store import SpecStore
from seldon.lead2.store.contracts import TIMING
from seldon.lead2.store.graph import review_issues

from .owner_card_text import clean, titled


def _features(mapped, nodes, before, warnings):
    large = len(mapped["stories"]) > 10
    for area in mapped["tree"]:
        for part in area["parts"]:
            rows = [c for c in part["children"] if c["kind"] == "story"]
            if large and rows:
                yield dict(label=part["label"], count=len(rows))
            for row in rows:
                ref = row["id"]
                change = ""
                if before is not None and nodes[ref] != before.get(ref):
                    change = "changed" if ref in before else "new"
                if row["scope"] and large and not change:
                    warnings.append(f"{row['scope']} · {row['label']}")
                if not large or change:
                    yield dict(id=ref, label=row["label"], change=change, scope=row["scope"])


def _changes(before, nodes):
    for ref, old in before.items():
        new = nodes.get(ref)
        if old == new:
            continue
        if old["kind"] == "story" and not new:
            yield "Removed · " + (old.get("title") or old["story"])
        if old["kind"] == "promise" or old.get("owner_choice"):
            field = "result" if old["kind"] == "promise" else "decision"
            if not new:
                yield "Removed · " + old[field]
            else:
                if old.get("timing") != new.get("timing"):
                    yield TIMING[new.get("timing", "resume")] + " · " + new[field]
                for key in (field, "not_met_if", "action", "words"):
                    if old.get(key) != new.get(key) and new.get(key):
                        yield "Changed · " + new[key]
                        break


def summary(store, request, item, mapped, turn):
    subject, ask = item["subject"], item["ask"]
    spec = SpecStore(store, readonly=True)
    revision = subject["lead2_revision"]
    graph = spec.snapshot(revision).graph
    nodes = graph.nodes
    prior = next((row["subject"] for ref, _, row in reversed(store.records("decision_request"))
                  if int(ref[1:]) < int(request[1:]) and row["gate"] in {"A", "B"}), None)
    before = spec.snapshot(prior["lead2_revision"]).graph.nodes if prior else None
    warnings = list(_changes(before or {}, nodes))
    out = [r["label"] for r in mapped["outOfScope"]]
    out.extend(t["label"] for t in mapped["tiles"] if t["scope"] in {"out", "later"})
    for idea in mapped["ideas"]:
        if idea["status"] == "accepted" and idea.get("cost"):
            warnings.append(idea["title"] + " · " + idea["cost"])
    if turn:
        scope = turn
        checks = turn["quality"]
        out.extend(turn["deferred"])
        warnings.extend(turn["open"])
        for row in mapped["changes"]:
            if row["kind"] == "tiles" and row["change"] in {"changed", "dropped"}:
                warnings.append(row["change"].capitalize() + " · " + row["label"])
        if effect := turn.get("noteEffect"):
            warnings.append(effect["why"])
        if not turn["readiness"] or not turn["readiness"]["ready"]:
            warnings.append(turn["outstanding"][-1])
        for move in turn["moves"]:
            if move["kind"] in {"challenge", "propose"}:
                warnings.append(" · ".join(filter(None, (move["text"], move["cost"]))))
    else:
        scope = reviewed_plan(store, subject)
        warnings.extend(scope.get("open", []))
        warnings.extend(scope.get("delivery_issues", []))
        for ref, (why, start) in scope.get("first", {}).items():
            if ref not in scope["build_order"][0]["stories"]:
                label = nodes[ref].get("title") or nodes[ref]["story"]
                warnings.append(f"You asked for {label} first · {why} {start}")
        for row in scope.get("prices", {}).values():
            if row["estimated"]:
                warnings.append("Estimate · " + row["text"])
        for row in scope.get("access", []):
            label = "After delivery" if row.get("deferred") else "Access"
            warnings.append(" · ".join(filter(None, (label, row.get("supplier"), row["need"]))))
        for reason in scope.get("investigations", {}).values():
            warnings.append("Investigation only · " + reason)
        gaps = review_issues(graph, planner=False)
        if gaps:
            warnings.append(f"{len(gaps)} gaps in the plan’s checks and links. See the full plan.")
        checks = [w["demo"] for w in scope["build_order"] if w.get("demo")]
        if not checks:
            checks = [n.get("owner_try") or n["action"] for n in nodes.values() if n["kind"] == "check"]
    surfaces = mapped["surfaces"]
    lead = turn["ambition"] if turn else scope["build_order"][0]["outcome"]
    if len(surfaces) == 1:
        lead = surfaces[0]["outcome"] or lead
    elif scope.get("inScope"):
        lead = scope["inScope"][0]
    rows = list(_features(mapped, nodes, before, warnings))
    data = dict(title="Did I understand you?" if turn else "Shall I build this?",
                revision=revision, summary=lead, features=rows, risks=list(dict.fromkeys(warnings)),
                excluded=list(dict.fromkeys(out)), checks=checks, more=ask.get("moreQuestions", 0))
    return titled(clean(data, store), store, revision)


def describe(card):
    brief = card["approval"]
    lines = [brief["title"], brief["summary"], f"Revision {brief['revision']} · {card['request']}"]
    if brief["features"]:
        lines.append("You will be able to")
        for row in brief["features"]:
            tag = str(row["count"]) if "count" in row else row["change"]
            label = row.get("chat", row["label"])
            lines.append("- " + " · ".join(filter(None, [label, tag, row.get("scope")])))
    notices = card.get("notices", [])
    lines.extend(brief["risks"])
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
