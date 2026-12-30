"""C6/C8/C23: publish A offers and apply explicit owner choices by ID."""

from copy import deepcopy
from dataclasses import replace

from seldon.lead2.common import chat
from seldon.lead2.store import SpecStore
from seldon.shared import rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.states import advance

from . import align_expansion, align_questions, align_reply, align_turn, brownfield, dream_map, map_view, revisions
from .align_turn import settled as settled

RECORD = "lead2_alignment"
CONFIRM_NOTE = "confirm-note"
APPROVE_NOTE = "approve-note"


def legacy_offer(item):
    subject = item["subject"]
    return item["gate"] == "A" and "size" in subject and "alignment" not in subject


def refresh_legacy_offer(store, cursor):
    with store.transaction():
        if store.cursor().decision == cursor.decision:
            advance(store, "revise", cursor.decision, decision=None, failure="")


def state(store):
    records = store.records(RECORD)
    if records:
        current = records[-1][2]
        if store.cursor().state == "ALIGN":
            sources = {r["trigger"]: r["replySource"] for _, _, r in records if r.get("replySource")}
            offers = {ref: row for ref, _, row in records}
            current["conversation"] = [
                (ref, sources.get(ref), r, offers[store.read(r["request"])["subject"]["alignment"]])
                for ref, _, r in store.records("user_words") if "ownerWords" in r]
        if current.get("lockedBy"):
            current["thin"] = [*current.get("thin", []), *current.get("unresolved", []),
                               *current.get("deferred", [])]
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


def _conversation(current, handles, decisions):
    picks = {(row.get("receipt"), row["group"]): key for key, (_, row) in decisions.items()}
    for ref, source, reply, offer in current.pop("conversation", []):
        said = [m["text"] for m in offer.get("moves", []) if m["kind"] != "challenge"]
        lines = [handles.get(source, "Turn"), "Planner · " + " ".join([*said, offer["reason"]]), "Owner"]
        attached = current.get("pendingLock", {}).get("userWords") == ref
        if not attached:
            for row in reply["picks"]:
                lines.append(picks.get((ref, row["group"])) or f"{row['group']} · {align_questions.display(row)}")
        if reply["ownerWords"] and not any(p["group"] == chat.ROUND and p["text"] == reply["ownerWords"]
                                           for p in reply["picks"]):
            lines.append(reply["ownerWords"])
        if ref == current.get("synthesisThrough"):
            lines.append("Current synthesis written here.")
        yield "\n".join(lines)


