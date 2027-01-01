"""C8/C10/C23: edit the living spec against the owner's displayed release."""

from dataclasses import replace

from seldon.shared import decisions, inference
from seldon.lead2.common import beads, chat, inbox, owner_decisions
from seldon.lead2.common.delivery_plan import completed_numbers, covered, place, wave_number
from seldon.lead2.common.field_access import access_fields, access_ids
from seldon.lead2.common.views import planning_facts, scope_review
from seldon.lead2.store.graph import Delta, edited
from .planner_check import plan_access, resolve, validate
from seldon.shared.states import advance, LEAD2_READY
from seldon.shared.schema import REFS, TEXT, choice, obj
from seldon.lead2.build.build_brief import question


def direction(store, ref):
    receipt = store.read(ref) if ref else {}
    return receipt if "originState" in receipt.get("subject", {}) else None


def approved_change(store, spec, snapshot):
    ref = spec.decision("scope", snapshot.revision)
    return store.read(ref)["subject"].get("change") if ref else None


def finished_deliveries(store):
    cursor = store.cursor()
    finished = completed_numbers(store, store.read(cursor.checkin)) if cursor.checkin else set()
    receipt = direction(store, cursor.requestedChange)
    if receipt and receipt.get("continuation") == "now" and (point := receipt["subject"].get("point")):
        job = store.read(store.read(point)["source"])["mission"]
        prior = store.read(job["plan"])["build_order"]
        finished.update(wave_number(i, prior[i - 1]) for i in covered(job))
    return finished


def proposal_plan(store, before, graph, revision, source, answer, refs, rows=None, pending=None):
    cursor = store.cursor()
    plan = store.read(pending or cursor.leadPlan)
    original = [dict(row, number=wave_number(i, row)) for i, row in enumerate(plan["build_order"], 1)]
    finished = finished_deliveries(store)
    closed = [row for row in original if row["number"] in finished]
    order = resolve(answer.get("build_order", []), refs)
    if order:
        available = {row["number"] for row in original} - finished
        next_number = max(wave_number(i, row) for _, _, old in store.records("lead2_plan")
                          for i, row in enumerate(old["build_order"], 1)) + 1
        remaining = []
        for row in order:
            number = row["number"]
            if number in finished:
                continue
            if not number:
                number, next_number = next_number, next_number + 1
            elif number not in available:
                inference.correct(store, source, answer,
                                  ["Use each remaining delivery number once, or 0 for a new one."])
            available.discard(number)
            remaining.append(dict(row, number=number, access=access_ids(row)))
        order = closed + remaining
        errors = []
        access = plan_access({}, dict(answer, build_order=remaining), refs, errors)
        fields = access_fields({"access": access})
        errors.extend(f"Access {key} must name live promise IDs." for key, row in fields.items()
                      if any(graph.nodes.get(ref, {}).get("kind") != "promise"
                             for ref in row.get("promises", [])))
        if not order:
            errors.append("Keep a delivery for the remaining product.")
        inference.correct(store, source, answer, errors)
        plan["build_work"] = answer["build_work"]
    else:
        start = store.read(cursor.checkin)["through"] + 1 if cursor.checkin else 1
        order = place(graph, original, start, before)
        fields = access_fields(plan)
    # Live access is linked to live outcomes. Completed delivery records retain their original prose.
    fields = {key: dict(row, id=key, promises=[ref for ref in row.get("promises", []) if ref in graph.nodes])
              for key, row in fields.items()
              if not row.get("promises") or any(ref in graph.nodes for ref in row["promises"])}
    closed_by_number = {row["number"]: row for row in closed}
    order = [closed_by_number[row["number"]] if row["number"] in finished else dict(row,
             stories=[ref for ref in row["stories"] if ref in graph.nodes],
             access=[key for key in row.get("access", []) if key in fields],
             after=[ref for ref in row.get("after", []) if ref in graph.nodes or ref in fields])
             for row in order]
    # These are B's historical explanations, not a second current specification.
    for key in ("choices", "inScope", "uses", "updates", "later_ideas", "open", "delivery_issues",
                "access_warnings", "first", "effort", "prices"):
        plan.pop(key, None)
    plan.update(source=source, build_order=order, access=list(fields.values()),
                investigations={ref: why for ref, why in plan.get("investigations", {}).items()
                                if ref in graph.nodes},
                required_proof=[ref for ref, node in graph.nodes.items()
                                if node["kind"] == "promise" and not node.get("timing")],
                required_proof_revision=revision)
    if rows:
        plan["beads"] = rows
    return store.record("lead2_plan", plan)


