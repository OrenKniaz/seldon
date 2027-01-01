"""C8/C23. Resolve the meaning of a reply against its offer, then apply each target once."""

from seldon.lead2.common import chat
from seldon.lead2.store import SpecStore
from . import align_questions, align_turn, dream_map


def interpret(store, current, snapshot, answer):
    request = store.read(current["previous"])
    raw = store.read(current["trigger"])
    offered = {g["id"]: g for g in request["ask"]["groups"]}
    issues = {g["id"]: g for g in current["issues"] if g["id"] in offered}
    aliases = {g["issueId"]: key for key, g in issues.items()}
    aliases.update({alias: row["id"] for row in current.get("ideas", [])
                    for alias in row.get("aliases", []) if alias not in offered and alias not in aliases})
    explicit = {row["group"] for row in raw.get("picks", [])
                if (row["group"] != chat.ROUND or row["optionId"] != "other")
                and row["group"] not in raw.get("interpretIdeas", [])}
    picked = {}
    unclear = set()

    def bind(key, option, text=""):
        key = aliases.get(key, key) if key not in offered else key
        if key in explicit or key not in offered:
            return
        group = offered[key]
        if key == chat.ROUND:
            if option == "review" and any(o["id"] == option for o in group["options"]):
                current["returnToLock"] = True
            return
        idea = next((row for row in current.get("ideas", []) if row["id"] == key), None)
        if idea and option == "accept" and idea["status"] != "proposed" and (
            idea["status"] != "editing" or key in raw.get("interpretIdeas", [])
        ):
            return
        if (key not in issues and not idea
                or not (option == "other" and text.strip()
                        or idea and option == "accept"
                        or any(o["id"] == option for o in group["options"]))):
            unclear.add(key)
            return
        choice = chat.selection(group, option, text if option == "other" else "")
        if picked.setdefault(key, choice) != choice:
            unclear.add(key)

    recommendations = False
    for row in answer["selections"]:
        key, option = row["group"].strip().lstrip("$"), row["option"].strip()
        if (key, option) == ("questions", "recommended"):
            recommendations = True
        else:
            bind(key, option, row["text"])
    if recommendations:
        for key, group in issues.items():
            if key not in picked and group["default"] != "other":
                bind(key, group["default"])
    for row in answer["matched_answers"]:
        if row["action"] != "answer":
            continue
        key = align_questions.key_for(row["question"])
        target = row["decision"].strip().lstrip("$")
        if key in picked or key in explicit or key not in offered:
            continue
        if target and aliases.get(target) != key:
            unclear.add(key)
        else:
            bind(key, "other", row["why"])
    for key in sorted(unclear):
        picked.pop(key, None)
        if key in issues:
            issues[key].update(material=True, assumed=False, why="Please confirm this answer.")
        current["changes"].append("Please clarify · " + offered.get(key, {}).get("question", key))
    if not picked:
        return snapshot
    spec = SpecStore(store)
    apply(spec, current, picked, raw["words"], snapshot.revision, [], request["subject"]["lead2_revision"])
    if (any(key.startswith("idea:") and row["optionId"] == "accept" for key, row in picked.items())
            and not any(row["group"] == chat.ROUND and row["optionId"] == "more" for row in raw.get("picks", []))):
        current["returnToLock"] = True
    return spec.snapshot()


def apply_picks(spec, current, words):
    picked = {row["group"]: row for row in words.get("picks", [])}
    apply(spec, current, picked, words["words"], current["revision"], [])


def lock_picks(spec, store, request, words, approval):
    """Materialize only selections from the checked offer inside the pin transaction."""
    current = store.read(request["subject"]["alignment"])
    current.update(previous=approval["request"], trigger=approval["userWords"], changes=[], replySource=None)
    apply_picks(spec, current, words)
    align_turn.review(current)
    current["openAtLock"] = [g for g in current["issues"] if not g.get("assumed")]
    current["lockedBy"] = approval["request"]
    store.record("lead2_alignment", current)
    return current["revision"]


def apply(spec, current, picked, words, revision, directions, offered_revision=None):
    request, raw = current["previous"], current["trigger"]
    ideas = current.get("ideas", [])
    choices = {g["id"]: picked[g["id"]] for g in current["issues"] if g["id"] in picked}
    edits = []
    source = current.get("replySource") or "$reply"
    accepting = any(picked.get(row["id"], {}).get("optionId") == "accept" for row in ideas)
    if directions or accepting and source == "$reply":
        edits.append({"op": "add", "name": "$reply",
                      "node": {"kind": "dream", "words": "\n".join(directions) or words}})
    if ideas:
        graph = spec.snapshot(revision).graph
        surfaces = dream_map.surface_ids(current["map"])
        ideas = [_decide(row, picked[row["id"]], raw, edits, graph, surfaces, source)
                 if row["id"] in picked else row for row in ideas]
    align_questions.record(current, choices, request, raw, offered_revision or revision)
    if edits:
        result = spec.apply({"revision": revision, "reason": f"Record the owner's A reply ({raw})",
                             "mode": "substantive", "edits": edits}, author="owner")
        current["revision"] = result.revision
        current["replySource"] = result.names.get("$reply", current.get("replySource"))
        for row in ideas:
            if story := result.names.get("$" + row["id"]):
                row["storyId"] = story
    current["ideas"] = ideas
    current["changes"].extend(f"{r['status'].capitalize()} · {r['title']}" for r in ideas
                              if r["id"] in picked)
    current["changes"].extend("Saved · " + align_questions.display(row) for row in choices.values())


def _decide(idea, selection, raw, edits, graph, surfaces, reply):
    option = selection.get("optionId")
    if option == "other":
        return {**idea, "status": "editing", "direction": selection["text"], "ownerReply": raw}
    if option == "pass":
        return {**idea, "status": "passed", "ownerReply": raw}
    if option == "reject":
        return {**idea, "status": "rejected", "ownerReply": raw}
    if option != "accept":
        return idea
    ref = idea["id"]
    source = "$" + ref
    surface = dream_map.story_surface(idea.get("surface", ""), surfaces, ref)
    if idea["status"] == "editing":
        idea = {**idea, "story": f"{idea['story']}\nOwner note (still open): {idea['direction']}"}
    edits.extend([
        {"op": "add", "name": source, "node": {"kind": "story", "title": idea["title"],
                                              "story": idea["story"], "priority": "should", "surface": surface}},
        {"op": "link", "source": reply, "target": source},
        *({"op": "link", "source": person, "target": source}
          for person in idea["people"] if graph.nodes.get(person, {}).get("kind") == "person"),
    ])
    return {**{key: value for key, value in idea.items() if key != "surface"},
            "status": "accepted", "ownerReply": raw}
