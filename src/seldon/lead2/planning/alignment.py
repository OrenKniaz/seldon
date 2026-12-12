"""C6/C8/C23: publish A offers and apply explicit owner choices by ID."""

from dataclasses import replace

from seldon.lead2.common import chat
from seldon.shared import decisions, rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.states import advance

from . import align_expansion, align_questions, dream_map

RECORD = "lead2_alignment"
CONFIRM_NOTE = "confirm-note"
APPROVE_NOTE = "approve-note"
PASS_REST = "pass-rest"
NEXT_CHOICES = "next-choices"


def legacy_offer(item):
    subject = item["subject"]
    return item["gate"] == "A" and "size" in subject and "alignStage" not in subject


def refresh_legacy_offer(store, cursor):
    with store.transaction():
        if store.cursor().decision == cursor.decision:
            advance(store, "revise", cursor.decision, decision=None, failure="")


def state(store):
    current = next((row for _, _, row in reversed(store.records(RECORD))), None)
    if current is not None:
        _remove_answered(current, set(current.pop("answered", [])))
        return current
    choices = {f"{row['request']}/{key}": value
               for _, _, row in store.records("approval") if "choices" in row and "size" in row
               for key, value in row["choices"].items()}
    return {"choices": choices} if choices else {}


def _remove_answered(current, answered):
    # IDs belong to this offer. A later planner round may reuse one for a different decision.
    if answered:
        current["questions"] = [q for q in current["questions"] if q["id"] not in answered]
        current["map"]["gaps"] = [g for g in current["map"]["gaps"]
                                  if "gap:" + g["id"] not in answered and g.get("sameAs") not in answered]


def _open_groups(current):
    return [*current["questions"], *dream_map.groups(current["map"], tiles=False)]


def _open_items(current):
    return {g["id"]: (f"{g['question']} · {g['options'][0]['label']} (assumed — change anytime)"
                      if g["options"] else f"Still open · {g['question']}") for g in _open_groups(current)}


def facts(current, references):
    handles = {ref: handle for handle, ref in references.items()}
    mapped = current.get("map", {})
    if mapped:
        mapped = {
            "roles": [{**r, "id": handles.get(r["id"], r["id"])} for r in mapped["roles"]],
            "surfaces": mapped["surfaces"],
            "step IDs by user": {handles.get(r["id"], r["id"]): [
                t["id"] for t in mapped["tiles"] if t["role"] == r["id"]] for r in mapped["roles"]},
            "gaps": {g["id"]: g["label"] for g in mapped["gaps"] if not g.get("sameAs")},
            "links": [r["id"] for r in mapped["links"]],
            "outOfScope": {r["id"]: r["label"] for r in mapped["outOfScope"]},
        }
    decisions = align_questions.decisions(current)
    return {
        "Product understanding": ({"ambition": current["ambition"], "walks": mapped,
                                   "next tranche": current["inScope"]}
                                  if "ambition" in current else None),
        "People still missing a walk on a product surface": [
            handles[ref] for ref in current.get("missingWalks", []) if ref in handles
        ],
        "Owner-settled choices": current.get("settled"),
        "Recorded product answers": {key: align_questions.display(row)
                                     for key, (_, row) in decisions.items()},
        "Newly answered product choices": [key for key, (receipt, _) in decisions.items()
                                           if receipt in current.get("newChoices", [])],
        "Named by the owner": [{**r, "person": handles.get(r["person"], "")}
                               for r in current.get("named", [])],
        "Latest owner direction": current.get("newDirection"),
        "Why understanding reopened": current.get("reopenReason"),
        "Open product questions from the previous offer": (
            _open_items(current) if current.get("phase") == "expand" else
            {row["id"]: row["question"] for row in current.get("questions", [])}),
        "Expansion ideas and dispositions": [
            {**{key: value for key, value in row.items() if key not in {"storyId", "ownerReply"}},
             "people": [handles[ref] for ref in row["people"] if ref in handles]}
            for row in current.get("ideas", [])
        ],
    }


