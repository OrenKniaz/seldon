"""R17: keep owner access requests independent of the controller's blocking decision."""

from pathlib import Path

from seldon.lead2.common import chat, repeated_work as loop
from seldon.shared import owner_cards, rule_hits
from seldon.shared.states import LEAD2_WALK, advance

GATE = "Enable verification"
RESULT = "lead2_environment_result"


def _latest(store, revision):
    results = {row["request"]: row for _, _, row in store.records(RESULT)}
    return {item["subject"]["id"]: (ref, item, results.get(ref, {}))
            for ref, _, item in store.records("decision_request")
            if item["gate"] == GATE and item["subject"]["lead2_revision"] == revision}


def pending(store, revision):
    return {ref: item for ref, item, result in _latest(store, revision).values() if not result}


def ask_access(store, revision, key, need, substitute="", question=""):
    choices = chat.options(
        ("enabled", "Make it available", "Choose when ready. Run only the stated check within your limits."),
        ("field", "Skip for now", "Use the approved stand-in if available. Keep the real check owed."),
    )
    title = "Can you make this available?"
    text = "\n".join(filter(None, (need, question, f"Local check: {substitute}" if substitute else "")))
    with store.transaction():
        if key in _latest(store, revision):
            return
        ref = chat.request(store, GATE, revision, [chat.group(chat.ROUND, title, choices)],
                           proposal=text, summary=title, background=True, id=key, check=need,
                           reason=substitute, owner_action=question)
        rule_hits.hit(store, "environment-prerequisite", key, 1, "ask-owner-for-access", ref, request=ref)
        return ref


def held(store, revision, granted=()):
    unavailable = release(store, revision)[0].keys() - set(granted)
    delivery = store.cursor().leadReturn
    last = store.read(delivery) if delivery else {}
    dependencies = last.get("dependencies", {}) if last.get("revision") == revision else {}
    return unavailable | {ref for key in unavailable for ref in dependencies.get(key, ())}


def consume(store, revision, provider):
    for ref, item in pending(store, revision).items():
        if response := owner_cards.deliver(store, {"request": ref}):
            return _reply(store, revision, provider, ref, item, response)
    return False


def _reply(store, revision, provider, ref, item, response):
    reply, words, choices = chat.read_reply(store, lambda _: response, ref, item)
    picked = choices[0]["optionId"]
    subject = item["subject"]
    key = subject["id"]
    if picked == "other":
        picked = loop.owner_direction(
            store, provider, "LEAD2-BUILD-DIRECTION", item["ask"]["groups"][0]["options"],
            chat.reply_text(reply, choices), **{"Environment request": item["ask"]["proposal"],
                                               "Readiness": "Only explicit permission now enables access. "
                                                            "For a future offer, choose clarify."})["option"]
    with store.transaction():
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                          "rejected": picked == "clarify"})
        if picked == "clarify":
            return True
        result = store.record(RESULT, {"request": ref, "status": picked, "reply": raw})
        rule_hits.resolve(store, ref, result, {key: "enabled" if picked == "enabled" else "owner-field-check"})
        if picked == "enabled" and store.cursor().state == LEAD2_WALK:
            advance(store, "repair", result, failure="")
    return True


def grants(store, revision):
    return {key: dict(request=ref, check=item["ask"]["proposal"], limits=store.read(result["reply"])["words"])
            for key, (ref, item, result) in _latest(store, revision).items()
            if result.get("status") == "enabled"}


def record_checks(store, question, answer, delivery, candidate):
    from seldon.lead2.walk.w3 import artifact

    execution = question["execution"]
    reported = {row["id"].lstrip("$"): row for row in answer.get("real_checks", ())}
    for key, grant in question["facts"].get("Granted checks", {}).items():
        row = reported.get(key, {})
        folder = Path(execution["evidence"]).parent
        file = artifact(folder, "findings/" + row.get("file", ""))
        observed = row.get("observed", "")
        proven = row.get("passed") and observed and file and (folder / file).stat().st_size
        store.record(RESULT, dict(request=grant["request"], revision=execution["revision"], candidate=candidate,
                                  delivery=delivery, status="verified" if proven else "field",
                                  observed=observed, file=str(folder / file) if file else None))


def release(store, revision):
    fields, verified = {}, {}
    for key, (ref, item, result) in _latest(store, revision).items():
        subject = item["subject"]
        if result.get("status") == "verified" and result.get("candidate") == store.cursor().candidate:
            verified[key] = result
        else:
            why = result.get("observed") or subject["owner_action"] or "Real check still owed."
            fields[key] = {"check": subject["check"], "why": why}
    return fields, verified
