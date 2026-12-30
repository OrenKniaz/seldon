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
        chat.request(store, "scope", proposal.revision, [chat.gate_group("scope")],
                     summary="Change the agreed scope during the build", proposed_plan=proposed_plan,
                     **(review or scope_review(head.graph, proposal.graph, [], {})))
    return proposal is not None


def _answer(store, spec, user, ref, provider):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    revision = item["subject"]["lead2_revision"]
    option = choices[0]["optionId"]
    text = chat.reply_text(reply, choices)
    approve = item["gate"] == "scope" and owner_decisions.accepts_scope(store, provider, item, option, text)
    with store.transaction():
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
            cursor, before = store.cursor(), spec.snapshot()
            last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
            _, request = directions_for(store, before.revision, last)
            spec.bind_decision("scope", revision, approval)
            if cursor.leadPlan and beads.capacity():
                beads.revise(store, cursor.leadPlan, before, spec.snapshot())
            note = store.record("owner_note", dict(words=text, now=True)) if text else None
            if request and (planner := item["subject"].get("plan_answer")):
                notes = [*request["notes"], *item["subject"]["scope_notes"]]
                if note:
                    notes.append(note)
                request["notes"] = list(dict.fromkeys(notes))
                store.record("lead2_build_direction", dict(
                    source=store.cursor().leadReturn, revision=revision, option="build", **request,
                    planner=planner, words=store.read(planner)["answer"]["reason"]))
        else:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            if text:
                store.record("owner_note", dict(words=text, now=True, request=ref, refine=revision))