def settled(current):
    return [*current.get("settled", []),
            *(align_questions.display(row) for _, row in align_questions.decisions(current).values())]


def offer(store, snapshot, source, answer, references, chosen_size, current):
    phase = current.get("phase", "understand")
    summary = answer["reason"]
    named = {row["id"]: row for row in current.get("named", [])}
    for row in answer.get("named", []):
        key = row["id"].strip()
        person = row["person"].strip().lstrip("$")
        named[key] = {**row, "id": key, "person": references.get(person, "")}
    current = {**current, "revision": snapshot.revision, "rationale": answer["reason"],
               "named": [{**r, "person": references.get(r["person"], r["person"])} for r in named.values()]}
    if phase == "understand":
        nodes = snapshot.graph.nodes
        mapped, missing = dream_map.bind(answer["map"], references, nodes,
                                         previous=current.get("map", {}), remove=answer.get("remove_map", []))
        questions, reopen, changes = align_questions.reconcile(current, answer, mapped)
        summary = "\n".join([summary, *changes.values(), *(row["story"] for row in answer["story"])])
        current["lastPicks"] = [key for key in current.get("lastPicks", []) if key not in changes]
        if current.get("map"):
            current["revised"] = True
            summary += dream_map.delta(current["map"], mapped)
        ideas = [{**row, "people": list(dict.fromkeys(
            ref for person in row["people"] if (ref := references.get(person, person)) in nodes
        ))} for row in current.get("ideas", [])]
        current = {**current, "phase": phase, "ambition": answer["idea_headline"], "map": mapped,
                   "missingWalks": missing, "ideas": ideas, "build_work": answer.get("build_work", []),
                   "inScope": answer["in_scope"], "settled": [*current.get("settled", []), *answer["settled"]],
                   "questions": questions, "reopen": reopen, "newChoices": [], "newDirection": [],
                   "size": chosen_size or answer["size"], "sizeReason": answer["size_reason"]}
        if reason := current.pop("reopenReason", ""):
            summary = f"{reason}\n\n{summary}"
        else:
            current.update(understandingRevision=snapshot.revision, reopens=0)
    else:
        if (reason := answer.get("reopenUnderstanding", "").strip()) and (
            current.get("newChoices") or current.get("newDirection")
        ):
            return _reopen(store, snapshot.revision, source, current, reason)
        ideas = {row["id"]: row for row in current.get("ideas", [])}
        idea_ids = align_expansion.known_ideas(current)
        for number, incoming in enumerate(align_expansion.proposals(answer, current), 1):
            idea = {**incoming}
            revised = idea.pop("revises")
            key = revised or f"idea:{source}-{number}"
            if handle := idea.pop("id"):
                idea_ids[handle] = key
            idea_ids[key] = key
            ideas[key] = {**idea, "id": key, "status": "proposed",
                          "people": list(dict.fromkeys(ref for label in idea["people"]
                              if snapshot.graph.nodes.get(ref := references.get(label.strip().lstrip("$")), {})
                              .get("kind") == "person"))}
        topics = {r["id"]: r for r in current.get("topics", [])}
        for row in current["named"]:
            if row["kind"] == "topic" and not row["reason"]:
                topics.setdefault(row["id"], dict(id=row["id"], topic=row["quote"], ideaIds=[], reason=""))
        topics.update(align_expansion.coverage(answer["topics"], idea_ids))
        missing = align_expansion.missing(topics)
        if missing and "coverageRetry" not in answer:
            raise Mismatch("topics", "\n".join(align_expansion.feedback(missing)))
        phase = "lock" if current.get("returnToLock") else "expand"
        current = {**current, "ideas": list(ideas.values()), "thin": answer["thin"], "newChoices": [],
                   "newDirection": [], "returnToLock": False, "topics": list(topics.values())}
    store.record(RECORD, current)
    advance(store, "aligned", source, **({"vision": source} if phase == "understand" else {}))
    request = _request(store, snapshot.revision, current, phase, summary, ask_size=chosen_size is None)
    for key in (missing if phase != "understand" else ()):
        rule_hits.hit(store, "align-topic-coverage", f"{answer['coverageRetry']}/{key}", 2,
                      "ask-owner", source, request=request)


