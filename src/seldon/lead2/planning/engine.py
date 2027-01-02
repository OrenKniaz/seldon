"""C1/C23: ask the next planning question against the displayed revision."""

from dataclasses import replace
from functools import partial

from seldon.shared import coaching, inference, owner_cards
from seldon.shared.answers import Mismatch
from seldon.shared.decisions import Waiting
from .planner_check import check_context, planning_reply
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import obj
from seldon.shared.states import LEAD2_READY, TERMINAL, advance
from seldon.lead2.common import beads, chat, crossings, inbox
from seldon.lead2.common.delivery_plan import wave_number
from seldon.lead2.common import repeated_work as loop
from . import align_expansion, align_prompts, alignment, brownfield, correction, planning_review, prompts, release_change, thread
from seldon.lead2.store.graph import review_issues
from .planning_answers import _answer
from .planning_edits import _add_words, _propose
from .planning_gates import _offer_b
from .planning_look import _look_reply, repair_screens
from .planning_review import focused_findings
from seldon.lead2.store import SpecStore
from seldon.lead2.common.views import planning_facts


class UnusableAnswer(ValueError):
    pass


def step(store, provider, user):
    cursor = store.cursor()
    if cursor.state in TERMINAL:
        return cursor.state
    spec = SpecStore(store)
    if cursor.decision:
        item = owner_cards.read_offer(store, cursor.decision)
        if item["gate"] == loop.GATE:
            handler = planning_review.reply if "review" in item["subject"] else correction.reply
            handler(store, spec, user, cursor.decision, item)
        else:
            try:
                _answer(store, spec, user, cursor, provider, item)
            except Waiting:
                if chat.legacy_b(item):
                    reconcile_call(store)
                    _offer_b(store, spec, cursor, provider, refresh=True)
                elif alignment.legacy_offer(item):
                    alignment.refresh_legacy_offer(store, cursor)
                else:
                    raise
    elif cursor.state == "B":
        if notes := inbox.unread(store):
            advance(store, "revise", next(iter(notes)), review=None)
        else:
            _offer_b(store, spec, cursor, provider)
    else:
        _plan(store, spec, provider, cursor)
    return store.cursor().state


