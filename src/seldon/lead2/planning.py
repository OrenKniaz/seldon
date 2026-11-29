"""C1/C8/C23/C27: fresh Lead from kickoff through the reviewed, approved spec."""

from collections import Counter
from dataclasses import replace
from functools import partial

from .. import decisions, desktop, inference
from ..answers import ConsumptionFailure
from ..processes import reconcile_call
from ..questions import AnswerRejected
from ..states import LEAD2_RUN, TERMINAL
from ..states import advance as advance_run
from . import chat, prompts, review_options
from .contracts import PRIORITY, normalise_edits, typed_reply
from .graph import review_issues
from .store import SpecStore
from .views import b_changes, b_summary, changed_promises, delivery_name, planning_facts, planning_view

advance = partial(advance_run, transitions=LEAD2_RUN)


class UnusableAnswer(ValueError):
    pass


def step(store, provider, user):
    cursor = store.cursor()
    if cursor.state in TERMINAL:
        return cursor.state
    spec = SpecStore(store)
    if cursor.decision:
        _answer(store, spec, user, cursor)
    elif cursor.state == "B":
        _offer_b(store, spec, cursor)
    else:
        _plan(store, spec, provider, cursor)
    return store.cursor().state


def _plan(store, spec, provider, cursor):
    reconcile_call(store)
    snapshot = spec.snapshot()
    kickoff = store.read(cursor.kickoff)["words"]
    if not snapshot.revision:
        _add_words(spec, snapshot.revision, kickoff, "Record the initial brief")
        snapshot = spec.snapshot()
    kind = {"ALIGN": "LEAD2-ALIGN", "L2-STACK": "LEAD2-STACK",
            "L2-SPEC": "LEAD2-SPEC", "L2-REVIEW": "REVIEW"}[cursor.state]
    requested = cursor.requestedChange
    if requested:
        kind = "LEAD2-SPEC"
    proposal, quoted_replies, refs = planning_facts(snapshot.graph, kickoff)
    size = next((item["size"] for _, _, item in reversed(store.records("approval")) if "size" in item), None)
    facts = {"Earlier replies": quoted_replies, "Owner's chosen size": size}
    if kind == "LEAD2-ALIGN" and cursor.vision:
        facts["Previous questions and options"] = store.read(cursor.vision)["answer"]["questions"]
    elif cursor.leadPlan and kind != "LEAD2-ALIGN":
        plan = store.read(cursor.leadPlan)
        handles = {ref: label for label, ref in refs.items()}
        facts["Proposed build order"] = [{"outcome": row["outcome"], "stories": [handles[ref]
            for ref in row.get("stories", ()) if ref in handles]} for row in plan["build_order"]]
        facts["Proposed access needs"] = plan.get("access")
    if kind == "REVIEW":
        facts["Missing proof links"] = review_issues(snapshot.graph)
        if cursor.review:
            last_review = store.read(cursor.review)["answer"]
            facts["Focus on this unresolved issue"] = last_review.get("unresolved_issue")
    if requested:
        reply = store.read(store.read(requested)["userWords"])
        if cursor.state == "L2-SPEC":
            facts["qualification"] = reply["words"]
        else:
            facts["Resolve only this review reply"] = reply["words"]
            offered = store.read(reply["request"])["ask"]["groups"]
            facts["Review choices offered"] = chat.visible_groups(offered)
    look = _look_reply(store) if kind == "LEAD2-SPEC" else None
    if look:
        facts["Mockups shown, to redraw with the owner's reply"] = look["mocks"]
        facts["Owner's look reply"] = look["words"]
        facts["She asked you to choose the look"] = look["choice"] == "choose"
    question = prompts.question(kind, kickoff, proposal, **{k: v for k, v in facts.items() if v})
    try:
        inference.call(store, provider, question, normalise=typed_reply,
                       consume=lambda ref, answer: _propose(store, spec, snapshot, ref, answer, size, refs, look))
    except (AnswerRejected, ConsumptionFailure) as error:
        reason = (str(error).partition("; ")[2] if isinstance(error, AnswerRejected)
                  else str(error.__cause__ or error))
        store.record("lead2_unusable_answer", {"reason": reason})
        raise UnusableAnswer(f"Planning paused. {reason}") from error