def owner_words(store, receipt):
    words = []
    while receipt:
        words.append(store.read(receipt["userWords"])["words"])
        previous = receipt.get("previousDirection")
        receipt = store.read(previous) if previous else None
    return words[::-1]


def _direct(store, spec, before, source, *, change=None, approval=None, old_plan=None,
            rows=None, condition_promises=(), notes=()):
    snapshot = spec.snapshot()
    revision = snapshot.revision
    answer = store.read(source)["answer"] if source else {}
    action = "build" if approval else answer.get("build_action", "build")
    request = {}
    if change:
        receipt = store.read(change)
        subject = receipt["subject"]
        if action == "answer" and not approval:
            if receipt.get("continuation"):
                store.record("lead2_direction_notice", dict(revision=revision, text=
                             "Continue is still open. " + answer["reason"]))
            return advance(store, "keep-" + subject["originState"], source,
                           requestedChange=None, decision=None, failure="")
        walk = store.read(subject["walk"])
        updates = {}
        if receipt.get("continuation") == "now" and subject.get("point"):
            from seldon.lead2.walk.engine import continue_handoff

            raw = receipt["userWords"]
            updates["checkin"] = continue_handoff(store, subject["point"], raw, store.read(raw)["words"])
        elif receipt.get("continuation") == "after-check" and subject.get("point"):
            store.record("lead2_demo_continuation", dict(change=change, revision=revision,
                         promises=list(condition_promises), condition=receipt["condition"],
                         point=subject["point"]))
        elif receipt.get("continuation"):
            store.record("lead2_direction_notice", dict(revision=revision,
                         text="Continue is still open because this demonstration has no delivery handoff."))
        advance(store, "build-change", approval or source, decision=None, requestedChange=None,
                leadReturn=walk["source"], candidate=walk["candidate"], failure="", **updates)
        action = "build"
        request = dict(change=change, notes=list(notes))
    elif approval:
        from seldon.lead2.build.build_tasks import directions_for

        cursor = store.cursor()
        last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
        _, inherited = directions_for(store, before.revision, last)
        if inherited:
            request = dict(inherited, notes=list(dict.fromkeys([*inherited["notes"], *notes])))
        if before.revision != revision and old_plan and beads.capacity():
            beads.revise(store, old_plan, before, snapshot)
    if not source:
        return
    if action == "stop":
        return decisions.stop(store, answer["reason"])
    advice = dict(source=store.cursor().leadReturn, revision=revision, option=action,
                  words=answer["reason"], planner=source, **request)
    if rows is not None:
        advice["beads"] = rows
    store.record("lead2_build_direction", advice)