def _reopen(store, revision, source, current, reason):
    # Receipts can create graph revisions during a loop. Count against the
    # understanding revision that was confirmed until the owner intervenes.
    current = {**current, "understandingRevision": current.get("understandingRevision", revision),
               "reopens": current.get("reopens", 0) + 1, "reopenReason": reason, "returnToLock": False}
    if current["reopens"] >= 3:
        store.record(RECORD, current)
        advance(store, "aligned", source)
        _request(store, revision, current, "reopen", reason)
    else:
        store.record(RECORD, {**current, "phase": "understand"})
        advance(store, "reopen-understanding", source)


def _request(store, revision, current, stage, summary, *, ask_size=False, remaining=None):
    from seldon.shared.owner_cards import enabled_for
    from .prompts import SIZES

    mapped = current["map"]
    attention = _attention(current)
    groups = list(current["questions"]) if stage == "understand" else []
    details = {"map": mapped} if enabled_for(store) and stage == "understand" else {}
    if stage == "reopen":
        options = ((chat.REVISE, "Revise the understanding", "Update it with the recorded answers."),
                   ("more", "Keep this understanding", "Use the displayed understanding for expansion."))
    elif stage == "understand":
        if ask_size:
            size = current["size"]
            others = ((key, key.capitalize(), why) for key, why in SIZES.items() if key != size)
            groups.append(chat.group(chat.SIZE, "How large is the dream?",
                                     chat.options((size, size.capitalize(), current["sizeReason"]), *others)))
        # A merged gap stays on the map as context. It has no separate answer control.
        groups += dream_map.groups(mapped, tiles=bool(details))
        options = (("confirm", "Confirm this understanding", "Use the displayed understanding to explore expansion."),
                   (CONFIRM_NOTE, "Confirm with a note", "Send direction forward with this confirmation."),
                   (chat.REVISE, "Correct the understanding", "Say what should change using Other."))
        if current.get("missingWalks"):
            options = (("complete-walks", "Complete the missing walks",
                        "Ask Seldon to cover the people still missing a walk."), *options)
    else:
        surfaces = {row["id"]: row["label"] for row in mapped.get("surfaces", [])}
        for idea in current.get("ideas", []):
            if idea["status"] not in {"proposed", "editing"}:
                continue
            accept = ("accept", "Add this idea", f"{idea['story']} {idea['why']} {idea['cost']}")
            skip = ("reject", "Pass on this idea", "Leave it outside the agreed stories.")
            picks = (accept, skip) if idea["status"] == "proposed" else (skip,)
            title = " · ".join(filter(None, (surfaces.get(idea.get("surface", "").strip()), idea["title"])))
            groups.append(chat.group(idea["id"], title, chat.options(*picks)))
        more = ("more", "Explore more ideas", "Ask for another expansion round.")
        revise = (chat.REVISE, "Revisit the understanding", "Review the ambition and user jobs again.")
        options = ((chat.APPROVE, "Lock this vision at A", "Accept the understanding and the ideas you added."),
                   (APPROVE_NOTE, "Approve with a note", "Lock the vision and send your note forward."),
                   more, revise) if stage == "lock" else (
                   ("review", "Review the vision for lock", "Review the agreed scope and what is still thin."),
                   more, revise)
        if attention:
            options = (revise, *options[:-1])
    groups = {group["id"]: group for group in groups}
    order = remaining if remaining is not None else groups
    ordered = [groups[key] for key in order if key in groups and not key.startswith("tile:")]
    visible, overflow = chat.group_page(ordered)
    if details:
        # Map controls are directly addressable, even when the question list is paged.
        targets = {gap.get("sameAs") or "gap:" + gap["id"] for gap in mapped["gaps"]}
        targets.update("tile:" + tile["id"] for tile in mapped["tiles"])
        targets.difference_update(g["id"] for g in visible)
        visible += [g for key, g in groups.items() if key in targets]
        overflow = [g for g in overflow if g["id"] not in targets]
    deferred = [group["id"] for group in overflow]
    if deferred:
        options = (*options, (NEXT_CHOICES, "See the next choices", "Carry the rest to the next card."))
    if any(group["id"].startswith("idea:") for group in visible):
        options = (*options, (PASS_REST, "Pass on the rest",
                              "Recommended after you review ideas. Pass on unticked ideas shown on this card."))
    actions = chat.options(*options)
    for option in actions:
        if option["id"] in {CONFIRM_NOTE, APPROVE_NOTE}:
            option["note"] = True
        if option["id"] == PASS_REST:
            option["recommendAfterReview"] = True
    # Gate A materializes unanswered defaults as editable product questions, including map gaps.
    assumed = [{**g, "id": align_questions.question_id(g["id"])}
               for g in _open_groups(current) if g["options"]] if stage == "lock" else []
    return chat.request(store, "A", revision,
                        [*visible, chat.group(chat.ROUND, "How should we continue?", actions)],
                        proposal=_proposal(current, stage),
                        summary=_progress(current, stage, summary, deferred, attention),
                        size=current["size"], alignStage=stage,
                        deferred=deferred, details=details, assumed=assumed)