def facts(current, references):
    handles = {ref: handle for handle, ref in references.items()}
    mapped = current.get("map", {})
    if mapped:
        active = {g["issueId"] for g in current.get("issues", [])}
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
            "gaps": {g["id"]: g["label"] for g in mapped["gaps"]
                     if not g.get("sameAs") and g.get("issueId") in active},
            "links": [r["id"] for r in mapped["links"]],
            "outOfScope": {r["id"]: r["label"] for r in mapped["outOfScope"]},
        }
    decisions = align_questions.decisions(current)
    latest = handles.get(current.get("replySource")) if current.get("previous") else "brief"
    return {
        "Earlier replies": "\n\n".join(_conversation(current, handles, decisions)),
        "Product understanding": ({"ambition": current["ambition"], "priorities": current["settled"],
                                   "quality": current["quality"], "open decisions": current.get("openDecisions", []),
                                   "walks": mapped, "in_scope": current["inScope"], "uses": current.get("uses", [])}
                                  if "ambition" in current else None),
        "People still missing a walk on a product surface": [
            handles[ref] for ref in current.get("missingWalks", []) if ref in handles
        ],
        "Concerns already raised": {f"concern-{i}": [r["text"], r["evidence"]]
                                    for i, r in enumerate(current.get("challenges", []), 1)},
        "Questions for later": {g["id"]: [g["question"], g["why"]]
                                for g in current.get("laterQuestions", [])},
        "Recorded product answers": {key: align_questions.receipt(row)
                                     for key, (_, row) in decisions.items()},
        "Newly answered product choices": [key for key, (receipt, _) in decisions.items()
                                           if receipt in current.get("newChoices", [])],
        "Named by the owner": [
            dict(id=r["id"], kind=r["kind"], quote=r["quote"], person=handles.get(r["person"]))
            for r in current.get("named", [])],
        "Not placed yet. Which features cover each item?":
            {r["id"]: r["quote"] for r in current.get("named", []) if r.get("unplaced")},
        "Latest owner message ID": latest,
        "Latest owner direction": bool(current.get("newDirection")),
        "Why understanding reopened": current.get("reopenReason"),
        "Open product questions from the previous offer": align_turn.open_items(current),
        "Open issue IDs by question": {g["id"]: g["issueId"] for g in current.get("issues", [])},
        "Checking explicit Lock with planning note": bool(current.get("pendingLock")),
        "Offered choices": [{k: g[k] for k in ("id", "default", "options")} for g in current.get("issues", [])],
        "Map corrections": list(current.get("corrections", {})),
        "Coverage to review": [r for r in current.get("topics", []) if r["id"] != "core"],
        "Expansion ideas and dispositions": [
            {**{key: value for key, value in row.items()
                if key not in {"storyId", "ownerReply", "ownerSource", "direction"}},
             "people": [handles[ref] for ref in row["people"] if ref in handles]}
            for row in current.get("ideas", [])
        ],
    }