def propose(store, spec, before, source, answer, context, pending):
    if candidates := answer.get("which_promise"):
        options = []
        for handle in dict.fromkeys(candidates):
            key = context["references"].get(handle.strip().lstrip("$"))
            node = before.graph.nodes.get(key, {})
            if node.get("kind") != "promise":
                inference.correct(store, source, answer, ["Use displayed promise refs in which_promise."])
            options.append((key, node["result"], "Apply your direction to this outcome."))
        return chat.request(store, "Build blocker", before.revision, [
            chat.group(chat.ROUND, "Which outcome did you mean?", chat.options(*options))],
            proposal="\n".join(context["requests"].values()), summary="Clarify scope",
            source=store.cursor().leadReturn, clarify=True)
    change = store.cursor().requestedChange
    words = context["requests"].get(change)
    proposed = before
    draft = before if not before.accepted else None
    if draft:
        before = spec.snapshot()

    def apply(edits, owner_answer, reply=words):
        nonlocal proposed
        batch = list(edits)
        base = (draft or before).graph
        dropped = [row["id"] for row in edits if row["op"] == "retire"
                   and base.nodes.get(row["id"], {}).get("kind") == "promise"]
        if dropped:
            graph, _ = edited(base, {"edits": edits})
            # A retired promise must not leave its old test in the builder's checklist.
            for key in sorted({key for ref in dropped for key in base.follow(ref)} & graph.nodes.keys()):
                if graph.nodes[key]["kind"] in {"check", "walk"} and not any(
                        graph.nodes[k]["kind"] == "promise" for k in graph.follow(key, upstream=True)):
                    batch.append(dict(op="retire", id=key))
        result = spec.apply({"revision": before.revision, "mode": "scope-proposal",
                             "reason": answer["reason"], "edits": batch},
                            author="planner", owner_answer=owner_answer, draft=draft, reply=reply)
        proposed = spec.snapshot(result.revision)
        return proposed.graph, result.names

    refs, _, _, errors = validate(answer, context, apply)
    inference.correct(store, source, answer, errors)
    if proposed is draft and words:
        # Advice without new spec edits still belongs to the pending offer.
        apply([dict(op="add", name=None, node=dict(kind="dream", words=words))], change, reply=None)
    rows = beads.resolve(answer["beads"], refs) if "beads" in answer else None
    if proposed.accepted and (not context["requests"] or answer.get("build_action") in ("answer", "stop", "qa")):
        inbox.record(store, source, context, answer, refs, proposed.revision)
        return _direct(store, spec, before, source, change=change, rows=rows)
    plan = proposal_plan(store, (draft or before).graph, proposed.graph, proposed.revision,
                         source, answer, refs, rows, pending.get("proposed_plan"))
    review = scope_review(before.graph, proposed.graph, answer["scope_changes"], refs, release=bool(change),
                          draft=draft, previous=pending.get("scope_updates"))
    review["summarized"] = sorted(review["summarized"])
    store.record("lead2_scope_candidate", dict(revision=proposed.revision, parent=before.revision,
                 change=change, source=source, plan=plan, rows=rows, review=review,
                 requests=context["requests"], input_revision=context["revision"], refs=refs))


def repair_feedback(store, parent, change):
    drafts = store.records("lead2_scope_candidate")
    if drafts:
        ref, _, draft = drafts[-1]
        if draft["parent"] == parent and draft["change"] == change:
            return next((row["findings"] for _, _, row in reversed(store.records("lead2_scope_repair"))
                         if row["candidate"] == ref), None)


