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
        return current
    choices = {f"{row['request']}/{key}": value
               for _, _, row in store.records("approval") if "choices" in row and "size" in row
               for key, value in row["choices"].items()}
    return {"choices": choices} if choices else {}


def facts(current, references):
    handles = {ref: handle for handle, ref in references.items()}
    mapped = current.get("map", {})
    answered = align_questions.answered_ids(current)
    if mapped:
        mapped = {**mapped, "roles": [{**r, "id": handles.get(r["id"], r["id"])} for r in mapped["roles"]]}
        for kind in ("tiles", "gaps"):
            mapped[kind] = [{**r, "role": handles.get(r["role"], r["role"])} for r in mapped[kind]]
        mapped["gaps"] = [row for row in mapped["gaps"]
                          if "gap:" + row["id"] not in answered and row.get("sameAs") not in answered]
    choices = current.get("choices", {})
    return {
        "Product understanding": ({"ambition": current["ambition"], "walks": mapped,
                                   "next tranche": current["inScope"]}
                                  if "ambition" in current else None),
        "People still missing a walk on a product surface": [
            handles[ref] for ref in current.get("missingWalks", []) if ref in handles
        ],
        "Owner-settled choices": settled(current),
        "Recorded product answers": choices,
        "Newly answered product choices": {key: choices[key] for key in current.get("newChoices", [])},
        "Latest owner direction": current.get("newDirection"),
        "Why understanding reopened": current.get("reopenReason"),
        "Open product questions from the previous offer": [
            row for row in current.get("questions", []) if row["id"] not in answered
        ],
        "Expansion ideas and dispositions": [
            {**{key: value for key, value in row.items() if key not in {"storyId", "ownerReply"}},
             "people": [handles[ref] for ref in row["people"] if ref in handles]}
            for row in current.get("ideas", [])
        ],
    }


def settled(current):
    return [*current.get("settled", []),
            *(f"{c['question']} · {c['text'] or c['label']}" for c in current.get("choices", {}).values())]