def _plan(store, spec, provider, cursor):
    reconcile_call(store)
    snapshot = spec.snapshot()
    initial = store.read(cursor.kickoff)
    existing = brownfield.latest(store)
    if initial.get("existingBase") and existing is None:
        return brownfield.survey(store, provider, initial)
    kickoff = brownfield.seed(initial)
    cards = owner_cards.enabled_for(store)
    if not snapshot.revision:
        author = "chat" if initial.get("handoff") and not initial["words"] else "owner"
        _add_words(spec, snapshot.revision, kickoff, "Record the initial brief", author=author)
        snapshot = spec.snapshot()
    kind = {
        "ALIGN": "LEAD2-ALIGN",
        "L2-STACK": "LEAD2-STACK",
        "L2-SPEC": "LEAD2-SPEC",
        LEAD2_READY: "LEAD2-SPEC",
        "L2-REVIEW": "REVIEW",
    }[cursor.state]
    requested = cursor.requestedChange
    change = release_change.direction(store, requested)
    if requested:
        kind = "LEAD2-SPEC"
    accepted_revision = snapshot.revision
    pending_scope = {}
    notes = inbox.unread(store)
    directions = notes.values() if cursor.state == LEAD2_READY else ()
    for note in [change] if change else directions:
        if note.get("refine"):
            draft = spec.snapshot(note["refine"])
            if draft.parent == accepted_revision and not draft.accepted:
                snapshot = draft
                pending_scope = change or store.read(note["request"])["subject"]
                break
    repairing, feedback = release_change.draft_to_repair(store, accepted_revision, requested)
    kept = spec.snapshot(repairing["revision"]) if repairing else None
    gone = snapshot.graph.nodes.keys() - kept.graph.nodes.keys() if kept else set()
    removed = [snapshot.graph.nodes[ref] for ref in sorted(gone)]
    declared = kept.graph.replacements.keys() | set(repairing["review"]["summarized"]) if kept else set()
    if kept and not kept.accepted and not any(
            snapshot.graph.nodes[ref]["kind"] in {"story", "promise"} for ref in gone - declared):
        # Correct the draft itself. Only one that lost something without saying so starts over from the agreed plan:
        # merging two duplicates once threw away every other correction.
        snapshot = kept
        pending_scope = dict(proposed_plan=repairing["plan"], own_repair=True,
                             scope_updates=repairing["review"]["scope_updates"])
    plan_ref = pending_scope.get("proposed_plan") or cursor.leadPlan
    proposal, quoted_replies, refs = planning_facts(snapshot.graph, kickoff)
    align = alignment.state(store)
    size = align.get("size") if align.get("sizeChosen") else None
    plan = store.read(plan_ref) if plan_ref else {}
    handles = {ref: label for label, ref in refs.items()}
    records = {"Current proposal": proposal, "Earlier replies": quoted_replies,
               "Revision": snapshot.revision, "Accepted": snapshot.accepted,
               "Alignment": align, "Handles": handles, "Plan": plan,
               "Product surfaces": align.get("map", {}).get("surfaces", [])}
    if plan:
        if cursor.B:
            records["Completed delivery numbers"] = sorted(release_change.finished_deliveries(store))
        records["Proposed access needs"] = plan.get("access", [])
        records["Proposed build order"] = [
            {**wave, **{key: [handles.get(ref, ref) for ref in wave.get(key, [])]
                        for key in ("stories", "after")}} for wave in plan["build_order"]]
    facts = {}
    phase = align.get("phase", "understand")
    if kind == "REVIEW":
        facts["Raw owner replies"] = thread.replies(store)
        facts["Missing proof links"] = review_issues(snapshot.graph)
        if consent := spec.scope_revision():
            approval = store.read(spec.decision("scope", consent))
            if approval.get("request"):
                agreed = store.read(approval["request"])["ask"]
                facts["Scope already accepted"] = agreed.get("notices") or agreed["proposal"]
            else:
                facts["Scope already accepted"] = approval["reason"]
        if cursor.review:
            last_review = store.read(cursor.review)["answer"]
            facts["Focus on this unresolved issue"] = last_review.get("unresolved_issue")
            previous = focused_findings(store)
            facts["Previous finding ID"] = next(iter(previous), None)
            facts["Previously focused findings by ID"] = previous
            if direction := planning_review.direction(store):
                facts["Owner direction"] = direction
    look = None
    if cursor.state == LEAD2_READY or change:
        if change:
            from seldon.lead2.walk.observations import read_walk
            from seldon.lead2.walk.walk_record import release_notes

            walk = change["subject"]["walk"]
            notes_shown = release_notes(store, read_walk(store, walk, store.read(walk)))
            records["Open walk findings"] = {
                row["id"]: dict(symptom=row["symptom"] or row["text"], expected=row["expected"],
                                mustFix=row["mustFix"], features=[handles[k] for k in row["stories"] if k in handles])
                for row in notes_shown["items"] if row["fixable"]}
            facts["Owner answer ID"] = requested
            facts["Release change"] = True
            refs |= {ref: ref for ref in refs.values()}
        else:
            facts["Build in progress"] = True
        context = check_context(spec, snapshot, refs, requested, align)
        context["mode"] = "scope-proposal"
        consume = partial(release_change.propose, store, spec, snapshot, context=context, pending=pending_scope)
    else:
        look = _prompt_facts(store, cursor, kind, facts)
        context = check_context(spec, snapshot, refs, requested, align if kind == "LEAD2-ALIGN" else
                                {"map": align.get("map", {})})
        consume = partial(_propose, store, spec, snapshot, size=size, context=context, look=look, align=align)
    question = prompts.question(kind, owner_cards=cards,
                                nodes=snapshot.graph.nodes, references=refs,
                                align_phase=phase, walk_findings=bool(records.get("Open walk findings")),
                                **{k: v for k, v in facts.items() if v})
    if cursor.state == LEAD2_READY or change:
        if feedback:
            question["facts"]["Scope review to repair"] = feedback
            if removed and not snapshot.accepted:
                question["facts"]["Removed in your draft"] = removed
            if snapshot.accepted:
                question["prompt"] += ("\nYour last draft was set aside. Current proposal is the agreed plan again. "
                                       "Return every change the owner asked for, with these corrections.")
        if change and change.get("continuation"):
            question["facts"]["Continuation already directed"] = change["continuation"]
            question["facts"]["Continue condition"] = change.get("condition", "")
    if not snapshot.accepted:
        draft = "your draft" if pending_scope.get("own_repair") else "the draft the owner saw"
        question["prompt"] += (f"\nCurrent proposal is {draft}. Edit it in place. "
                               "Keep earlier requests unless the owner changes them. Explicitly remove "
                               "anything they withdraw and say what was removed in scope_changes.")
    if kind == "REVIEW" or look:
        question["facts"].update(records)
        question["facts"]["Owner's words"] = initial["words"]
    if existing or cursor.leadReturn:
        brownfield.attach_sources(store, existing, question)
    if existing:
        question["prompt"] += "\n" + (align_prompts.BROWNFIELD if kind == "LEAD2-ALIGN" else (
            "The verbatim existing project documents are the macro input. Treat the planner's reading "
            "as context. Apply the owner's explicit corrections and choices. Propose additions and changes "
            "against the current project, cite paths for the basis of decisions, and keep material existing "
            "behavior in linked promises with regression checks, subject to agreed changes."
        ))
        if kind == "LEAD2-ALIGN":
            question["renderContext"]["brownfieldDirection"] = True
    if look:
        if look["choice"] == "choose" and not look["words"]:
            question["schema"] = obj(answer=obj(reason=prompts.TEXT, pick=prompts.PICK))
            question["prompt"] = "Choose one of the shown looks by ID and explain why in pick."
        else:
            question["schema"] = obj(answer=obj(reason=prompts.TEXT, **prompts.VISUALS, pick=prompts.PICK))
            question["prompt"] = (
                "Interpret the owner's exact reply against the shown options and their selection. "
                "Only an unconditional choice may set pick.id. Apply its accompanying wish to that look, "
                "keeping its ID, and put what you applied in pick.reason. For a condition, preview request "
                "or exploration leave pick empty (id and reason are empty strings); explain what remains "
                "open in reason. Return replacement drawings with the same work and feature IDs.\n"
                + prompts.LOOK_GUIDE)
    if opening := initial.get("handoff"):
        brownfield.attach_handoff(store, opening, question)
    cycle = correction.scope(store)
    pending = correction.pending(store, cycle)
    if pending.get("draft"):
        for _, _, row in store.records("lead2_correction_direction"):
            if row["scope"] == cycle:
                question["facts"]["Owner correction direction"] = row["words"]
    if kind == "REVIEW":
        if beads.capacity() and cursor.leadPlan:
            crossings.attach(question, crossings.edges(store.read(cursor.leadPlan).get("beads", [])))
        question["prompt"], question["facts"] = loop.brief(
            store, planning_review.scope(store), focused_findings(store), question["prompt"], question["facts"])
    if plan:
        context["plan"] = plan
        context["order"] = [dict(number=wave_number(i, wave), stories=wave["stories"])
                            for i, wave in enumerate(plan["build_order"], 1)]
        context["start"] = store.read(cursor.checkin)["through"] + 1 if cursor.checkin else 1
    question["renderContext"]["answerCheck"] = context
    if kind == "REVIEW":
        pending_notes = inbox.unreviewed(store)
        context["previously_read"] = sorted(pending_notes.keys() - notes.keys())
        notes = pending_notes
    requests = {ref: row["words"] for ref, row in notes.items()}
    if requests and not look and kind != "LEAD2-STACK":
        question["facts"][inbox.INPUT] = requests.copy()
        question["prompt"] += ("\nInterpret notes in context. A request to play a story is for the preview. "
                               "A note never approves a change.")
    if requested:
        requests[requested] = store.read(store.read(requested)["userWords"])["words"]
    elif kind == "LEAD2-ALIGN" and align.get("newDirection"):
        requests[align["trigger"]] = store.read(align["trigger"])["words"]
        question["facts"]["Owner answer ID"] = align["trigger"]
        context["align"]["reply"] = align["trigger"]
    context.update(requests=requests, revision=snapshot.revision)
    prompts.bind_requests(question, requests)
    if notes and kind == "LEAD2-ALIGN":
        context["align"]["newDirection"] = True

    def accept(source, answer):
        # The call has finished, but no edits or offer have been published yet.
        if store.cursor() != cursor or spec.snapshot().revision != accepted_revision:
            raise UnusableAnswer("The proposal changed. Resume with the current draft.")
        arrived = {ref: row for ref, row in inbox.unread(store).items() if ref not in notes}
        if inbox.urgent(arrived):
            chat.set_paused(store, True)
            return
        if arrived and kind in {"LEAD2-ALIGN", "LEAD2-STACK"}:
            return
        consume(source, answer)
        correction.accepted(store, cycle)
        if store.cursor().failure:
            store.cursor(replace(store.cursor(), failure=""))

    def repair(failure, rejected=None, previous=None):
        draft, field = failure["answer"], failure["field"]
        reason, attempt = failure["reason"], failure["attempt"]
        if rejected:
            correction.failed(store, cycle, rejected, reason, previous, accepted_revision)
        elif pending.get("reason") and pending["reason"] != reason:
            reason += "\n" + pending["reason"]
        if field in {"screens", "drawings"}:
            request, apply = repair_screens(question, reason, draft, field)
            request["execution"] = {"drawing": True}
        else:
            request, apply = correction.question(question, reason, draft)
        if kind == "REVIEW" and inbox.INPUT in question["facts"]:
            request["facts"][inbox.INPUT] = question["facts"][inbox.INPUT]
        if "Project inspection" in question["facts"]:
            request["facts"]["Project inspection"] = question["facts"]["Project inspection"]
            request["prompt"] += "\n" + brownfield.INSPECT
        if kind == "REVIEW" or look or field in {"screens", "drawings"}:
            request["facts"]["Current proposal"] = proposal
        if field == "topics":
            rows = align_expansion.proposals(draft, align, refs, snapshot.graph.nodes)
            ids = align_expansion.known_ideas(align) | {row["id"]: row["id"] for row in rows if row["id"]}
            issues = align_expansion.missing(align_expansion.coverage(draft["topics"], ids))
            if issues:
                index = next(i for i, row in enumerate(draft["topics"]) if row["id"].strip() in issues)
                reason = f"answer.topics[{index}]: {reason}"
            apply = align_expansion.retry(store, attempt, draft, issues, apply)
        return coaching.retry(request, draft, reason.splitlines(), field=field), apply

    if (pending.get("issues") and pending.get("draft") and not notes
            and "Owner correction direction" not in question["facts"]):
        try:
            if correction.recover(store, pending["draft"], question, accept):
                return
        except Mismatch as error:
            pending["reason"] = error.reason

    inference.call(
        store,
        provider,
        question,
        normalise=planning_reply, planner_plan=None if kind == "REVIEW" or look else records,
        repair=repair, rejected=None if notes else pending.get("draft"),
        consume=accept,
    )


def _prompt_facts(store, cursor, kind, facts):
    if requested := cursor.requestedChange:
        facts["Owner answer ID"] = requested
        if store.read(requested).get("splitWaves"):
            facts["Split into waves"] = True
        elif cursor.state == "L2-SPEC":
            facts["qualification"] = True
    look = _look_reply(store) if kind == "LEAD2-SPEC" else None
    if look:
        facts["Mockups shown, to redraw with the owner's reply"] = [
            {key: row[key] for key in ("id", "label", "screen_missing")} for row in look["mocks"]
        ]
        facts["Previous mock design"] = look.get("design")
        facts["Owner's look reply"] = look["words"]
        facts["Selected option"] = look["choice"]
        facts["She asked you to choose the look"] = look["choice"] == "choose"
    return look