def _add_words(spec, revision, words, reason):
    spec.apply({"revision": revision, "reason": reason, "mode": "substantive",
                "edits": [{"op": "add", "name": None, "node": {"kind": "dream", "words": words}}]},
               author="owner")


def _propose(store, spec, snapshot, answer_ref, answer, size, references, look):
    cursor = store.cursor()
    if cursor.state == "L2-STACK":
        proposal = "\n".join(f"- {row['decision']} — {row['reason']}" for row in answer["stack"])
        if changes := store.read(cursor.A).get("changes", []):
            proposal = "\n".join(["Vision approved with these answers.", *(f"- {line}" for line in changes), "", proposal])
        groups = [*chat.product_groups(answer["questions"]), chat.gate_group("Stack")]
        chat.request(store, "Stack", snapshot.revision, groups, proposal=proposal or answer["reason"],
                     summary=answer["reason"], stack=answer_ref)
        return
    reviewing = cursor.state == "L2-REVIEW" and not cursor.requestedChange
    edits, errors = normalise_edits(snapshot.graph, answer, references)
    updated = snapshot
    if edits:
        batch = {"revision": snapshot.revision, "reason": answer["reason"].strip() or "Plan the product",
                 "mode": "substantive", "edits": edits}
        result = spec.apply(batch, author="reviewer" if reviewing else "planner")
        references = {**references, **{name.lstrip("$"): ref for name, ref in result.names.items()}}
        updated = spec.snapshot(result.revision)
    if cursor.state == "ALIGN":
        inference.correct(store, answer_ref, answer, errors)
        _offer_a(store, updated, answer_ref, answer, size)
        return
    plan_ref = cursor.leadPlan
    previous = store.read(plan_ref) if plan_ref else {}
    plan = {"build_order": previous.get("build_order", []), "access": answer.get("access") or previous.get("access", [])}
    if answer.get("build_order"):
        order, issues = _delivery_plan(answer["build_order"], updated.graph, references)
        errors.extend(issues)
        plan.update(build_order=order, delivery_issues=issues)
    if answer.get("mockups") and len(_mock_options(answer["mockups"])) != 3:
        errors.append("Return all three looks with different IDs and nonempty HTML.")
    if look and not (answer.get("mockups") or look["choice"] == "choose" and _picked_mock(answer, look["mocks"])):
        errors.append("Redraw the looks, or give a shown choice with a screen and a reason if she asked you to pick.")
    inference.correct(store, answer_ref, answer, errors)
    if plan["build_order"] and any(value != previous.get(key) for key, value in plan.items()):
        plan_ref = store.record("lead2_plan", {**plan, "source": answer_ref})
    store.cursor(replace(cursor, leadPlan=plan_ref, failure=""))
    groups = review_options.offer(updated, answer, references) if reviewing else []
    if not updated.accepted:
        pending = ({"review": answer_ref, "review_groups": groups} if reviewing
                   else {"plan_answer": answer_ref})
        chat.request(store, "scope", updated.revision, [chat.gate_group("scope")],
                     proposal="\n".join(changed_promises(snapshot.graph, updated.graph, detailed=True)),
                     summary="Changes to the agreed scope", **pending)
    elif reviewing:
        _finish_review(store, updated.revision, answer_ref, groups)
    else:
        _finish_plan(store, updated.revision, answer_ref)


def _delivery_plan(rows, graph, references):
    stories = {ref: node["story"] for ref, node in graph.nodes.items() if node["kind"] == "story"}
    order = [dict(outcome=row["outcome"], stories=[references.get(label.lstrip("$"), label)
                  for label in row.get("stories", ())]) for row in rows]
    assigned = Counter(ref for row in order for ref in row["stories"])
    issues = [f"{ref!r}: use an exact story ref once." for ref, n in assigned.items() if ref not in stories or n != 1]
    issues += [f"Delivery {row['outcome']!r} needs its story refs." for row in order if not row["stories"]]
    if missing := stories.keys() - assigned:
        issues.append("Include these stories once in build_order: " + "; ".join(stories[ref] for ref in sorted(missing)))
    issues = issues or ([] if order else ["Give one named delivery."])
    return ([dict(outcome="Complete product", stories=list(stories))] if issues else order), issues


