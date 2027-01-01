"""C8/C10: bind owner replies to planning decisions and edits."""

from dataclasses import replace

from seldon.shared import decisions
from seldon.lead2.common import chat
from seldon.lead2.common.repeated_work import owner_direction
from seldon.shared.processes import reconcile_call
from . import alignment, align_questions, brownfield, release_change, review_options
from seldon.lead2.common.delivery_plan import demonstrations
from seldon.lead2.common.priorities import overrides
from seldon.lead2.store.contracts import normalise_edits
from seldon.lead2.store.spec import accepted_defaults
from .planning_edits import _add_words
from .planning_look import answer_look
from .planning_review import _finish_review
from seldon.shared.states import advance
from seldon.lead2.common.views import b_summary, planning_facts


def _answer(store, spec, user, cursor, provider, item):
    ref = cursor.decision
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject, gate, ask = item["subject"], item["gate"], item["ask"]
    day = [align_questions.receipt(c) for c in choices if c["group"].startswith("day:")]
    if day:
        words = "\n".join(filter(None, [reply.get("words"), *day, *(
            c["text"] for c in choices if not c["group"].startswith("day:"))]))
    revision = subject["lead2_revision"]
    picked = {c["group"]: c for c in [*ask["retained"], *choices]}
    if gate == "scope":
        return release_change.reply(store, spec, ref, item, reply, words, choices, provider)
    if gate == "A":
        return alignment.reply(store, spec, cursor, item, reply, words, picked)
    review = gate == "Review choices"
    notes = _reply_notes(gate, ask, reply, choices, picked)
    group, direction = _interpret_words(store, provider, item, ref, reply, notes)
    if direction:
        reply["directionAnswer"] = direction["answerRef"]
        option = direction["option"]
        if review and option == "recommend":
            for row in ask["groups"]:
                picked.setdefault(row["id"], chat.selection(row, row["default"]))
            notes = []
        elif option not in {"redraw" if gate == "Mockups" else chat.REVISE, "clarify"}:
            picked[group["id"]] = chat.selection(group, option)
            notes = []
    explicit = picked.get(chat.ROUND, {}).get("optionId") == chat.APPROVE
    split = gate == "B" and not day and not notes and any(
        picked.get(group, {}).get("optionId") == "split" for group in ("waves", "delivery-1"))
    changes = bool(day or notes) or split
    needs_choice = (gate == "B" and any(g["id"] == "acceptance" for g in ask["groups"])
                    and picked.get("acceptance", {}).get("optionId") != "keep")
    approve = explicit and not changes and not needs_choice
    effect = "approve" if approve or review else "direct"
    with store.transaction():
        current = store.cursor()
        stale_b = gate == "B" and (
            current.review != subject.get("review") or current.leadPlan != subject["plan"])
        if current.decision != ref or spec.snapshot().revision != revision or stale_b:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
        if direction and direction["option"] == "clarify":
            store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                        "rejected": True, "reason": direction["reason"]})
            store.cursor(replace(cursor, failure=direction["reason"]))
            return
        raw = store.record(
            "user_words",
            {
                **reply,
                "words": words,
                "origin": item["origin"],
                "effect": effect if changes or approve else "continue",
            },
        )
        store.cursor(replace(cursor, decision=None, failure=""))
        if gate == "Kickoff":
            store.record("lead2_owner", {"preference": words, "reply": raw})
            return
        if not changes and (
            needs_choice or (gate == "B" or reply.get("partial")) and chat.ROUND not in picked
            or review
            and any(group["id"] not in picked for group in ask["groups"])
        ):
            if gate == "B":
                if needs_choice:
                    picked.pop(chat.ROUND, None)
                graph = spec.snapshot(revision).graph
                plan = store.read(subject["plan"])
                # The next offer reads any late story groups from the same revision.
                ask = store.read(ref)["ask"]
                ask["proposal"] = b_summary(graph, plan, ask["groups"], picked)
            decisions.request(store, gate, subject, ask={**ask, "retained": list(picked.values())})
            return
        receipt = {
            "request": ref,
            "subject": subject,
            "words": raw,
            "userWords": raw,
            "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
            "effect": effect,
        }
        if gate == "Stack" and notes:
            receipt["stack_direction"] = notes
            notes = [*notes, *(c["meaning"] for key, c in picked.items()
                               if key.startswith("q") and not c["text"])]
        if split:
            receipt["splitWaves"] = True
        if gate == "B":
            receipt["priorities"] = overrides(ask, picked)
            if approve:
                receipt["demonstrations"] = demonstrations(store.read(subject["plan"]), ask["groups"], picked)
        approval = store.record("approval", receipt)
        if review:
            if subject.get("options"):
                revision = spec.apply_review_options(revision, approval)
            else:
                revision = review_options.apply(spec, revision, approval, ask["groups"], picked, words)
            if notes:
                _add_words(spec, revision, "\n".join(notes), "Record the owner's review reply")
                store.cursor(replace(store.cursor(), requestedChange=approval, review=subject["review"]))
            else:
                _finish_review(store, revision, subject["review"], source=approval)
        elif gate == "Mockups":
            answer_look(store, cursor, item, approval, picked.get("mockup", {}), "\n".join(notes), direction)
        elif gate == "Stack" and approve:
            stack = store.read(subject["stack"])["answer"]["stack"]
            _, _, references = planning_facts(spec.snapshot().graph, brownfield.seed(store.read(cursor.kickoff)))
            edits, _ = normalise_edits(spec.snapshot().graph, {"design": stack}, references)
            edits.extend(accepted_defaults(item, picked))
            if edits:
                spec.apply(dict(revision=revision, reason=f"Approve the stack ({approval})",
                                mode="substantive", edits=edits), author="owner")
            advance(store, "approve", approval)
        elif approve:
            spec.bind_decision(gate, revision, approval)
            advance(store, "approve", approval, B=approval)
        else:
            if notes and gate != "B":
                _add_words(spec, revision, "\n".join(notes), "Record the owner's reply")
            advance(store, "revise", approval, requestedChange=approval if gate == "B" and changes else None)


