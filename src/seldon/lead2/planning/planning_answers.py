"""C8/C10: bind owner replies to planning decisions and edits."""

from dataclasses import replace

from seldon.shared import decisions, desktop
from seldon.lead2.common import chat
from . import alignment, brownfield, release_change, review_options
from seldon.lead2.common.delivery_plan import demonstrations
from seldon.lead2.common.priorities import overrides
from seldon.lead2.store.contracts import normalise_edits
from seldon.lead2.store.spec import accepted_defaults
from .planning_edits import _add_words, _finish_plan
from .planning_look import _approve_look
from .planning_review import _finish_review
from seldon.shared.states import advance
from seldon.lead2.common.views import b_summary, changed_promises, planning_facts


def _answer(store, spec, user, cursor):
    ref = cursor.decision
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject, gate, ask = item["subject"], item["gate"], item["ask"]
    revision = subject["lead2_revision"]
    picked = {c["group"]: c for c in [*ask["retained"], *choices]}
    if gate == "scope" and "change" in subject:
        return release_change.reply(store, spec, cursor, item, reply, words, picked)
    if gate == "A":
        return alignment.reply(store, spec, cursor, item, reply, words, picked)
    explicit = picked.get(chat.ROUND, {}).get("optionId") == chat.APPROVE
    review = gate == "Review choices"
    notes = _reply_notes(gate, ask, reply, choices, picked)
    split = gate == "B" and not notes and any(
        picked.get(group, {}).get("optionId") == "split" for group in ("waves", "delivery-1"))
    changes = bool(notes) or split
    needs_choice = (gate == "B" and any(g["id"] == "acceptance" for g in ask["groups"])
                    and picked.get("acceptance", {}).get("optionId") != "keep")
    approve = explicit and not changes and not needs_choice
    effect = "approve" if approve or review else "direct"
    with store.transaction():
        expected = spec.snapshot(revision).parent if gate == "scope" else revision
        current = store.cursor()
        stale_b = gate == "B" and (
            current.review != subject.get("review") or current.leadPlan != subject["plan"])
        if current.decision != ref or spec.snapshot().revision != expected or stale_b:
            raise ValueError("The proposal changed. Reopen the current proposal before recording a reply.")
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
                delta = ask["delta"] if ask["delta"] != "Reviewed spec" else ""
                ask = {
                    **ask,
                    "proposal": b_summary(
                        spec.snapshot(revision).graph,
                        store.read(subject["plan"]),
                        ask["groups"],
                        picked,
                        changes=delta,
                    ),
                }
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
        if split:
            receipt["splitWaves"] = True
        if approve and gate == "B":
            receipt["demonstrations"] = demonstrations(store.read(subject["plan"]), ask["groups"], picked)
            receipt["priorities"] = overrides(ask, picked)
        approval = store.record("approval", receipt)
        if review:
            if subject.get("options"):
                revision = spec.apply_review_options(revision, approval)
            else:
                selected = review_options.apply(spec, revision, approval, ask["groups"], picked, words)
                if not selected.accepted:
                    chat.request(
                        store,
                        "scope",
                        selected.revision,
                        [chat.gate_group("scope")],
                        proposal="\n".join(
                            changed_promises(spec.snapshot(revision).graph, selected.graph, detailed=True)
                        ),
                        summary="Changes to the agreed scope",
                        review=subject["review"],
                    )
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
            source = subject.get("mock_answer")
            design = store.read(source).get("answer", {}) if source else {}
            look = store.record(
                "lead2_look_reply",
                dict(
                    approval=approval,
                    choice=choice.get("optionId"),
                    words=words,
                    mocks=desktop.shown_mocks(cursor.scratch, item),
                    design={key: design[key] for key in ("screens", "screen_css", "mock_content", "mockups") if key in design},
                ),
            )
            if not _approve_look(store, revision, approval, name, choice.get("label"),
                                 screens=subject.get("mock_screens", {}).get(choice.get("optionId"), ())):
                advance(store, "revise", look)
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
            if gate == "scope":
                if proposed_plan := subject.get("proposed_plan"):
                    store.cursor(replace(store.cursor(), leadPlan=proposed_plan))
                if reviewed := subject.get("review"):
                    groups = subject.get("review_groups", [])
                    if options := subject.get("options"):
                        chat.request(
                            store,
                            "Review choices",
                            revision,
                            store.read(options)["groups"],
                            proposal="",
                            summary=store.read(reviewed)["answer"]["findings"],
                            review=reviewed,
                            options=options,
                        )
                    else:
                        _finish_review(store, revision, reviewed, groups)
                else:
                    _finish_plan(store, revision, approval, subject.get("plan_answer"), subject.get("mock_screens", ()))
            else:
                advance(store, "approve", approval, B=approval)
        else:
            if notes and gate != "B":
                _add_words(spec, expected, "\n".join(notes), "Record the owner's reply")
            if gate == "scope" and cursor.requestedChange:
                _finish_plan(store, expected, approval)
            else:
                requested = approval if gate == "B" and changes else None
                advance(store, "revise", approval, requestedChange=requested)


def _reply_notes(gate, ask, reply, choices, picked):
    written = [reply.get("words")]
    for choice in choices:
        text = choice["text"]
        if not (gate == "B" and choice["group"] == "priorities" and choice["optionId"] == "change"):
            written.append(text)
    notes = list(dict.fromkeys(filter(None, written)))
    if gate == "Review choices":
        if not notes and any(group["id"] not in picked for group in ask["groups"]):
            return []
        for group in ask["groups"]:
            selected = picked.get(group["id"], {}).get("optionId")
            for option in group["options"]:
                if not option.get("edits") and selected == option["id"]:
                    notes.append(f"{group['question']} {option['label']} — {option['means']}")
    elif gate == "Stack":
        defaults = {group["id"]: group["default"] for group in ask["groups"]}
        answers = [c for key, c in picked.items() if key.startswith("q")]
        if notes or any(defaults[c["group"]] != c["optionId"] for c in answers):
            notes.extend(f"{c['question']} {c['label']} — {c['meaning']}" for c in answers if not c["text"])
    return notes
