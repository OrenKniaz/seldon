"""C8/C10/C23: edit the living spec against the owner's displayed release."""

from dataclasses import replace

from seldon.shared import decisions, inference
from seldon.lead2.common import beads, chat, crossings, inbox, repeated_work
from seldon.lead2.common.delivery_plan import completed_numbers, wave_number
from seldon.lead2.common.field_access import access_fields, access_ids
from seldon.lead2.common.views import planning_facts, scope_review
from seldon.lead2.store.graph import Delta, edited
from .planner_check import plan_access, resolve, validate
from seldon.shared.states import advance, LEAD2_READY
from seldon.shared.schema import REFS, TEXT, choice, obj
from seldon.lead2.build.build_brief import question

# Seldon corrects its own draft this often before the owner sees what is still wrong.
OWN_REPAIRS = 3


def directions_for(store, revision, last, repairs=()):
    """Commands belong to one return. The request follows unfinished work and its repairs."""
    cursor = store.cursor()
    directions = [(ref, row) for ref, _, row in store.records("lead2_build_direction")
                  if row["source"] == cursor.leadReturn and row["revision"] == revision]
    request = last.get("releaseRequest")
    if request and (last["revision"] != revision or last["mission"]["previous"] != cursor.checkin
                    or last["ready"] and not repairs):
        request = None
    for _, row in directions:
        if row.get("change"):
            request = dict(change=row["change"], notes=row.get("notes", []), planners=row.get("planners", []))
        if request and row.get("planner"):
            request = dict(request, planners=[*request["planners"], row["planner"]])
    return directions, request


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
        finished.update(completed_numbers(store, job))
    return finished


def proposal_plan(store, graph, revision, source, answer, refs, rows=None, pending=None):
    cursor = store.cursor()
    plan = store.read(pending or cursor.leadPlan)
    original = [dict(row, number=wave_number(i, row)) for i, row in enumerate(plan["build_order"], 1)]
    finished = finished_deliveries(store)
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
        order = [row for row in original if row["number"] in finished] + remaining
        errors = []
        fields = access_fields({"access": plan_access({}, dict(answer, build_order=remaining), refs, errors)})
        errors.extend(f"Access {key} must name live promise IDs." for key, row in fields.items()
                      if any(graph.nodes.get(ref, {}).get("kind") != "promise"
                             for ref in row.get("promises", [])))
        if not order:
            errors.append("Keep a delivery for the remaining product.")
        inference.correct(store, source, answer, errors)
        plan["build_work"] = answer["build_work"]
    else:
        order, fields = original, access_fields(plan)
    # Live access is linked to live outcomes. Completed delivery records retain their original prose.
    fields = {key: dict(row, id=key, promises=[ref for ref in row.get("promises", []) if ref in graph.nodes])
              for key, row in fields.items()
              if not row.get("promises") or any(ref in graph.nodes for ref in row["promises"])}
    order = [row if row["number"] in finished else dict(row,
             stories=[ref for ref in row["stories"] if ref in graph.nodes],
             access=[key for key in row.get("access", []) if key in fields],
             after=[ref for ref in row.get("after", []) if ref in graph.nodes or ref in fields])
             for row in order]
    placed = {ref for row in order for ref in row["stories"]}
    inference.correct(store, source, answer, [f"Name the remaining delivery that builds {node['story']!r} in build_order."
                                              for ref, node in graph.nodes.items()
                                              if node["kind"] == "story" and ref not in placed])
    plan = {key: plan[key] for key in ("build_work", "beads", "investigations") if key in plan}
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
        continuation = receipt.get("continuation")
        if approval and store.read(approval).get("withdraw_continuation"):
            continuation = ""
        if continuation == "now" and subject.get("point"):
            from seldon.lead2.walk.engine import continue_handoff

            raw = receipt["userWords"]
            updates["checkin"] = continue_handoff(store, subject["point"], raw, store.read(raw)["words"])
        elif continuation == "after-check" and subject.get("point"):
            store.record("lead2_demo_continuation", dict(change=change, revision=revision,
                         promises=list(condition_promises), condition=receipt["condition"],
                         point=subject["point"]))
        elif continuation:
            store.record("lead2_direction_notice", dict(revision=revision,
                         text="Continue is still open because this demonstration has no delivery handoff."))
        advance(store, "build-change", approval or source, decision=None, requestedChange=None,
                leadReturn=walk["source"], candidate=walk["candidate"], failure="", **updates)
        action = "build"
        request = dict(change=change, notes=list(notes))
    elif approval:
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

    def apply(edits, owner_answer, reply=None if pending.get("own_repair") else words):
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
    plan = proposal_plan(store, proposed.graph, proposed.revision,
                         source, answer, refs, rows, pending.get("proposed_plan"))
    review = scope_review(before.graph, proposed.graph, answer["scope_changes"], refs,
                          draft=draft, previous=pending.get("scope_updates"))
    store.record("lead2_scope_candidate", dict(revision=proposed.revision, parent=before.revision,
                 change=change, source=source, plan=plan, rows=rows, review=review,
                 requests=context["requests"], input_revision=context["revision"], refs=refs))