def _attention(current):
    people = {r["id"] for r in current["map"]["roles"]} - set(current["missingWalks"])
    topics = {r["id"] for r in current.get("topics", [])}
    lines = ["Missing walk · " + r["label"] for r in current["map"]["roles"] if r["id"] not in people]
    for row in current.get("named", []):
        covered = row["person"] in people if row["kind"] == "user" else row["id"] in topics
        if not covered and not row["reason"]:
            lines.append(f"Uncovered {row['kind']} · {row['quote']}")
    lines.extend(f"Uncovered topic · {r['topic']}" for r in current.get("topics", [])
                 if not r["ideaIds"] and not r["reason"])
    return lines


def _progress(current, stage, reason, deferred, attention):
    picks = [align_questions.display(current["choices"][key]) for key in current.get("lastPicks", [])]
    lines = [*picks, *current.get("changes", []), reason, *attention]
    lines.extend(f"{row['quote']} · {row['reason']}" for row in current.get("named", []) if row["reason"])
    lines.extend(f"{row['topic']} · {row['reason']}" for row in current.get("topics", [])
                 if not row["ideaIds"] and row["reason"])
    if deferred:
        lines.append(f"{len(deferred)} more choices to review.")
    if stage in {"expand", "lock"}:
        lines.extend(_open_items(current).values())
        if attention:
            lines.append("Revisit these open items before Lock.")
        optional = sum(r["status"] == "proposed" for r in current["ideas"])
        if optional:
            lines.append(f"Optional ideas can wait ({optional} remaining). Only additions you choose enter scope.")
    return "\n".join(lines)


def _proposal(current, stage):
    if stage == "expand" or stage == "understand" and current.get("revised"):
        return "\n".join([current["ambition"], *current["inScope"], *current.get("thin", [])])

    sections = [f"### Product ambition\n{current['ambition']}"]
    mapped = current["map"]
    for surface in dream_map.journeys(mapped):
        if surface["label"]:
            sections.append(f"### {surface['label']}\n{surface['outcome']}")
        for role in surface["roles"]:
            steps = "\n".join(f"{i}. {step}" for i, step in enumerate(role["steps"], 1))
            sections.append(f"#### {role['label']}\n" + (steps or "Walk still to define."))
    for heading, rows in (
        ("Next tranche", current["inScope"]),
        ("Development work", current.get("build_work", [])),
        ("Outside this tranche", [row["label"] for row in current["map"]["outOfScope"]]),
        ("Named by you", [row["quote"] for row in current.get("named", [])]),
        ("Settled choices", settled(current)),
        ("Walks to complete", [row["label"] for row in mapped["roles"]
                              if row["id"] in current.get("missingWalks", [])]),
        ("Expansion decisions", [row["story"] for row in current.get("ideas", [])
                                 if row["status"] == "accepted"]),
        ("Still thin", current.get("thin", [])),
    ):
        if rows:
            sections.append(f"### {heading}\n" + "\n".join(f"- {row}" for row in rows))
    return "\n\n".join(sections)


