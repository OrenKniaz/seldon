"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions
from seldon.lead2.common import beads, chat, owner_decisions
from seldon.lead2.common.views import scope_review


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


def _scope_question(store, spec, proposal=None, proposed_plan=None, review=None):
    head = spec.snapshot()
    if proposal is None:
        declined = {row["proposal"] for _, _, row in store.records("lead2_scope_declined")}
        proposal = next((p for p in spec.proposals()
                         if p.parent == head.revision and p.revision not in declined), None)
    if proposal:
        group = chat.gate_group("scope", recommend=False)
        group["options"].extend(chat.options(("keep", "Keep current scope", "Leave the approved plan in place.")))
        chat.request(store, "scope", proposal.revision, [group],
                     summary="Change the agreed scope during the build", proposed_plan=proposed_plan,
                     **(review or scope_review(head.graph, proposal.graph, [], {})))
    return proposal is not None


def _answer(store, spec, user, ref, provider):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    revision = item["subject"]["lead2_revision"]
    option = choices[0]["optionId"]
    text = chat.reply_text(reply, choices)
    if item["gate"] == "scope":
        option = owner_decisions.scope_action(store, provider, item, option, text)
    approve = item["gate"] == "scope" and option == chat.APPROVE
    with store.transaction():
        if store.cursor().decision != ref:
            return
        if option == "clarify":
            store.record("user_words", {**reply, "words": words, "origin": item["origin"], "rejected": True})
            return
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if item["gate"] in ("Build blocker", "Build progress"):
            subject = item["subject"]
            if revision != spec.snapshot().revision or subject["source"] != store.cursor().leadReturn:
                return
            if subject.get("clarify") or option == "release":
                store.record("owner_note", dict(words=words, now=True))
                return
            if option == "stop":
                return decisions.stop(store, words)
            words = "\n".join([*item["ask"].get("notices", ()), words])
            store.record("lead2_build_direction", dict(source=subject["source"], revision=revision,
                         blockers=subject.get("blockers", []), option=option, words=words))
            if option in ("rule", "other") or text:
                store.record("owner_note", dict(words=words, now=True))
            return
        if spec.snapshot(revision).parent == spec.snapshot().revision and approve:
            setup = store.read(store.cursor().kickoff)["setup"]
            approval = store.record("approval", {
                "request": ref, "subject": item["subject"], "userWords": raw,
                "effect": "approve", "scripted": setup.get("scriptedUser", False),
            })
            before = spec.snapshot()
            spec.bind_decision("scope", revision, approval)
            note = store.record("owner_note", dict(words=text, now=True)) if text else None
            apply_scope(store, spec, before, item["subject"].get("plan_answer"),
                        item["subject"].get("scope_notes", []), note)
        else:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            if text and option != "keep":
                store.record("owner_note", dict(words=text, now=True, request=ref, refine=revision))


def apply_scope(store, spec, before, planner, notes, note=None):
    cursor = store.cursor()
    last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
    _, request = directions_for(store, before.revision, last)
    snapshot = spec.snapshot()
    if before.revision != snapshot.revision and cursor.leadPlan and beads.capacity():
        beads.revise(store, cursor.leadPlan, before, snapshot)
    if planner:
        fields = {}
        if request:
            request["notes"] = list(dict.fromkeys([*request["notes"], *notes, *([note] if note else [])]))
            fields.update(request)
        store.record("lead2_build_direction", dict(source=cursor.leadReturn, revision=snapshot.revision,
                     option="build", **fields, planner=planner, words=store.read(planner)["answer"]["reason"]))