def offer(store, snapshot, source, answer, references, chosen_size, current):
    phase = current.get("phase", "understand")
    summary = answer["reason"]
    if phase == "understand":
        answered = align_questions.suppress(current, answer.get("matched_answers", []))
        nodes = snapshot.graph.nodes
        mapped, missing = dream_map.bind(answer["map"], references, nodes,
                                         previous=current.get("map", {}), remove=answer.get("remove_map", []))
        questions = align_questions.groups(answer["questions"], current, answered)
        carried = [row for row in current.get("questions", [])
                   if row["id"] in current.get("carry", []) and row["id"] not in answered]
        questions = list({row["id"]: row for row in carried + questions}.values())
        aliases = align_questions.duplicate_gaps(mapped["gaps"],
                                                  answered | {row["id"] for row in questions})
        mapped["gaps"] = [{**row, "sameAs": aliases.get(row["id"], "")}
                          for row in mapped["gaps"] if "gap:" + row["id"] not in answered
                          and aliases.get(row["id"]) not in answered]
        ideas = [{**row, "people": list(dict.fromkeys(
            ref for person in row["people"] if (ref := references.get(person, person)) in nodes
        ))} for row in current.get("ideas", [])]
        current = {**current, "phase": phase, "ambition": answer["idea_headline"], "map": mapped,
                   "missingWalks": missing, "ideas": ideas, "build_work": answer.get("build_work", []),
                   "inScope": answer["in_scope"], "settled": answer["settled"],
                   "questions": questions,
                   "answered": sorted(answered), "newChoices": [],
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
        topics = align_expansion.coverage(answer.get("topics", []), idea_ids)
        missing = align_expansion.missing(topics)
        if missing and "coverageRetry" not in answer:
            raise Mismatch("topics", "\n".join(align_expansion.feedback(topics)))
        coverage_notes = [f"{row['topic']} · {row['reason'] or 'No covering idea was supplied. Tell us what to explore next.'}"
                          for row in topics.values() if not row["ideaIds"]]
        if coverage_notes:
            summary += "\n\n" + "\n".join(coverage_notes)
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
    answered = align_questions.answered_ids(current)
    groups = {group["id"]: group for group in groups if group["id"] not in answered}
    order = (remaining if remaining is not None else
             list(dict.fromkeys([*current.get("carry", []), *groups])))
    ordered = [groups[key] for key in order if key in groups]
    visible, overflow = chat.group_page(ordered)
    deferred = [group["id"] for group in overflow]
    if deferred:
        options = ((NEXT_CHOICES, "See the next choices", "Carry the rest to the next card."), *options)
    if any(group["id"].startswith("idea:") for group in visible):
        options = (*options, (PASS_REST, "Pass on the rest",
                              "Recommended after you review ideas. Pass on unticked ideas shown on this card."))
    actions = chat.options(*options)
    for option in actions:
        if option["id"] in {CONFIRM_NOTE, APPROVE_NOTE}:
            option["note"] = True
        if option["id"] == PASS_REST:
            option["recommendAfterReview"] = True
    return chat.request(store, "A", revision,
                        [*visible, chat.group(chat.ROUND, "How should we continue?", actions)],
                        proposal=_proposal(current), summary=summary, size=current["size"], alignStage=stage,
                        deferred=deferred, details=details)


def _proposal(current):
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
        ("Settled choices", settled(current)),
        ("Walks to complete", [row["label"] for row in mapped["roles"]
                              if row["id"] in current.get("missingWalks", [])]),
        ("Expansion decisions", [f"{row['title']} · {row['status']}" for row in current.get("ideas", [])
                                 if row["status"] != "proposed"]),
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
    keyed = {f"{ref}/{key}": row for key, row in choices.items()}
    # Preserve selections as exact receipts. Only the planner interprets free-text corrections.
    # A picked option is a receipt, not a correction: only free text or a rejected tile changes the dream.
    notes.extend(row["text"] for row in choices.values())
    notes.extend(row["text"] or f"{row['question']} · {row['label']}" for key, row in picked.items()
                 if key.startswith("tile:") and row["optionId"] != "right")
    notes = list(dict.fromkeys(filter(None, notes)))
    receipts = [f"{row['question']} · {row['label']} — {row['meaning']}" for row in choices.values() if not row["text"]]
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
    page = bool(deferred) and (
        action == NEXT_CHOICES or not editing
        and action in {"confirm", CONFIRM_NOTE, "review", PASS_REST, chat.APPROVE, APPROVE_NOTE}
        and (not notes or action in {CONFIRM_NOTE, APPROVE_NOTE})
    )
    lock = (stage == "lock" and not page and not editing and not reviewed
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
        if envelope.get("partial") and stage != "legacy" and not action and not notes:
            decisions.request(store, "A", subject, ask={**item["ask"], "retained": list(picked.values())})
            return
        edits = []
        if (notes or receipts) and not lock:
            edits.append({"op": "add", "name": "$direction",
                          "node": {"kind": "dream", "words": "\n".join([*notes, *receipts])}})
        if stage in {"expand", "lock"}:
            graph = spec.snapshot(revision).graph
            surfaces = dream_map.surface_ids(current.get("map", {}))
            ideas = [{**row, "status": "passed", "ownerReply": raw} if row["id"] in passed else
                     _decide(row, picked.get(row["id"], {}), raw, words, edits, graph, surfaces)
                     for row in ideas]
        if edits:
            result = spec.apply({"revision": revision, "reason": f"Record the owner's A reply ({approval})",
                                 "mode": "substantive", "edits": edits}, author="owner")
            revision = result.revision
            ideas = [{**row, "storyId": result.names["$" + row["id"]]} if "$" + row["id"] in result.names else row
                     for row in ideas]
        current = {**current, "choices": {**current.get("choices", {}), **keyed}, "ideas": ideas,
                   "answered": list(dict.fromkeys([*current.get("answered", []), *choices])),
                   "newChoices": [*current.get("newChoices", []), *keyed],
                   "newDirection": list(dict.fromkeys([*current.get("newDirection", []), *notes])),
                   "carry": deferred, "size": size}
        if page:
            store.record(RECORD, current)
            _request(store, revision, current, stage, item["ask"]["delta"],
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
            _request(store, revision, current, "lock", "Review the vision and what is still thin")
        else:
            expand = (stage == "understand" and (action == CONFIRM_NOTE or action == "confirm" and not notes)
                      or stage in {"expand", "lock"} and action != chat.REVISE)
            direction = current["newDirection"] if expand else []
            store.record(RECORD, {**current, "phase": "expand" if expand else "understand",
                                  "newDirection": direction,
                                  "returnToLock": expand and stage == "lock" and (bool(notes) or editing)})
            advance(store, "revise", approval)


def _decide(idea, selection, raw, words, edits, graph, surfaces):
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
        {"op": "add", "name": source + "-reply", "node": {"kind": "dream", "words": words}},
        {"op": "link", "source": source + "-reply", "target": source},
        *({"op": "link", "source": person, "target": source}
          for person in idea["people"] if graph.nodes.get(person, {}).get("kind") == "person"),
    ])
    return {**{key: value for key, value in idea.items() if key != "surface"},
            "status": "accepted", "ownerReply": raw}