def draft_to_repair(store, parent, change):
    """The last draft and what its review still wants corrected."""
    drafts = store.records("lead2_scope_candidate")
    if drafts:
        ref, _, draft = drafts[-1]
        if draft["parent"] == parent and draft["change"] == change:
            for _, _, row in reversed(store.records("lead2_scope_repair")):
                if row["candidate"] == ref:
                    return draft, row["findings"]
    return None, None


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
    instruction = store.read(change) if change else {}
    opening = store.read(cursor.kickoff)["words"]
    old, _, past = planning_facts(before.graph, opening)
    new, _, present = planning_facts(proposed.graph, opening)
    # Both texts are complete beside this. Repeating them for every link once made the question too long to send.
    names = {ref: label for label, ref in (past | present).items()}
    delta = Delta(before.graph, proposed.graph)
    links = [f"{'Linked' if link in proposed.graph.links else 'Unlinked'} {names[link[0]]} → {names[link[1]]}"
             for link in sorted(delta.links)]
    review = question("REVIEW", obj(
        disposition=choice("ask", "directed", "repair"),
        findings=dict(REFS, description="Only concrete corrections to a defective draft. "
                      "Required for repair; empty array for ask or directed."),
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
        "in findings. Put all observations supporting a sound draft in reason, never findings. "
        "For directed or ask, return findings: []. Recheck the entire result after repair. "
        "If unsure, ask. Even for repair, express the "
        "unresolved tradeoff in reason as a question to the owner: 'I could not keep X while doing Y. "
        "Build it without X, or leave it as it is?' Name X and Y in the owner's own language. In reason name what the owner "
        "will notice and why. If asking, include each meaningful difference once and the exact unresolved "
        "choice or loss, in the owner's language; keep check tolerances in the details. For a remembered Continue condition, "
        "name the proposed promise IDs whose independent passing checks establish the condition, or repair "
        "if the proof is missing. Use condition_promises [] otherwise. Use actual node IDs.",
        **{"Owner's words": opening, "Raw owner replies": thread.replies(store),
           "Current proposal": new, "Accepted agreement": old,
           "Changes": draft["review"]["proposal"].partition("\n### Links")[0],
           "Changed links": links,
           "Exact instructions": draft["requests"], "Planner direction": store.read(draft["source"])["answer"],
           "Accepted plan": store.read(cursor.leadPlan), "Proposed plan": store.read(draft["plan"]),
           "Completed delivery numbers": sorted(finished_deliveries(store)),
           "Continuation": instruction.get("continuation", ""), "Condition": instruction.get("condition", ""),
           "Promise IDs": {key: row["result"] for key, row in proposed.graph.nodes.items()
                           if row["kind"] == "promise"}})
    pairs = crossings.edges(store.read(draft["plan"]).get("beads", [])) if beads.capacity() else {}
    crossings.attach(review, pairs)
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
        # A listed correction is a repair, whatever the disposition beside it says.
        findings = verdict["findings"] or [verdict["reason"]] * (verdict["disposition"] == "repair")
        promises = verdict["condition_promises"]
        if instruction.get("continuation") == "after-check" and (not promises or any(
                proposed.graph.nodes.get(key, {}).get("kind") != "promise" for key in promises)):
            findings = [*findings, "Give the Continue condition an independently checkable promise."]
            promises = []
        repair = bool(findings)
        if extra or repair and len(repairs) < OWN_REPAIRS:
            if not proposed.accepted:
                store.record("lead2_scope_declined", dict(proposal=proposed.revision, review=source))
            if not extra:
                store.record("lead2_scope_repair", dict(candidate=ref, review=source,
                             findings=findings))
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
            if pairs:
                crossings.save(store, proposed.revision, pairs, source, verdict)
            approval = spec.bind_direction(proposed.revision, ref, source)
            return _direct(store, spec, before, draft["source"], change=change, approval=approval,
                           old_plan=cursor.leadPlan, rows=draft["rows"] if change else None,
                           condition_promises=promises, notes=notes)
        _offer_scope(store, spec, offered, draft, source,
                     "\n".join(findings) if repair and verdict["disposition"] != "repair" else verdict["reason"],
                     promises)

    asked = []

    def check(verdict):
        # Ask once whether these are corrections. If it repeats, finish() repairs them instead of stopping.
        if verdict["findings"] and verdict["disposition"] != "repair" and not asked:
            asked.append(True)
            raise ValueError(
                "Use repair with concrete corrections in findings, or ask/directed with findings []. "
                "Put supporting observations in reason; never discard an actual defect.")

    inference.call(store, provider, review, binding=binding, check=check, consume=finish)
    return True


def _offer_scope(store, spec, proposed, draft, source, reason, promises):
    review = dict(draft["review"], details={"notices": [reason]}, scope_review=source)
    change = draft["change"]
    review["proposal"] = review["proposal"] or store.read(draft["source"])["answer"]["reason"]
    if change:
        walk = store.read(store.read(change)["subject"]["walk"])
        active = {key for story in walk["stories"].values() for key in story["promises"]}
        kept = Delta(spec.snapshot(proposed.parent).graph, proposed.graph).promises()["kept"]
        unchanged = [row["result"] for key, row in kept.items() if key in active and not row.get("timing")]
        if unchanged:
            review["proposal"] += "\n\n### What stays\n" + "\n".join(f"- {row}" for row in unchanged)
        review.update(change=change, condition_promises=promises)
    review.update(plan_answer=draft["source"],
                  scope_notes=[key for key in draft["requests"] if key != change])
    choices = chat.options(
        (chat.APPROVE, "Build this change", "Apply the displayed scope and continue building."),
        ("keep", "Keep current scope", "Leave the approved plan in place."),
        (chat.REVISE, "Refine it", "Describe what should change in this proposal."),
    )
    choices[-1]["note"] = True
    group = dict(chat.group(chat.ROUND, "How should we continue?", choices), default=None)
    chat.request(store, "scope", proposed.revision, [group], proposed_plan=draft["plan"],
                 summary="Change the agreed scope during the build", **review)


def reply(store, spec, ref, item, envelope, words, choices, provider):
    subject = item["subject"]
    revision = subject["lead2_revision"]
    change_ref = subject.get("change")
    change = direction(store, change_ref)
    text = chat.reply_text(envelope, choices)
    option = choices[0]["optionId"]
    instruction = {}
    if text and (option in ("other", "keep", chat.APPROVE) or
                 change and option == chat.REVISE and change["subject"].get("point")):
        previous = ({"continuation": change["continuation"], "condition": change["condition"],
                     "words": owner_words(store, change)} if change and change["subject"].get("point") else None)
        instruction = repeated_work.owner_direction(store, provider, "LEAD2-SCOPE-DIRECTION",
            [*item["ask"]["groups"][0]["options"],
             {"id": "keep-with-wish", "label": "Keep scope and plan a new wish"}],
            text, previous=previous, Proposal=item["ask"]["proposal"], Selection=option,
            Rule="Approve only explicit acceptance now, keeping accompanying instructions. "
                 "Conditions on scope, revision requests or doubt do not approve. Choose keep for a plain no or "
                 "request to retain scope; keep-with-wish if they also request new work.")
        option = instruction["option"]
    refine = option == chat.REVISE
    wish = refine or option == "keep-with-wish"
    with store.transaction():
        cursor = store.cursor()
        before = spec.snapshot()
        if cursor.decision != ref or spec.snapshot(revision).parent != before.revision:
            return
        if option == "clarify" or wish and not text:
            reason = "Describe what should change in this proposal." if refine else "Choose how to continue."
            store.record("user_words", {**envelope, "words": words, "origin": item["origin"],
                                        "rejected": True, "reason": reason})
            store.cursor(replace(cursor, failure=reason))
            return
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"]})
        store.cursor(replace(cursor, decision=None, failure=""))
        if option == chat.APPROVE:
            event = store.record("approval", dict(request=ref, subject=subject, userWords=raw,
                                 effect="approve",
                                 withdraw_continuation=instruction.get("continuation") == "",
                                 scripted=store.read(cursor.kickoff)["setup"].get("scriptedUser", False)))
            spec.bind_decision("scope", revision, event)
            notes = list(subject.get("scope_notes", ()))
            if text:
                notes.append(store.record("owner_note", dict(words=text, now=True)))
            return _direct(store, spec, before, subject.get("plan_answer"), change=change_ref, approval=event,
                           old_plan=cursor.leadPlan, condition_promises=subject.get("condition_promises", ()),
                           notes=notes)
        store.record("lead2_scope_declined", dict(proposal=revision, reply=raw))
        draft = dict(refine=revision, proposed_plan=subject.get("proposed_plan"),
                     scope_updates=subject.get("scope_updates")) if refine else {}
        if wish and change:
            event = store.record("approval", dict(request=change["request"], subject=change["subject"],
                                 effect="direct", scripted=change["scripted"], userWords=raw, words=raw,
                                 previousDirection=change_ref,
                                 continuation=instruction.get("continuation", "") if refine else "",
                                 condition=instruction.get("condition", "") if refine else "", **draft))
            return advance(store, "revise", event, requestedChange=event)
        if wish:
            store.record("owner_note", dict(words=text, now=True, request=ref, **draft))
        elif change:
            if change.get("continuation"):
                store.record("lead2_direction_notice", dict(revision=before.revision,
                             text="Continue was held because the requested change was declined."))
            advance(store, "keep-" + change["subject"]["originState"], raw, requestedChange=None)