def _finish_plan(store, revision, source, answer_ref=None):
    cursor = store.cursor()
    if cursor.state == "L2-REVIEW":
        _finish_review(store, revision, cursor.review, source=source)
        return
    if cursor.requestedChange:
        advance(store, "resolved", source, requestedChange=None)
        return
    if not cursor.leadPlan:
        advance(store, "revise", source)
        return
    answer = store.read(answer_ref or source).get("answer", {})
    if mocks := _mock_options(answer.get("mockups", [])):
        names = desktop.save_mocks(cursor.scratch, source, mocks)
        options = chat.options(*((ref, row["label"], row["means"]) for ref, row in mocks.items()),
                               ("choose", "You choose", "Seldon picks the look as your decision."))
        chat.request(store, "Mockups", revision, [chat.group("mockup", "Which look should we build?", options)],
                     proposal="Compare the screens on the status page. Pick one or use Other to mix them.",
                     summary=answer["reason"], mock_files=names)
    elif look := _look_reply(store):
        row = _picked_mock(answer, look["mocks"])
        if not (look["choice"] == "choose" and row and _approve_look(store, revision, look["approval"],
                row["file"], row["label"], answer["pick"]["reason"].strip())):
            advance(store, "revise", look["ref"])
    else:
        advance(store, "planned", source, review=None)


def _mock_options(rows):
    return {row["id"].strip(): row for row in rows if row["html"].strip()
            and row["id"].strip() not in {"", "choose", "other", "unclear"}}


def _look_reply(store):
    rows = store.records("lead2_look_reply")
    if rows and (ref := rows[-1][0]) == store.records("transition")[-1][2]["cause"]:
        return {**rows[-1][2], "ref": ref}


def _picked_mock(answer, rows):
    pick = answer.get("pick", {})
    return next((row for row in rows if row["id"] == pick.get("id", "").strip()
                 and not row["screen_missing"] and pick["reason"].strip()), None)


def _approve_look(store, revision, approval, name, label, reason=""):
    if not desktop.approve_mock(store.cursor().scratch, name):
        return False
    store.record("lead2_approved_mock", {"source": approval, "label": label, "reason": reason})
    SpecStore(store).apply(dict(revision=revision, reason="Record the approved look", mode="substantive",
        edits=[dict(op="add", name=None, node=dict(kind="design", decision=label, words=label,
                                                  reason=reason or "Visual direction"))]), author="owner")
    advance(store, "planned", approval, review=None)
    return True


def _finish_review(store, revision, answer_ref, groups=(), *, source=None):
    answer = store.read(answer_ref)["answer"]
    if groups:
        chat.request(store, "Review choices", revision, groups, proposal="", summary=answer["findings"],
                     review=answer_ref)
        return
    earlier = set()
    for _, _, row in reversed(store.records("transition")):
        if row["event"] == "planned" and row["next"] == "L2-REVIEW":
            break
        if row["event"] == "focus":
            previous = store.read(row["cause"]).get("answer", {})
            earlier.add((previous.get("unresolved_issue") or "").strip())
    issue = (answer.get("unresolved_issue") or "").strip()
    more = bool(issue and issue not in earlier)
    advance(store, "focus" if more else "reviewed", source or answer_ref,
            review=answer_ref, requestedChange=None)


def _offer_a(store, snapshot, source, answer, chosen_size):
    proposal = planning_view(snapshot.graph)
    size = chosen_size or answer["size"]
    questions = [{**row, "recommended": row["default"]} for row in answer["questions"]]
    asked = [row for row in questions if row["wrong_costly"] and
             not (row["would_bet_she_picks_default"] and row["her_words_quote"].strip())]
    previous = next((offer for _, _, offer in reversed(store.records("decision_request")) if offer["gate"] == "A"), {})
    assumed = {g["question"]: g for g in previous.get("subject", {}).get("assumed", [])}
    for group in chat.product_groups(row for row in questions if row not in asked):
        assumed[group["question"]] = group
    groups = chat.product_groups(asked)
    for group in groups:
        assumed.pop(group["question"], None)
    if chosen_size is None:
        others = ((key, key.capitalize(), why) for key, why in prompts.SIZES.items() if key != size)
        groups.append(chat.group(chat.SIZE, "How large is the dream?",
                                 chat.options((size, size.capitalize(), answer["size_reason"]), *others)))
    groups.append(chat.gate_group("A", recommend=answer["aligned"]))
    advance(store, "aligned", source, vision=source)
    chat.request(store, "A", snapshot.revision, groups, proposal=proposal or answer["reason"],
                 summary=answer["reason"], planner_aligned=answer["aligned"], size=size, assumed=list(assumed.values()))