def review_pending(store, provider, spec):
    """Review the complete draft before anyone can answer a card about it."""
    cursor = store.cursor()
    if cursor.decision or cursor.state not in (LEAD2_READY, "L2-SPEC"):
        return False
    drafts = store.records("lead2_scope_candidate")
    if not drafts:
        return False
    ref, _, draft = drafts[-1]
    before, proposed = spec.snapshot(), spec.snapshot(draft["revision"])
    if draft["parent"] != before.revision or draft["change"] != cursor.requestedChange:
        return False
    binding = {"scope": proposed.revision, "candidate": ref}
    if any(row.get("binding") == binding for _, _, row in store.records("answer")):
        return False
    from . import thread
    from seldon.shared.processes import reconcile_call

    change = draft["change"]
    direction = store.read(change) if change else {}
    opening = store.read(cursor.kickoff)["words"]
    old, _, _ = planning_facts(before.graph, opening)
    new, _, _ = planning_facts(proposed.graph, opening)
    review = question("REVIEW", obj(disposition=choice("ask", "directed", "repair"),
                                    findings=dict(REFS, description="Corrections when disposition is repair; "
                                                  "otherwise return []."),
                                    reason=TEXT, condition_promises=REFS),
        "Compare the complete accepted agreement and proposed result, including every check and link, "
        "against the owner's exact intervening directions. The current specification governs the plan. "
        "Repair stale remaining delivery prose, dependencies or access that contradict it; correcting "
        "the plan to follow already agreed scope is directed and needs no owner choice. "
        "Finished stages are historical. "
        "Check remaining stages and access against every live obligation, including prerequisites. "
        "Repair plan work missing from the proposed specification; new product commitments belong "
        "in the spec. "
        "Choose directed only when spec changes follow the owner instructions, plan changes follow the spec, "
        "all unrelated commitments and checks survive, and no new owner decision "
        "is needed. Explicitly requested removal of a product promise is directed if no other consequence "
        "needs a decision. A new choice, unapproved tradeoff or loss, larger scope, increased cost, access, "
        "risk, deletion of data or publication requires ask and a specific plain-language reason. Never infer "
        "permission for access, spend, deletion or publication. If the draft accidentally loses a prior "
        "decision or fails to carry out an instruction, choose repair and list the concrete corrections "
        "in findings. For directed or ask, findings is empty. Recheck the entire result after repair. "
        "If unsure, ask. Even for repair, express the "
        "unresolved tradeoff in reason as a question to the owner: 'I could not keep X while doing Y. "
        "Build it without X, or leave it as it is?' Name X and Y in the owner's own language. In reason name what the owner "
        "will notice and why. If asking, include each meaningful difference once and the exact unresolved "
        "choice or loss, in the owner's language; keep check tolerances in the details. For a remembered Continue condition, "
        "name the proposed promise IDs whose independent passing checks establish the condition, or repair "
        "if the proof is missing. Use condition_promises [] otherwise. Use actual node IDs.",
        **{"Owner's words": opening, "Raw owner replies": thread.replies(store),
           "Current proposal": new, "Accepted agreement": old, "Changes": draft["review"]["proposal"],
           "Exact instructions": draft["requests"], "Planner direction": store.read(draft["source"])["answer"],
           "Accepted plan": store.read(cursor.leadPlan), "Proposed plan": store.read(draft["plan"]),
           "Completed delivery numbers": sorted(finished_deliveries(store)),
           "Continuation": direction.get("continuation", ""), "Condition": direction.get("condition", ""),
           "Promise IDs": {key: row["result"] for key, row in proposed.graph.nodes.items()
                           if row["kind"] == "promise"}})
    reconcile_call(store)

    repairs = [row for _, _, row in store.records("lead2_scope_repair")
               if store.read(row["candidate"])["parent"] == before.revision
               and store.read(row["candidate"])["change"] == change
               and store.read(row["candidate"])["requests"] == draft["requests"]]

    def finish(source, verdict):
        if store.cursor() != cursor or spec.snapshot().revision != before.revision:
            raise ValueError("The agreement changed during scope review.")
        # A note arriving during review belongs to the next complete comparison.
        extra = inbox.unread(store).keys() - draft["requests"].keys()
        findings = verdict["findings"]
        promises = verdict["condition_promises"]
        if direction.get("continuation") == "after-check" and (not promises or any(
                proposed.graph.nodes.get(key, {}).get("kind") != "promise" for key in promises)):
            findings = [*findings, "Give the Continue condition an independently checkable promise."]
            promises = []
        repair = findings or verdict["disposition"] == "repair"
        if extra or repair and not repairs:
            if not proposed.accepted:
                store.record("lead2_scope_declined", dict(proposal=proposed.revision, review=source))
            if not extra:
                store.record("lead2_scope_repair", dict(candidate=ref, review=source,
                             findings=findings or [verdict["reason"]]))
            return
        directed = verdict["disposition"] == "directed" and not repair and draft["requests"]
        if not directed and proposed.accepted:
            # Advice alone can still need permission. Give that decision a real pending revision.
            result = spec.apply(dict(revision=before.revision, mode="scope-proposal", reason=verdict["reason"],
                                edits=[dict(op="add", name=None, node=dict(kind="dream", words=words))
                                       for words in draft["requests"].values()]), author="planner")
            offered = spec.snapshot(result.revision)
        else:
            offered = proposed
        context = dict(requests=draft["requests"], revision=draft["input_revision"])
        answer = store.read(draft["source"])["answer"]
        inbox.record(store, draft["source"], context, answer, draft["refs"], offered.revision)
        notes = [key for key in draft["requests"] if key != change]
        if directed:
            approval = spec.bind_direction(proposed.revision, ref, source)
            return _direct(store, spec, before, draft["source"], change=change, approval=approval,
                           old_plan=cursor.leadPlan, rows=draft["rows"] if change else None,
                           condition_promises=promises, notes=notes)
        _offer_scope(store, spec, offered, draft, source, verdict["reason"], promises)

    def check(verdict):
        # The disposition is the decision; raw reviewer observations are retained in provider_reply.
        if verdict["disposition"] == "directed":
            verdict["findings"] = []

    inference.call(store, provider, review, binding=binding, check=check, consume=finish)
    return True