def reply(store, spec, cursor, item, envelope, words, picked):
    ref, subject = cursor.decision, item["subject"]
    stage = subject.get("alignStage", "legacy")
    current = state(store)
    action = picked.get(chat.ROUND, {}).get("optionId")
    notes = [envelope.get("words"), picked.get(chat.ROUND, {}).get("text")]
    choices = {key: row for key, row in picked.items() if key.startswith(("q", "gap:"))}
    reopen = dict(current.get("reopen", {}))
    keyed = {f"{ref}/{key}": {**row, "revision": subject["lead2_revision"],
                             "handle": f"d{i}", "supersedes": reopen.pop(key, None)}
             for i, (key, row) in enumerate(choices.items(), len(current.get("choices", {})) + 1)}
    # Preserve selections as exact receipts. Only the planner interprets free-text corrections.
    if not envelope.get("words"):
        notes.extend(f"{row['question']} · {row['text'] or row['label']}" for key, row in picked.items()
                     if key.startswith("tile:") and row["optionId"] != "right")
    notes = list(dict.fromkeys(filter(None, notes)))
    receipts = [align_questions.display(row) + ("" if row["text"] else f" — {row['meaning']}")
                for row in choices.values()]
    size = picked.get(chat.SIZE, {}).get("optionId", subject["size"])
    if size == "other":
        notes.append(picked[chat.SIZE]["text"])
        size = subject["size"]
    ideas = current.get("ideas", [])
    visible = {group["id"] for group in item["ask"]["groups"]}
    deferred = subject.get("deferred", [])
    passed = visible - picked.keys() if action == PASS_REST else set()
    editing = any(
        (option := picked.get(row["id"], {}).get("optionId")) == "other"
        or row["status"] == "editing" and row["id"] not in passed and option != "reject" for row in ideas
    )
    reviewed = any(row["id"] in picked for row in ideas)
    lock = (stage == "lock" and not editing and not reviewed
            and (action == APPROVE_NOTE or action == chat.APPROVE and not notes))
    revision = subject["lead2_revision"]
    with store.transaction():
        if store.cursor().decision != ref or spec.snapshot().revision != revision:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"],
                                          "effect": "approve" if lock else "direct"})
        approval = store.record("approval", {
            "request": ref, "subject": subject, "words": raw, "userWords": raw, "size": size,
            "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
            "effect": "approve" if lock else "direct", "choices": choices, "changes": [*notes, *receipts],
            **({"visionNote": notes} if lock and notes else {}),
        })
        store.cursor(replace(cursor, decision=None, failure=""))
        if envelope.get("partial") and stage != "legacy" and not action and not notes and not choices:
            confirmed = [row["question"] for row in picked.values()]
            summary = _progress(current, stage, current.get("rationale", ""), deferred, _attention(current))
            summary += "\nConfirmed · " + " · ".join(confirmed)
            decisions.request(store, "A", subject, ask={**item["ask"], "retained": list(picked.values()),
                                                        "delta": summary})
            return
        edits = []
        if (notes or receipts) and not lock:
            edits.append({"op": "add", "name": "$direction",
                          "node": {"kind": "dream", "words": "\n".join([*notes, *receipts])}})
        if stage in {"expand", "lock"}:
            graph = spec.snapshot(revision).graph
            surfaces = dream_map.surface_ids(current.get("map", {}))
            if any(picked.get(row["id"], {}).get("optionId") == "accept" for row in ideas):
                edits.append({"op": "add", "name": "$reply", "node": {"kind": "dream", "words": words}})
            ideas = [{**row, "status": "passed", "ownerReply": raw} if row["id"] in passed else
                     _decide(row, picked.get(row["id"], {}), raw, edits, graph, surfaces)
                     for row in ideas]
        if edits:
            result = spec.apply({"revision": revision, "reason": f"Record the owner's A reply ({approval})",
                                 "mode": "substantive", "edits": edits}, author="owner")
            revision = result.revision
            ideas = [{**row, "storyId": result.names["$" + row["id"]]} if "$" + row["id"] in result.names else row
                     for row in ideas]
        _remove_answered(current, choices)
        current = {**current, "revision": revision, "size": size, "ideas": ideas,
                   "choices": {**current.get("choices", {}), **keyed}, "reopen": reopen,
                   "revised": True, "lastPicks": [] if action == NEXT_CHOICES else list(keyed),
                   "changes": [f"{r['status'].capitalize()} · {r['title']}" for r in ideas
                               if r.get("ownerReply") == raw],
                   "newChoices": [*current.get("newChoices", []), *keyed],
                   "newDirection": list(dict.fromkeys([*current.get("newDirection", []), *notes]))}
        if (stage == "understand" and choices and not action and not notes
                and (current["questions"] or current["map"]["gaps"])):
            store.record(RECORD, current)
            _request(store, revision, current, stage, "Review the remaining choices or confirm to explore.",
                     ask_size=chat.SIZE not in picked and (chat.SIZE in visible or chat.SIZE in deferred))
        elif action == NEXT_CHOICES:
            store.record(RECORD, current)
            _request(store, revision, current, stage, "Continue with the remaining choices.",
                     ask_size=chat.SIZE in deferred, remaining=deferred)
        elif stage == "reopen":
            keep = action == "more" and not notes
            if keep:
                current.pop("reopenReason", None)
                current["newChoices"] = []
                current["newDirection"] = []
            store.record(RECORD, {**current, "phase": "expand" if keep else "understand", "reopens": 0})
            advance(store, "revise", approval)
        elif lock:
            store.record(RECORD, current)
            spec.bind_decision("A", revision, approval)
            event = "approve-small" if size in {"micro", "small"} else "approve"
            advance(store, event, approval, A=approval, leadPlan=None)
            if event == "approve-small":
                rule_hits.hit(store, "stack-size-route", approval, 1, "plan-without-separate-stack", approval)
        elif stage in {"expand", "lock"} and action in {
            "review", PASS_REST, chat.APPROVE, APPROVE_NOTE, None
        } and (not notes or action == APPROVE_NOTE) and not editing:
            store.record(RECORD, current)
            _request(store, revision, current, "lock",
                     "Review the agreed scope. Lock only if the remaining uncertainties can wait.")
        else:
            expand = (stage == "understand" and action in {"confirm", CONFIRM_NOTE}
                      or stage in {"expand", "lock"} and action != chat.REVISE)
            store.record(RECORD, {**current, "phase": "expand" if expand else "understand",
                                  "returnToLock": expand and stage == "lock" and (bool(notes) or editing)})
            advance(store, "revise", approval)


def _decide(idea, selection, raw, edits, graph, surfaces):
    option = selection.get("optionId")
    if option == "other":
        return {**idea, "status": "editing", "direction": selection["text"], "ownerReply": raw}
    if option == "reject":
        return {**idea, "status": "rejected", "ownerReply": raw}
    if option != "accept":
        return idea
    ref = idea["id"]
    source = "$" + ref
    surface = dream_map.story_surface(idea.get("surface", ""), surfaces, ref)
    edits.extend([
        {"op": "add", "name": source, "node": {"kind": "story", "title": idea["title"],
                                              "story": idea["story"], "priority": "should", "surface": surface}},
        {"op": "link", "source": "$reply", "target": source},
        *({"op": "link", "source": person, "target": source}
          for person in idea["people"] if graph.nodes.get(person, {}).get("kind") == "person"),
    ])
    return {**{key: value for key, value in idea.items() if key != "surface"},
            "status": "accepted", "ownerReply": raw}