def _offer_b(store, spec, cursor):
    snapshot = spec.snapshot()
    plan_ref = cursor.leadPlan
    plan = store.read(plan_ref)
    order, issues = _delivery_plan(plan["build_order"], snapshot.graph, {})
    if issues:
        plan = {**plan, "build_order": order, "delivery_issues": issues}
        plan_ref = store.record("lead2_plan", plan)
        store.cursor(replace(cursor, leadPlan=plan_ref))
    skip, show = chat.options(("skip", "Skip demonstration", "Keep this in the build order."),
                              ("show", "Show me this working", "Demonstrate this delivery."))
    groups = [chat.group(f"delivery-{i}", f"Demonstrate this delivery? {delivery_name(delivery)}",
                         [skip, show])
              for i, delivery in enumerate(plan["build_order"], 1)]
    for ref, node in snapshot.graph.nodes.items():
        if node["kind"] == "story":
            current = node.get("priority", "must")
            tags = [current, *(p for p in PRIORITY["enum"] if p != current)]
            groups.append(chat.group(f"priority-{ref}", node.get("title") or node["story"],
                                     chat.options(*((p, p.capitalize(), "") for p in tags))))
    offers = reversed(store.records("decision_request"))
    prior = next((r["subject"] for _, _, r in offers if r["gate"] == "B"), None)
    changes = b_changes(spec.snapshot(prior["lead2_revision"]), snapshot,
                        store.read(prior["plan"]), plan) if prior else ""
    review = store.read(cursor.review)["answer"] if cursor.review else {}
    chat.request(store, "B", snapshot.revision, [*groups, chat.gate_group("B")],
                 proposal=b_summary(snapshot.graph, plan, groups, {}, changes=changes),
                 summary=changes or review.get("unresolved_issue") or "Reviewed spec",
                 plan=plan_ref, review=cursor.review)