def _offer_scope(store, spec, proposed, draft, source, reason, promises):
    review = dict(draft["review"])
    details = dict(review.pop("details"))
    details["notices"] = [reason]
    review["scope_review"] = source
    change = draft["change"]
    if not review["proposal"]:
        review["proposal"] = store.read(draft["source"])["answer"]["reason"]
    if change:
        walk = store.read(store.read(change)["subject"]["walk"])
        active = {key for story in walk["stories"].values() for key in story["promises"]}
        kept = Delta(spec.snapshot(proposed.parent).graph, proposed.graph).promises()["kept"]
        unchanged = [row["result"] for key, row in kept.items() if key in active and not row.get("timing")]
        if unchanged:
            review["proposal"] += "\n\n### What stays\n" + "\n".join(f"- {row}" for row in unchanged)
        review.update(change=change, condition_promises=promises)
    from seldon.lead2.build.build_tasks import _scope_question

    review.update(details=details, plan_answer=draft["source"],
                  scope_notes=[key for key in draft["requests"] if key != change])
    _scope_question(store, spec, proposed, draft["plan"], review)


def reply(store, spec, cursor, item, envelope, words, picks, provider):
    subject = item["subject"]
    revision = subject["lead2_revision"]
    change = direction(store, subject["change"])
    picked = picks.get(chat.ROUND, {}).get("optionId")
    text = chat.reply_text(envelope, list(picks.values()))
    picked = owner_decisions.scope_action(store, provider, item, picked, text)
    approve = picked == chat.APPROVE
    with store.transaction():
        if store.cursor().decision != cursor.decision or spec.snapshot(revision).parent != spec.snapshot().revision:
            return
        if picked == "clarify":
            store.record("user_words", {**envelope, "words": words, "origin": item["origin"], "rejected": True})
            return
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"]})
        event = store.record("approval", {
            "request": cursor.decision, "subject": subject, "words": raw, "userWords": raw,
            "effect": "approve" if approve else "direct", "scripted": change["scripted"],
        })
        if approve:
            before = spec.snapshot()
            spec.bind_decision("scope", revision, event)
            note = store.record("owner_note", dict(words=text, now=True)) if text else None
            _direct(store, spec, before, subject["plan_answer"], change=subject["change"], approval=event,
                    condition_promises=subject.get("condition_promises", ()),
                    notes=[*subject.get("scope_notes", ()), *([note] if note else [])])
        elif picked == "keep":
            if change.get("continuation"):
                store.record("lead2_direction_notice", dict(revision=spec.snapshot().revision,
                             text="Continue was held because the requested change was declined."))
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            advance(store, "keep-" + change["subject"]["originState"], event,
                    requestedChange=None, decision=None, failure="")
        elif text:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            refined = store.record("approval", {**change, "userWords": raw, "words": raw,
                                                "refine": revision, "proposed_plan": subject["proposed_plan"],
                                                "scope_updates": subject.get("scope_updates"),
                                                "previousDirection": subject["change"]})
            advance(store, "revise", refined, requestedChange=refined, decision=None, failure="")
        else:
            store.cursor(replace(cursor, decision=None))
            chat.request(store, "scope", revision, item["ask"]["groups"], proposal=item["ask"]["proposal"],
                         summary="What should change in this proposal?", change=subject["change"],
                         plan_answer=subject["plan_answer"], proposed_plan=subject.get("proposed_plan"),
                         scope_updates=subject.get("scope_updates"), scope_review=subject.get("scope_review"),
                         condition_promises=subject.get("condition_promises", []),
                         scope_notes=subject.get("scope_notes", []), details={k: item["ask"][k] for k in ("changes", "notices") if k in item["ask"]})