def offer(store, snapshot, source, answer, references, chosen_size, current):
    # The correction path reuses this input after rolling back a failed draft.
    current = deepcopy(current)
    phase = current.get("phase", "understand")
    summary = answer["reason"]
    effects = answer["note_effect"]
    pending = current.pop("pendingLock", None)
    intent = answer.get("lock_intent")
    if current.get("newDirection") and intent in {"stated", "withdrawn"}:
        current["lockIntent"] = intent == "stated"
        if current["lockIntent"] and phase == "expand":
            current["returnToLock"] = True
    readiness = answer["readiness"]
    # Lock the displayed offer. A handoff can restate it without proposing another decision.
    if (pending and effects and all(row["effect"] == "handoff" for row in effects)
            and intent != "withdrawn" and all(row["ready"] for row in readiness)
            and not answer["reopenUnderstanding"] and not answer["questions"]
            and not answer["revisions"]
            and not answer.get("owner_alerts")
            and all(row["features"] for row in answer.get("step_coverage", []))
            and not set(answer["thin"]).difference(current.get("plannerRisks", []))):
        advance(store, "aligned", source)
        return _lock(store, SpecStore(store), current, pending, source)
    if pending:
        store.record("approval", {**pending, "effect": "direct", "interpretedBy": source})
        spec = SpecStore(store)
        align_reply.apply_picks(spec, current, store.read(pending["userWords"]))
        snapshot = spec.snapshot()
    if current.get("newDirection") and not (pending or current.get("reopenReason")):
        snapshot = align_reply.interpret(store, current, snapshot, answer)
    current["noteEffect"] = effects[0] if effects else None
    rows, questions, links = revisions.present(answer, current, source)
    current.setdefault("revisions", []).extend(rows)
    dialogue = {**answer, "questions": [*questions, *answer["questions"]],
                "matched_answers": [*answer["matched_answers"], *links]}
    if questions and current.get("previous"):
        # A proposed reversal is a question against the last offer, never a replacement draft.
        current.update(revision=snapshot.revision, moves=[], newChoices=[], newDirection=[])
        align_questions.reconcile(current, {**dialogue, "map": {}, "remove_map": []}, current["map"], source)
        advance(store, "aligned", source)
        return _request(store, current, phase, summary)
    latest = current.get("trigger", "brief")
    if answer["synthesis"] and (current.get("synthesisThrough") != latest or answer.get("story_edits")):
        intent = answer["synthesis"][0]
        current.update(ambition=intent["outcome"], quality=intent["quality"], settled=intent["priorities"],
                       openDecisions=intent["open_decisions"], synthesisBy=source,
                       synthesisFrom=current.get("synthesisBy"), synthesisThrough=latest)
    elif "ambition" not in current:
        current.update(ambition="", quality=[], settled=[])
    current.update(inScope=answer.get("in_scope") or current.get("inScope", []),
                   uses=answer.get("uses") or current.get("uses", []))
    current["readiness"] = next((r for r in readiness if not r["ready"]), next(iter(readiness), None))
    if effects and effects[0]["effect"] == "uncertain":
        current["readiness"] = {"ready": False, "why": effects[0]["why"]}
    named = {(row["kind"], row["id"]): row for row in current.get("named", [])}
    prior_ids = {key for (kind, key), row in named.items() if kind == "step" and not row.get("unplaced")}
    for row in answer.get("named", []):
        key = row["kind"], row["id"].strip()
        if row["kind"] == "question" and current.get("previous"):
            if not current.get("newDirection") or (row["source"] and
                    references.get(row["source"]) != current.get("replySource")):
                continue
        named[key] = {**named.get(key, {}), **row, "source": latest, "id": key[1],
                      "person": references.get(row["person"].strip().lstrip("$"), "")}
    current = {**current, "revision": snapshot.revision,
               "named": [{**r, "person": references.get(r["person"], r["person"])} for r in named.values()]}
    changed = current.get("newChoices") or current.get("newDirection") or answer.get("story_edits")
    reopen = answer.get("reopenUnderstanding", "").strip() if changed else ""
    if phase == "understand":
        nodes = snapshot.graph.nodes
        mapped, missing = dream_map.bind(answer["map"], references, nodes,
                                         previous=current.get("map", {}), remove=answer.get("remove_map", []))
        ideas = [{**row, "people": list(dict.fromkeys(
            ref for person in row["people"] if (ref := references.get(person, person)) in nodes
        ))} for row in current.get("ideas", [])]
        current = {**current, "phase": phase, "map": mapped, "missingWalks": missing, "ideas": ideas,
                   "productName": answer["product_name"],
                   "build_work": answer["build_work"] or current.get("build_work", []),
                   "size": chosen_size or answer["size"], "sizeReason": answer["size_reason"],
                   "impossibleSizes": answer["impossible_sizes"]}
        if reason := current.pop("reopenReason", ""):
            summary = f"{reason}\n\n{summary}"
        else:
            current.update(understandingRevision=snapshot.revision, reopens=0)
    elif not reopen:
        missing = align_expansion.expand(current, answer, source, references, snapshot.graph.nodes)
        if missing and "coverageRetry" not in answer:
            raise Mismatch("topics", "\n".join(align_expansion.feedback(missing)))
        phase = "lock" if current.pop("returnToLock", False) else "expand"
    changes = align_questions.reconcile(current, dialogue, current["map"], source)
    idea_ids = align_expansion.known_ideas(current)
    current["moves"] = align_turn.passage(current, answer, idea_ids, references, prior_ids)
    map_view.bind(current, answer, references, snapshot.graph, idea_ids, source)
    if reopen:
        return _reopen(store, snapshot.revision, source, current, reopen)
    current.pop("replySource", None)
    current.update(newChoices=[], newDirection=[], corrections={})
    advance(store, "aligned", source)
    request = _request(store, current, phase, summary, changes.values())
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


