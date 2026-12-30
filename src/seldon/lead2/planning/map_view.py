"""C6/C20/C29: resolve story-map references once and project the selected revision."""

from collections import defaultdict

from seldon.lead2.common.delivery_plan import wave_number
from . import align_questions


def bind(current, answer, refs, graph, idea_ids, source):
    nodes = graph.nodes
    mapped = current["map"]
    decisions = align_questions.decisions(current)
    roles = {r["id"] for r in mapped["roles"]}
    moments = {r["id"] for r in mapped["moments"]}

    def resolve(label):
        key = label.strip().lstrip("$")
        return refs.get(key, key)

    reflected = {key for move in current["moves"] if move["kind"] == "reflect" for key in move["focus"]}
    placements = {row["tile"].strip().lstrip("$"): row for row in answer["placements"]}
    # A proposal may place the exact named step without a separate reflection.
    proposed = {key for move in current["moves"] if move["kind"] == "propose" for key in move["focus"]}
    for step in current.get("named", []):
        if step["kind"] == "step" and step["id"] in proposed and step["id"] in placements:
            step["targets"] = list(dict.fromkeys([*step.get("targets", []), step["id"]]))
    for tile in mapped["tiles"]:
        if row := placements.get(tile["id"]):
            stories = [key for label in row["stories"] if nodes.get(key := resolve(label), {}).get("kind") == "story"]
            if not stories and row["scope"] in {"in", "later"}:
                stories = [ref for ref in tile.get("stories", []) if ref in nodes]
            receipt = decisions.get(row["decision"].strip(), (None, {}))[1].get("receipt")
            confidence = row["confidence"]
            if confidence == "decided" and not receipt:
                confidence = "unresolved"
            tile.update(stories=list(dict.fromkeys(stories)), scope=row["scope"], feature=row["feature"],
                        confidence=confidence, why=row["why"], receipt=receipt, reading=source)
        if reflected.intersection([tile["id"], *tile.get("stories", [])]):
            tile["ownerSource"] = current.get("trigger")
    coverage = {r["step"].strip(): r for r in answer.get("step_coverage", [])}
    for item in current.get("named", []):
        if item["kind"] == "question":
            continue
        if current["phase"] == "understand":
            item.pop("features", None)
            item.pop("decision", None)
            continue
        row = coverage.get(item["id"])
        if row:
            item["decision"] = row["decision"].strip()
            labels = [resolve(label) for label in row["features"]]
        else:
            labels = item.get("features", [])
            if item["kind"] == "user":
                labels = [target for person, target in graph.links if person == item["person"]]
            elif not labels:
                targets = {item["id"], *item.get("targets", [])}
                labels = [*targets, *(ref for t in mapped["tiles"] if t["id"] in targets
                                      and t.get("scope") in {"in", "later"} for ref in t.get("stories", []))]
        item["features"] = [ref for ref in labels if nodes.get(ref, {}).get("kind") == "story"]
    ghosts = {g["id"]: {**g, "role": resolve(g["role"])} for g in current.get("ghosts", [])
              if resolve(g["role"]) in roles}
    for row in answer.get("ghosts", []):
        key, role = idea_ids.get(row["idea"].strip().lstrip("$")), resolve(row["role"])
        moment = row["moment"].strip()
        if key and role in roles and moment in moments:
            placement = row["id"].strip()
            ghosts[placement] = dict(row, id=placement, role=role, moment=moment, idea=key, reading=source)
    for idea in current.get("ideas", []):
        if idea["id"] in reflected:
            idea["ownerSource"] = current.get("trigger")
    current["ghosts"] = list(ghosts.values())


def _steps(current, stories):
    mapped = current.get("map", {})
    rows = [{"scope": "open", "confidence": "unresolved", **t,
             "stories": [s for s in t.get("stories", []) if s in stories]}
            for t in mapped.get("tiles", [])]
    ideas = {i["id"]: i for i in current.get("ideas", [])}
    for ghost in current.get("ghosts", []):
        idea = ideas[ghost["idea"]]
        story = idea.get("storyId")
        accepted = story in stories
        if idea["status"] in {"rejected", "passed", "later"} or (idea["status"] == "accepted" and not accepted):
            continue
        rows.append({**ghost, "id": "idea:" + ghost["id"], "stories": [story] if accepted else [],
                     "surface": stories[story].get("surface", "") if accepted else idea.get("surface", ""),
                     "scope": ghost.get("scope", "in"), "pending": not accepted,
                     "receipt": idea.get("ownerReply"), "ownerSource": idea.get("ownerSource"),
                     "confidence": "decided" if accepted else "unresolved", "why": idea["why"]})
    return rows


def _changes(prior, current):
    for kind, rows in current.items():
        old = {row["id"]: row for row in prior.get(kind, [])}
        for row in rows:
            was = old.pop(row["id"], None)
            if was is None or {**was, "reading": None} != {**row, "reading": None}:
                status = "new" if was is None else "changed"
                if kind == "stories" and not was and row.get("idea"):
                    status = "included"
                yield dict(kind=kind, id=row["id"], change=status, before=was, label=row["label"])
        for key, row in old.items():
            yield dict(kind=kind, id=key, change="dropped", before=row, label=row["label"])


