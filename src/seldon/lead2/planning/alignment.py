"""C6/C8/C23: publish A offers and apply explicit owner choices by ID."""

from dataclasses import replace

from seldon.lead2.common import chat
from seldon.lead2.store import SpecStore
from seldon.shared import rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.states import advance

from . import align_expansion, align_questions, align_turn, dream_map, map_view
from .align_turn import settled as settled

RECORD = "lead2_alignment"
CONFIRM_NOTE = "confirm-note"
APPROVE_NOTE = "approve-note"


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
        if answered := current.pop("answered", []):
            current["questions"] = [q for q in current["questions"] if q["id"] not in answered]
            current["map"]["gaps"] = [g for g in current["map"]["gaps"]
                                      if "gap:" + g["id"] not in answered and g.get("sameAs") not in answered]
        if "issues" not in current:
            current["issues"] = [{**g, "issueId": f"legacy-{i}"} for i, g in enumerate(align_questions.open_groups(current))]
        current["questions"] = [g for g in current["issues"] if not g["id"].startswith("gap:")]
        return current
    choices = {f"{row['request']}/{key}": value
               for _, _, row in store.records("approval") if "choices" in row and "size" in row
               for key, value in row["choices"].items()}
    return {"choices": choices} if choices else {}


def facts(current, references):
    handles = {ref: handle for handle, ref in references.items()}
    mapped = current.get("map", {})
    if mapped:
        mapped = {
            "roles": [{**r, "id": handles.get(r["id"], r["id"])} for r in mapped["roles"]],
            "surfaces": mapped["surfaces"],
            "steps": [{"id": t["id"], "label": t["label"], "moment": t["moment"],
                       "role": handles.get(t["role"]), "surface": t.get("surface"), "scope": t.get("scope"),
                       "stories": [handles[s] for s in t.get("stories", []) if s in handles]}
                      for t in mapped["tiles"]],
            "moments": mapped["moments"],
            "idea placements": [{**{k: g[k] for k in ("id", "idea", "moment", "label")},
                                 "role": handles.get(g["role"]), "scope": g.get("scope")}
                                for g in current.get("ghosts", [])],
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
        "Open product questions from the previous offer": align_turn.open_items(current),
        "Open issue IDs by question": {g["id"]: g["issueId"] for g in current.get("issues", [])},
        "Checking explicit Lock with planning note": bool(current.get("pendingLock")),
        "Already challenged, respect the decision": current.get("challenged"),
        "Quality bar": current.get("quality"),
        "Expansion ideas and dispositions": [
            {**{key: value for key, value in row.items()
                if key not in {"storyId", "ownerReply", "ownerSource"}},
             "people": [handles[ref] for ref in row["people"] if ref in handles]}
            for row in current.get("ideas", [])
        ],
    }