def _interpret_words(store, provider, item, request, reply, notes):
    gate, ask = item["gate"], item["ask"]
    if not notes or gate not in {"Mockups", "Stack", "B", "Review choices"}:
        return None, None
    if gate != "Mockups" and reply.get("selections"):
        return None, None
    if gate == "Review choices":
        group = chat.group("review", "Apply the recommended answers?", chat.options(
            ("recommend", "Use the recommendations", "Use the recommended option for each unanswered question."),
            (chat.REVISE, "Change the review choices", "The owner wants different choices.")))
    else:
        group = next(g for g in ask["groups"] if g["id"] ==
                     ("mockup" if gate == "Mockups" else chat.ROUND))
    reconcile_call(store)
    return group, owner_direction(store, provider, "LEAD2-PLAN-DIRECTION", group["options"], "\n".join(notes),
        binding=dict(request=request, replyId=reply["replyId"], revision=item["subject"]["lead2_revision"]),
        Gate=gate, Question=group["question"], Recommendation=group["default"],
        Proposal=ask["proposal"], Groups=ask["groups"], Picks=reply["picks"],
        Rule="Plain present acceptance of the recommendation chooses its ID. "
             "Words choosing a displayed picture choose that picture's ID. "
             "At Stack or B approve only unconditional agreement to the whole displayed proposal. "
             "At Review choices recommend only if they plainly accept all unanswered recommendations. "
             "A request for changes chooses redraw or revise, even with accompanying assent. "
             "If there is doubt or a condition and no definite change to make, choose clarify "
             "and ask one specific question in reason. Do not request another drawing for doubt.")


def _reply_notes(gate, ask, reply, choices, picked):
    written = [reply.get("words")]
    for choice in choices:
        text = choice["text"]
        if gate == "Stack" and choice["group"].startswith("q") and text:
            text = align_questions.display(choice)
        if not (gate == "B" and choice["group"] == "priorities" and choice["optionId"] == "change"):
            written.append(text)
    notes = list(dict.fromkeys(filter(None, written)))
    if gate == "Stack":
        defaults = {group["id"]: group["default"] for group in ask["groups"]}
        answers = [c for key, c in picked.items() if key.startswith("q")]
        if notes or chat.ROUND not in picked or any(defaults[c["group"]] != c["optionId"] for c in answers):
            notes.extend(align_questions.display(c) for c in answers if not c["text"])
    return notes