def _request(store, current, stage, summary, changes=()):
    from .prompts import SIZES

    mapped = current["map"]
    prior = set(current.get("deferred", []))
    survey = brownfield.latest(store)
    if survey and not survey["sources"] and not survey["status"]["working"]:
        warning = "Project not inspected during the initial survey. Check the existing files before relying on this plan."
        if not current.get("readiness") or current["readiness"]["ready"]:
            current["readiness"] = {"ready": False, "why": warning}
        current["ownerAlerts"] = list(dict.fromkeys([*current.get("ownerAlerts", []), warning]))
        changes = [warning, *changes]
    align_turn.review(current)
    attention = align_turn.attention(current)
    if stage != "lock":
        changes = [*changes, *("Deferred · " + line for line in current["deferred"] if line not in prior)]
    issues = current["issues"]
    groups = [g for g in issues if stage != "reopen" and not (stage == "lock" and g.get("assumed"))]
    nodes = SpecStore(store, readonly=True).snapshot(current["revision"]).graph.nodes
    details = {"corrections": map_view.corrections(current, nodes)}
    rows = current.pop("revisions", [])
    if current.get("previous"):
        prior = store.read(store.read(current["previous"])["subject"]["alignment"])
        rows += revisions.comparison("Scope", prior["inScope"], current["inScope"])
    if rows:
        details["changes"] = {revisions.HEADING: rows}
        current.setdefault("changes", []).extend(r["title"] for r in rows)
    if not current.get("previous"):
        opening = store.read(store.cursor().kickoff).get("handoff", {})
        if opening.get("notices"):
            details["notices"] = opening["notices"]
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
            others = ((key, key.capitalize(), why) for key, why in SIZES.items()
                      if key != size and key not in current.get("impossibleSizes", []))
            groups.append(chat.group(chat.SIZE, "Estimated size · Change",
                                     chat.options((size, size.capitalize(), current["sizeReason"]), *others)))
        options = (("confirm", "Confirm and expand", "Carry optional unanswered items forward for review."),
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
            if idea["status"] == "editing":
                accept = ("accept", "Add the original idea without the edit", idea["story"])
            title = " · ".join(filter(None, (surfaces.get(idea.get("surface", "").strip()), idea["title"])))
            groups.append(chat.group(idea["id"], title, chat.options(accept, skip, reject)))
        more = ("more", "Explore more ideas", "Ask for another expansion round.")
        revise = (chat.REVISE, "Revisit the understanding", "Review the ambition and user jobs again.")
        options = (more, revise)
        if stage == "expand":
            options = (("review", "Review the vision", "Review the agreed scope and what is still thin."),
                       *options)
        else:
            lock = align_turn.approval_label(any(align_turn.owner_items(current)))
            options = ((chat.APPROVE, lock, "Keep unanswered questions open and include only chosen ideas."),
                       (APPROVE_NOTE, lock + " + a note", "Changes need a fresh agreement."),
                       *options)
            if any(g["id"].startswith("idea:") for g in groups):
                options = (*options, ("review", "Review with changes", "Review your choices."))
    actions = chat.options(*options)
    for option in actions:
        if option["id"] in {CONFIRM_NOTE, APPROVE_NOTE}:
            option["note"] = True
    assumed = [{**g, "id": align_questions.question_id(g["id"])}
               for g in issues if g.get("assumed")] if stage == "lock" else []
    current["round"] = current.get("round", 0) + 1
    current["reason"] = summary
    current.pop("questions", None)
    proposal = align_turn.proposal(current, stage)
    vision = dict(product_name=current.get("productName"), idea_headline=current["ambition"], vision=proposal)
    alignment = store.record(RECORD, {**current, "answer": vision})
    store.cursor(replace(store.cursor(), vision=alignment))
    return chat.request(store, "A", current["revision"],
                        [*groups, chat.group(chat.ROUND, "How should we continue?", actions)],
                        proposal=proposal,
                        summary=align_turn.progress(current, stage, summary, [*attention, *changes]),
                        size=current["size"], alignStage=stage, alignment=alignment,
                        details=details, assumed=assumed)


def _lock(store, spec, current, receipt, source=None):
    revision = receipt["subject"]["lead2_revision"]
    if source:
        receipt.update(visionNote=current["newDirection"], interpretedBy=source)
    approval = store.record("approval", {**receipt, "effect": "approve"})
    spec.bind_decision("A", revision, approval)
    event = "approve-small" if current["size"] in {"micro", "small"} else "approve"
    advance(store, event, approval, A=approval, leadPlan=None)
    if event == "approve-small":
        rule_hits.hit(store, "stack-size-route", approval, 1, "plan-without-separate-stack", approval)


def reply(store, spec, cursor, item, envelope, words, picked):
    ref, subject = cursor.decision, item["subject"]
    stage = subject.get("alignStage", "legacy")
    current = store.read(subject["alignment"])
    action = picked.get(chat.ROUND, {}).get("optionId")
    corrections = {key: row["text"] for key, row in picked.items() if key in item["ask"].get("corrections", {})}
    current["corrections"] = corrections
    day = [g for g in item["ask"]["groups"] if g["id"].startswith("day:") and g["id"] in picked]
    current["issues"].extend(dict(g, issueId=f"{ref}/{g['id']}") for g in day)
    choices = {key: row for key, row in picked.items() if key.startswith(("q", "gap:", "day:"))}
    notes = [envelope.get("words"), *corrections.values(), picked.get(chat.ROUND, {}).get("text")]
    notes.extend(row["text"] for key, row in picked.items()
                 if key.startswith("idea:") and row["optionId"] != "other")
    size = picked.get(chat.SIZE, {}).get("optionId", subject["size"])
    notes.append(picked.get(chat.SIZE, {}).get("text"))
    if size == "other":
        size = subject["size"]
    elif chat.SIZE in picked:
        current["sizeChosen"] = True
    notes = list(dict.fromkeys(filter(None, notes)))
    directions = [*notes, *(align_questions.receipt(row) for row in choices.values())]
    notes.extend(row["text"] for row in choices.values() if row["optionId"] != "other" and row["text"])
    ideas = current.get("ideas", [])
    editing = any(picked.get(row["id"], {}).get("optionId") == "other" for row in ideas)
    explicit = stage == "lock" and action in {chat.APPROVE, APPROVE_NOTE} and not editing and not day
    revision = subject["lead2_revision"]
    with store.transaction():
        if store.cursor().decision != ref or spec.snapshot().revision != revision:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"],
                                          "effect": "approve" if explicit and not notes else "direct"})
        receipt = dict(request=ref, subject=subject, words=raw, userWords=raw, size=size,
                       scripted=store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
                       choices=choices, changes=directions)
        store.cursor(replace(cursor, decision=None, failure=""))
        current.update(previous=ref, trigger=raw, size=size, moves=[], changes=[], noteEffect=None,
                       revised=True, replySource=None)
        current.pop("questions", None)
        if explicit:
            if not notes:
                return _lock(store, spec, current, receipt)
            current.update(pendingLock=receipt, newDirection=notes, phase="expand", returnToLock=True,
                           lockIntent=True)
            store.record(RECORD, current)
            return advance(store, "revise", raw)
        approval = store.record("approval", {**receipt, "effect": "direct"})
        align_reply.apply(spec, current, picked, words, revision, directions)
        current.update(newDirection=list(dict.fromkeys([*current.get("newDirection", []), *notes])))
        required = [g for g in current["issues"] if g["id"] in current.get("blockers", [])]
        confirm = action in {"confirm", CONFIRM_NOTE}
        if (stage == "understand" and not notes and current["issues"]
                and ((choices and not action) or (confirm and required))):
            remaining = required or current["issues"]
            reason = "Before Expand I still need " + " · ".join(g["question"] for g in remaining)
            current["changes"] = ["Saved · " + row["label"] for row in choices.values()]
            return _request(store, current, stage, reason)
        if stage == "understand" and confirm:
            for issue in current["issues"]:
                if not issue.get("material"):
                    issue["carriedBy"] = raw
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
                           returnToLock=expand and (stage == "lock" and action != "more"
                                                    or action == "review"))
        store.record(RECORD, current)
        advance(store, "revise", approval)