def _answer(store, spec, user, cursor):
    ref = cursor.decision
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject, gate, ask = item["subject"], item["gate"], item["ask"]
    revision = subject["lead2_revision"]
    picked = {c["group"]: c for c in [*ask["retained"], *choices]}
    explicit = picked.get(chat.ROUND, {}).get("optionId") == chat.APPROVE
    review = gate == "Review choices"
    notes = list(dict.fromkeys(filter(None, [reply.get("words"), *(
        f"{c['question']} {c['text']}" if gate == "A" and c["group"].startswith("q") and c["text"] else c["text"]
        for c in choices)])))
    if review and not subject.get("options"):
        notes.extend(f"{group['question']} {option['label']} — {option['means']}"
                     for group in ask["groups"] for option in group["options"]
                     if not option["edits"] and picked.get(group["id"], {}).get("optionId") == option["id"])
    elif not review:
        defaults = {g["id"]: g["default"] for g in ask["groups"]} if gate == "Stack" else {}
        notes.extend(f"{c['question']} {c['label']} — {c['meaning']}" for c in choices
                     if c["group"].startswith("q") and not c["text"]
                     and defaults.get(c["group"]) != c["optionId"])
    size = picked.get(chat.SIZE, {}).get("optionId")
    changes = bool(notes) or size in prompts.SIZES and size != subject.get("size")
    approve = explicit and (not changes or gate == "A" and not reply.get("words"))
    effect = "approve" if approve or review else "direct"
    with store.transaction():
        expected = spec.snapshot(revision).parent if gate == "scope" else revision
        if store.cursor().decision != ref or spec.snapshot().revision != expected:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                         "effect": effect if changes or approve else "continue"})
        store.cursor(replace(cursor, decision=None, failure=""))
        if gate == "Kickoff":
            store.record("lead2_owner", {"preference": words, "reply": raw})
            return
        if not changes and (gate == "B" and chat.ROUND not in picked
                            or review and any(group["id"] not in picked for group in ask["groups"])):
            if gate == "B":
                delta = ask["delta"] if ask["delta"] != "Reviewed spec" else ""
                ask = {**ask, "proposal": b_summary(spec.snapshot(revision).graph,
                                                   store.read(subject["plan"]), ask["groups"], picked,
                                                   changes=delta)}
            decisions.request(store, gate, subject, ask={**ask, "retained": list(picked.values())})
            return
        receipt = {"request": ref, "subject": subject, "words": raw, "userWords": raw,
                   "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
                   "effect": effect}
        if gate == "A":
            receipt["size"] = size if size in prompts.SIZES else subject["size"]
            receipt["choices"] = {key: row for key, row in picked.items() if key.startswith("q")}
            receipt["changes"] = notes
        if approve and gate == "B":
            receipt["demonstrations"] = [g["id"] for g in ask["groups"]
                                         if picked.get(g["id"], {}).get("optionId") == "show"]
            receipt["priorities"] = {key.removeprefix("priority-"): selection["optionId"]
                                     for key, selection in picked.items() if key.startswith("priority-")
                                     and selection["optionId"] in PRIORITY["enum"]}
        approval = store.record("approval", receipt)
        if review:
            if subject.get("options"):
                revision = spec.apply_review_options(revision, approval)
            else:
                selected = review_options.apply(spec, revision, approval, ask["groups"], picked, words)
                if not selected.accepted:
                    chat.request(store, "scope", selected.revision, [chat.gate_group("scope")],
                                 proposal="\n".join(changed_promises(spec.snapshot(revision).graph,
                                                                      selected.graph, detailed=True)),
                                 summary="Changes to the agreed scope", review=subject["review"])
                    return
                revision = selected.revision
            if notes:
                _add_words(spec, revision, "\n".join(notes), "Record the owner's review reply")
                store.cursor(replace(store.cursor(), requestedChange=approval, review=subject["review"]))
            else:
                _finish_review(store, revision, subject["review"], source=approval)
        elif gate == "Mockups":
            choice = picked.get("mockup", {})
            name = subject.get("mock_files", {}).get(choice.get("optionId"))
            look = store.record("lead2_look_reply", dict(approval=approval, choice=choice.get("optionId"),
                words=words, mocks=desktop.shown_mocks(cursor.scratch, item)))
            if not _approve_look(store, revision, approval, name, choice.get("label")):
                advance(store, "revise", look)
        elif gate == "Stack" and approve:
            stack = store.read(subject["stack"])["answer"]["stack"]
            _, _, references = planning_facts(spec.snapshot().graph, store.read(cursor.kickoff)["words"])
            edits, _ = normalise_edits(spec.snapshot().graph, {"design": stack}, references)
            if edits:
                spec.apply({"revision": revision, "reason": f"Approve the stack ({approval})",
                            "mode": "substantive", "edits": edits}, author="owner")
            advance(store, "approve", approval)
        elif approve:
            spec.bind_decision(gate, revision, approval)
            if gate == "scope":
                if reviewed := subject.get("review"):
                    groups = subject.get("review_groups", [])
                    if options := subject.get("options"):
                        chat.request(store, "Review choices", revision, store.read(options)["groups"],
                                     proposal="", summary=store.read(reviewed)["answer"]["findings"],
                                     review=reviewed, options=options)
                    else:
                        _finish_review(store, revision, reviewed, groups)
                else:
                    _finish_plan(store, revision, approval, subject.get("plan_answer"))
            elif gate == "A":
                event = "approve-small" if receipt["size"] in ("micro", "small") else "approve"
                advance(store, event, approval, A=approval, leadPlan=None)
            else:
                advance(store, "approve", approval, B=approval)
        else:
            if notes:
                _add_words(spec, expected, "\n".join(notes), "Record the owner's reply")
            if gate == "scope" and cursor.requestedChange:
                _finish_plan(store, expected, approval)
            else:
                requested = approval if gate == "B" and notes else None
                advance(store, "revise", approval, requestedChange=requested)