def offer(store, snapshot, source, answer, references, chosen_size, current):
    phase = current.get("phase", "understand")
    summary = answer["reason"]
    idea_ids = align_expansion.known_ideas(current)
    effects = answer["note_effect"]
    pending = current.pop("pendingLock", None)
    if (pending and len(effects) == 1 and effects[0]["effect"] == "handoff"
            and all(r["ready"] for r in answer["readiness"])
            and not any(answer.get(k) for k in ("ideas", "questions", "reopenUnderstanding", "placements",
                                                "concerns", "matched_answers", "quality_bar", "ghosts", "named"))):
        advance(store, "aligned", source)
        return _lock(store, SpecStore(store), current, pending, source)
    if pending:
        store.record("approval", {**pending, "effect": "direct", "interpretedBy": source})
    current["noteEffect"] = effects[0] if effects else None
    current["quality"] = answer["quality_bar"] or current.get("quality", [])
    current["readiness"] = next(iter(answer["readiness"]), None)
    if effects and effects[0]["effect"] == "uncertain":
        current["readiness"] = {"ready": False, "why": effects[0]["why"]}
    named = {row["id"]: row for row in current.get("named", [])}
    for row in answer.get("named", []):
        key = row["id"].strip()
        person = row["person"].strip().lstrip("$")
        named[key] = {**row, "id": key, "person": references.get(person, "")}
    current = {**current, "revision": snapshot.revision, "changes": [],
               "named": [{**r, "person": references.get(r["person"], r["person"])} for r in named.values()]}
    if phase == "understand":
        nodes = snapshot.graph.nodes
        mapped, missing = dream_map.bind(answer["map"], references, nodes,
                                         previous=current.get("map", {}), remove=answer.get("remove_map", []))
        ideas = [{**row, "people": list(dict.fromkeys(
            ref for person in row["people"] if (ref := references.get(person, person)) in nodes
        ))} for row in current.get("ideas", [])]
        current = {**current, "phase": phase, "ambition": answer["idea_headline"], "map": mapped,
                   "missingWalks": missing, "ideas": ideas, "build_work": answer.get("build_work", []),
                   "inScope": answer["in_scope"], "settled": [*current.get("settled", []), *answer["settled"]],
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
        current.update(ideas=list(ideas.values()), thin=answer["thin"], returnToLock=False, topics=list(topics.values()))
    changes = align_questions.reconcile(current, answer, current["map"], source)
    current.update(newChoices=[], newDirection=[], moves=align_turn.passage(current, answer, idea_ids, references))
    map_view.bind(current, answer, references, snapshot.graph.nodes, idea_ids, source)
    summary = "\n".join([summary, *changes.values()])
    advance(store, "aligned", source, **({"vision": source} if phase == "understand" else {}))
    request = _request(store, current, phase, summary)
    for key in (missing if phase != "understand" else ()):
        rule_hits.hit(store, "align-topic-coverage", f"{answer['coverageRetry']}/{key}", 2,
                      "ask-owner", source, request=request)


def _reopen(store, revision, source, current, reason):
    # Receipts can create graph revisions during a loop. Count against the
    # understanding revision that was confirmed until the owner intervenes.
    current = {**current, "understandingRevision": current.get("understandingRevision", revision),
               "reopens": current.get("reopens", 0) + 1, "reopenReason": reason, "returnToLock": False}
    if current["reopens"] >= 3:
        advance(store, "aligned", source)
        _request(store, current, "reopen", reason)
    else:
        store.record(RECORD, {**current, "phase": "understand"})
        advance(store, "reopen-understanding", source)


def _request(store, current, stage, summary):
    from .prompts import SIZES

    mapped = current["map"]
    attention = align_turn.attention(current)
    issues = current["issues"]
    groups = list(issues) if stage in {"understand", "expand"} else []
    details = {}
    if stage == "understand":
        # Legacy SVG resolves sameAs directly. Never let an old alias address a reused local handle.
        active = {g["issueId"]: g["id"] for g in issues}
        gaps = [{**g, "sameAs": active[g["issueId"]] if g.get("sameAs") else ""}
                for g in mapped["gaps"] if g.get("issueId") in active]
        details["map"] = {**mapped, "gaps": gaps}
    if stage == "reopen":
        options = ((chat.REVISE, "Revise the understanding", "Update it with the recorded answers."),
                   ("more", "Keep this understanding", "Use the displayed understanding for expansion."))
    elif stage == "understand":
        if not current.get("sizeChosen"):
            size = current["size"]
            others = ((key, key.capitalize(), why) for key, why in SIZES.items() if key != size)
            groups.append(chat.group(chat.SIZE, "Estimated size · Change",
                                     chat.options((size, size.capitalize(), current["sizeReason"]), *others)))
        options = (("confirm", "Confirm and expand", "Use the displayed understanding to explore expansion."),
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
            skip = ("pass", "Pass for now", "Leave it out. You can revisit this idea later.")
            reject = ("reject", "Reject", "Do not propose this again.")
            picks = (accept, skip, reject) if idea["status"] == "proposed" else (skip, reject)
            title = " · ".join(filter(None, (surfaces.get(idea.get("surface", "").strip()), idea["title"])))
            groups.append(chat.group(idea["id"], title, chat.options(*picks)))
        more = ("more", "Explore more ideas", "Ask for another expansion round.")
        revise = (chat.REVISE, "Revisit the understanding", "Review the ambition and user jobs again.")
        options = ((chat.APPROVE, "Lock this vision at A", "Accept the understanding and the ideas you added."),
                   (APPROVE_NOTE, "Lock as shown + planning note", "Send instructions to planning. Changes need a fresh agreement."),
                   more, revise) if stage == "lock" else (
                   ("review", "Review the vision", "Review the agreed scope and what is still thin."),
                   more, revise)
        if stage == "lock" and (any(q.get("material") for q in issues)
                                or current.get("readiness") and not current["readiness"]["ready"]):
            groups = [*issues, *groups]
            options = (revise, more)
    actions = chat.options(*options)
    for option in actions:
        if option["id"] in {CONFIRM_NOTE, APPROVE_NOTE}:
            option["note"] = True
    assumed = [{**g, "id": align_questions.question_id(g["id"])}
               for g in issues if g.get("assumed")] if stage == "lock" else []
    current["reason"] = summary
    current.pop("questions", None)
    alignment = store.record(RECORD, current)
    return chat.request(store, "A", current["revision"],
                        [*groups, chat.group(chat.ROUND, "How should we continue?", actions)],
                        proposal=align_turn.proposal(current, stage),
                        summary=align_turn.progress(current, stage, summary, attention),
                        size=current["size"], alignStage=stage, alignment=alignment,
                        details=details, assumed=assumed)


def _lock(store, spec, current, receipt, source=None):
    revision = receipt["subject"]["lead2_revision"]
    if source:
        receipt.update(visionNote=current["newDirection"], interpretedBy=source)
    approval = store.record("approval", {**receipt, "effect": "approve"})
    spec.bind_decision("A", revision, approval)
    store.record(RECORD, current)
    event = "approve-small" if current["size"] in {"micro", "small"} else "approve"
    advance(store, event, approval, A=approval, leadPlan=None)
    if event == "approve-small":
        rule_hits.hit(store, "stack-size-route", approval, 1, "plan-without-separate-stack", approval)


def reply(store, spec, cursor, item, envelope, words, picked):
    ref, subject = cursor.decision, item["subject"]
    stage = subject.get("alignStage", "legacy")
    current = state(store)
    action = picked.get(chat.ROUND, {}).get("optionId")
    notes = [envelope.get("words"), picked.get(chat.ROUND, {}).get("text")]
    choices = {key: row for key, row in picked.items() if key.startswith(("q", "gap:"))}
    size = picked.get(chat.SIZE, {}).get("optionId", subject["size"])
    if size == "other":
        notes.append(picked[chat.SIZE]["text"])
        size = subject["size"]
    elif chat.SIZE in picked:
        current["sizeChosen"] = True
    notes = list(dict.fromkeys(filter(None, notes)))
    receipts = [align_questions.display(row) + ("" if row["text"] else f" — {row['meaning']}")
                for row in choices.values()]
    ideas = current.get("ideas", [])
    editing = any(picked.get(row["id"], {}).get("optionId") == "other"
                  or row["status"] == "editing" and row["id"] not in picked for row in ideas)
    explicit = (stage == "lock" and action in {chat.APPROVE, APPROVE_NOTE} and not editing
                and not choices and not any(row["id"] in picked for row in ideas))
    revision = subject["lead2_revision"]
    with store.transaction():
        if store.cursor().decision != ref or spec.snapshot().revision != revision:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"],
                                          "effect": "approve" if explicit and not notes else "direct"})
        receipt = dict(request=ref, subject=subject, words=raw, userWords=raw, size=size,
                       scripted=store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
                       choices=choices, changes=[*notes, *receipts])
        store.cursor(replace(cursor, decision=None, failure=""))
        current.update(previous=ref, trigger=raw, size=size, moves=[], noteEffect=None, revised=True)
        current.pop("questions", None)
        if explicit:
            if not notes:
                return _lock(store, spec, current, receipt)
            current.update(pendingLock=receipt, newDirection=notes, phase="expand", returnToLock=True)
            store.record(RECORD, current)
            return advance(store, "revise", raw)
        approval = store.record("approval", {**receipt, "effect": "direct"})
        edits = []
        if notes or receipts:
            edits.append({"op": "add", "name": "$direction",
                          "node": {"kind": "dream", "words": "\n".join([*notes, *receipts])}})
        if stage in {"expand", "lock"}:
            graph = spec.snapshot(revision).graph
            surfaces = dream_map.surface_ids(current.get("map", {}))
            if any(picked.get(row["id"], {}).get("optionId") == "accept" for row in ideas):
                edits.append({"op": "add", "name": "$reply", "node": {"kind": "dream", "words": words}})
            ideas = [_decide(row, picked.get(row["id"], {}), raw, edits, graph, surfaces)
                     for row in ideas]
        if edits:
            result = spec.apply({"revision": revision, "reason": f"Record the owner's A reply ({approval})",
                                 "mode": "substantive", "edits": edits}, author="owner")
            revision = result.revision
            ideas = [{**row, "storyId": result.names["$" + row["id"]]} if "$" + row["id"] in result.names else row
                     for row in ideas]
        align_questions.record(current, choices, ref, raw, subject["lead2_revision"])
        current.update(revision=revision, ideas=ideas,
                       changes=[f"{r['status'].capitalize()} · {r['title']}" for r in ideas if r.get("ownerReply") == raw],
                       newDirection=list(dict.fromkeys([*current.get("newDirection", []), *notes])))
        required = [g for g in current["issues"] if g.get("material")]
        confirm = action in {"confirm", CONFIRM_NOTE}
        if (stage == "understand" and not notes and current["issues"]
                and ((choices and not action) or (confirm and required))):
            remaining = required or current["issues"]
            reason = "Before Expand I still need " + " · ".join(g["question"] for g in remaining)
            current["changes"] = ["Saved · " + row["label"] for row in choices.values()]
            return _request(store, current, stage, reason)
        if stage in {"expand", "lock"} and action in {"review", chat.APPROVE, APPROVE_NOTE, None} and not (
            notes or editing or choices
        ):
            return _request(store, current, "lock", "Review the vision and remaining uncertainties.")
        if stage == "reopen":
            keep = action == "more" and not notes
            if keep:
                current.pop("reopenReason", None)
                current.update(newChoices=[], newDirection=[])
            current.update(phase="expand" if keep else "understand", reopens=0)
        else:
            expand = (stage == "understand" and confirm or stage in {"expand", "lock"} and action != chat.REVISE)
            current.update(phase="expand" if expand else "understand",
                           returnToLock=expand and stage == "lock" and action != "more")
        store.record(RECORD, current)
        advance(store, "revise", approval)


def _decide(idea, selection, raw, edits, graph, surfaces):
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
    edits.extend([
        {"op": "add", "name": source, "node": {"kind": "story", "title": idea["title"],
                                              "story": idea["story"], "priority": "should", "surface": surface}},
        {"op": "link", "source": "$reply", "target": source},
        *({"op": "link", "source": person, "target": source}
          for person in idea["people"] if graph.nodes.get(person, {}).get("kind") == "person"),
    ])
    return {**{key: value for key, value in idea.items() if key != "surface"},
            "status": "accepted", "ownerReply": raw}
