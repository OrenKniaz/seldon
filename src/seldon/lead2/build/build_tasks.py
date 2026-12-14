"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions
from seldon.lead2.common import chat
from seldon.lead2.common.views import changed_promises


def _scope_question(store, spec, notices=(), proposed_plan=None):
    head = spec.snapshot()
    declined = {row["proposal"] for _, _, row in store.records("lead2_scope_declined")}
    proposals = (p for p in spec.proposals() if p.parent == head.revision and p.revision not in declined)
    if proposal := next(proposals, None):
        chat.request(
            store,
            "scope",
            proposal.revision,
            [chat.gate_group("scope")],
            proposal="\n".join(changed_promises(head.graph, proposal.graph, detailed=True)),
            summary="Change the agreed scope during the build", proposed_plan=proposed_plan,
            details={"notices": notices} if notices else None,
        )
    return proposal is not None


def _answer(store, spec, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    revision = item["subject"]["lead2_revision"]
    with store.transaction():
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if item["gate"] == "Build blocker":
            subject = item["subject"]
            if revision != spec.snapshot().revision or subject["source"] != store.cursor().leadReturn:
                return
            option = choices[0]["optionId"]
            if option == "stop":
                return decisions.stop(store, words)
            words = "\n".join([*item["ask"]["notices"], words])
            store.record("lead2_build_direction", dict(source=subject["source"], revision=revision,
                         blockers=subject["blockers"], option=option, words=words))
            if option in ("rule", "other") or chat.reply_text(reply, choices):
                store.record("owner_note", dict(words=words, now=True))
            return
        if (
            spec.snapshot(revision).parent == spec.snapshot().revision
            and not reply.get("words")
            and not any(c["text"] for c in choices)
            and any(c["group"] == chat.ROUND and c["optionId"] == chat.APPROVE for c in choices)
        ):
            setup = store.read(store.cursor().kickoff)["setup"]
            approval = store.record("approval", {
                "request": ref, "subject": item["subject"], "userWords": raw,
                "effect": "approve", "scripted": setup.get("scriptedUser", False),
            })
            spec.bind_decision("scope", revision, approval)
        else:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            if text := chat.reply_text(reply, choices):
                store.record("owner_note", dict(words=text, now=True))
