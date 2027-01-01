"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions
from seldon.lead2.common import chat
from seldon.lead2.planning import release_change


def _answer(store, spec, user, ref, provider):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    if item["gate"] == "scope":
        return release_change.reply(store, spec, ref, item, reply, words, choices, provider)
    subject = item["subject"]
    revision, option = subject["lead2_revision"], choices[0]["optionId"]
    text = chat.reply_text(reply, choices)
    with store.transaction():
        if store.cursor().decision != ref:
            return
        if option == "clarify":
            store.record("user_words", {**reply, "words": words, "origin": item["origin"], "rejected": True})
            return
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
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