def _frame(current, nodes):
    stories = {key: {"id": key, "label": node.get("title") or node["story"], **node}
               for key, node in nodes.items() if node["kind"] == "story"}
    steps = _steps(current, stories)
    placements = defaultdict(list)
    for step in steps:
        for ref in step["stories"]:
            placements[ref].append(step)
    accepted = {i["storyId"]: i for i in current.get("ideas", []) if i.get("storyId")}
    for ref, story in stories.items():
        scopes = {t["scope"] for t in placements[ref]}
        if ref in accepted:
            story.update(idea=accepted[ref]["id"], receipt=accepted[ref].get("ownerReply"))
            if not scopes:
                scopes.add("in")
        story.update(scope=next(iter(scopes)) if len(scopes) == 1 else "open",
                     steps=[t["id"] for t in placements[ref]])
    return {**current.get("map", {}), "tiles": steps, "stories": list(stories.values())}


def corrections(current, nodes):
    frame = _frame(current, nodes)
    stories = {row["id"]: row for row in frame["stories"]}
    unplaced = _unplaced(current, frame["tiles"], stories)
    return {prefix + row["id"]: row["label"]
            for prefix, rows in (("tile:", frame["tiles"]), ("unplaced:", unplaced),
                                 ("outOfScope:", frame["outOfScope"]))
            for row in rows}


def missing_item(row):
    return f"Still open · No feature covers “{row['quote']}” yet."


def deferrals(current):
    decisions = align_questions.decisions(current)
    accepted = {r["id"]: r["storyId"] for r in current.get("ideas", []) if r.get("storyId")}
    topics = {r["id"]: r["ideaIds"] for r in current.get("topics", [])}
    placed = {item for t in current["map"]["tiles"] if t.get("scope") in {"in", "later"}
              for item in (t["id"], *t.get("stories", []))}
    excluded = {t["id"]: t["why"] for t in current["map"]["tiles"] if t.get("scope") == "out"}
    active = {r["id"] for r in current.get("ideas", []) if r["status"] in {"proposed", "accepted"}}
    placed.update(g["idea"] for g in current.get("ghosts", []) if g["idea"] in active)
    for row in current.get("named", []):
        row.pop("deferred", None)
        row.pop("unplaced", None)
        targets = row.get("targets", [])
        if row.get("features"):
            continue
        if row.get("features") == []:
            if choice := decisions.get(row.get("decision")):
                row["deferred"] = align_questions.display(choice[1])
                yield True, f"{row['quote']} — {row['deferred']}"
            elif row["kind"] == "topic" and accepted.keys() & set(topics.get(row["id"], [])):
                row["features"] = [accepted[k] for k in topics[row["id"]] if k in accepted]
            else:
                row["unplaced"] = "No feature yet"
                yield False, missing_item(row)
            continue
        if row["kind"] != "step":
            continue
        if placed.intersection(targets):
            continue
        reason = next((excluded[key] for key in targets if key in excluded), None)
        if reason is not None:
            row["deferred"] = reason
            yield True, f"{row['quote']} — {reason}"
        else:
            row["unplaced"] = "Not placed yet"
            yield False, f"{row['quote']} — {row['unplaced']}"


def _unplaced(current, steps, stories):
    """Account for each story, pending idea and reflected direction once, by resolved reference."""
    covered = set()
    for step in steps:
        if step["scope"] in {"in", "later"}:
            covered.update([step["id"], step.get("idea"), *step["stories"]])
    for key, story in stories.items():
        if not story["steps"]:
            covered.add(key)
            yield dict(id=key, label=story["label"], stories=[key], why="No map step links to this feature.")
    for idea in current.get("ideas", []):
        key = idea["id"]
        if idea["status"] in {"proposed", "editing"} and key not in covered:
            covered.add(key)
            yield dict(id=key, label=idea["title"], idea=key, pending=True,
                       ownerSource=idea.get("ownerSource"),
                       why="This idea has no placement with a known role and moment.")
    for row in current.get("named", []):
        if row.get("unplaced"):
            yield dict(id="step:" + row["id"], label=row["quote"], why=row["unplaced"])
    for index, move in enumerate(current.get("moves", [])):
        if move["kind"] == "reflect" and not covered.intersection(move["focus"]):
            yield dict(id=f"reflection:{index}", label=move["text"], ownerSource=current.get("trigger"),
                       why="No linked step in Now or Later.")


def project(current, nodes, previous, old_nodes, plan):
    """Plain ordered data. A delivery is placement only, never evidence of completion."""
    mapped = _frame(current, nodes)
    changes = list(_changes(_frame(previous, old_nodes), mapped))
    stories = {row["id"]: row for row in mapped["stories"]}
    waves = defaultdict(set)
    for number, wave in enumerate(plan.get("build_order", []), 1):
        for ref in wave["stories"]:
            waves[ref].add(wave_number(number, wave))
    ideas = current.get("ideas", [])
    counts = dict.fromkeys(("in", "later", "out", "open"), 0)
    for ref, story in stories.items():
        counts[story["scope"]] += 1
        if plan:
            story["wave"] = (next(iter(waves[ref])) if len(waves[ref]) == 1 else
                             "Needs placement" if waves[ref] else "Unscheduled")
    counts["ideas"] = sum(i["status"] in {"proposed", "editing"} for i in ideas)
    issues = {g["issueId"]: g["id"] for g in current["issues"]}
    receipts = {r["issueId"]: r["receipt"] for r in current.get("choices", {}).values() if r.get("issueId")}
    gaps = [{**gap, "group": issues.get(gap.get("issueId")), "receipt": receipts.get(gap.get("issueId"))}
            for gap in mapped["gaps"]]
    features = [dict(id=step["id"], surface=step.get("surface", ""), label=step["feature"],
                     stories=step["stories"]) for step in mapped["tiles"] if step.get("feature")]
    unplaced = list(_unplaced(current, mapped["tiles"], stories))
    return {**mapped, "gaps": gaps, "stories": stories, "ideas": ideas,
            "features": features,
            "unplaced": unplaced, "counts": counts, "changes": changes}
