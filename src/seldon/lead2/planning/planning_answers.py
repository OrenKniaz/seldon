"""C8/C10: bind owner replies to planning decisions and edits."""

from dataclasses import replace

from seldon.shared import decisions, desktop, rule_hits
from seldon.lead2.common import chat
from . import brownfield, prompts, release_change, review_options
from seldon.lead2.store.contracts import PRIORITY, normalise_edits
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
    explicit = picked.get(chat.ROUND, {}).get("optionId") == chat.APPROVE
    review = gate == "Review choices"
    notes = _reply_notes(gate, ask, reply, choices, picked)
    size = picked.get(chat.SIZE, {}).get("optionId")
    changes = bool(notes) or size in prompts.SIZES and size != subject.get("size")
    approve = explicit and (not changes or gate == "A" and not reply.get("words"))
    effect = "approve" if approve or review else "direct"
    with store.transaction():
        expected = spec.snapshot(revision).parent if gate == "scope" else revision
        if store.cursor().decision != ref or spec.snapshot().revision != expected:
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
            (gate == "B" or reply.get("partial")) and chat.ROUND not in picked
            or review
            and any(group["id"] not in picked for group in ask["groups"])
        ):
            if gate == "B":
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
        if gate == "A":
            receipt["size"] = size if size in prompts.SIZES else subject["size"]
            receipt["choices"] = {key: row for key, row in picked.items() if key.startswith("q")}
            receipt["changes"] = notes
        if approve and gate == "B":
            receipt["demonstrations"] = [
                g["id"] for g in ask["groups"] if picked.get(g["id"], {}).get("optionId") == "show"
            ]
            receipt["priorities"] = {
                key.removeprefix("priority-"): selection["optionId"]
                for key, selection in picked.items()
                if key.startswith("priority-") and selection["optionId"] in PRIORITY["enum"]
            }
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
            design = store.read(source)["answer"] if source else {}
            look = store.record(
                "lead2_look_reply",
                dict(
                    approval=approval,
                    choice=choice.get("optionId"),
                    words=words,
                    mocks=desktop.shown_mocks(cursor.scratch, item),
                    design={key: design[key] for key in ("mock_content", "mockups") if key in design},
                ),
            )
            if not _approve_look(store, revision, approval, name, choice.get("label")):
                advance(store, "revise", look)
        elif gate == "Stack" and approve:
            stack = store.read(subject["stack"])["answer"]["stack"]
            _, _, references = planning_facts(spec.snapshot().graph, brownfield.seed(store.read(cursor.kickoff)))
            edits, _ = normalise_edits(spec.snapshot().graph, {"design": stack}, references)
            if edits:
                spec.apply(
                    {
                        "revision": revision,
                        "reason": f"Approve the stack ({approval})",
                        "mode": "substantive",
                        "edits": edits,
                    },
                    author="owner",
                )
            advance(store, "approve", approval)
        elif approve:
            spec.bind_decision(gate, revision, approval)
            if gate == "scope":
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
                    _finish_plan(store, revision, approval, subject.get("plan_answer"))
            elif gate == "A":
                event = "approve-small" if receipt["size"] in ("micro", "small") else "approve"
                advance(store, event, approval, A=approval, leadPlan=None)
                if event == "approve-small":
                    rule_hits.hit(store, "stack-size-route", approval, 1, "plan-without-separate-stack", approval)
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


def _reply_notes(gate, ask, reply, choices, picked):
    written = [reply.get("words")]
    for choice in choices:
        text = choice["text"]
        if gate == "A" and choice["group"].startswith("q") and text:
            text = f"{choice['question']} {text}"
        written.append(text)
    notes = list(dict.fromkeys(filter(None, written)))
    if gate == "Review choices":
        for group in ask["groups"]:
            selected = picked.get(group["id"], {}).get("optionId")
            for option in group["options"]:
                if not option.get("edits") and selected == option["id"]:
                    notes.append(f"{group['question']} {option['label']} — {option['means']}")
    else:
        defaults = {group["id"]: group["default"] for group in ask["groups"]} if gate == "Stack" else {}
        for choice in choices:
            group = choice["group"]
            if group.startswith("q") and not choice["text"] and defaults.get(group) != choice["optionId"]:
                notes.append(f"{choice['question']} {choice['label']} — {choice['meaning']}")
    return notes
