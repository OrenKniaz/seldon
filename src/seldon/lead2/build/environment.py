"""R17: keep owner access requests independent of the controller's blocking decision."""

from pathlib import Path

from seldon.lead2.common import chat, repeated_work as loop
from seldon.shared import owner_cards, rule_hits
from seldon.shared.states import LEAD2_WALK, advance

GATE = "Enable verification"
RESULT = "lead2_environment_result"
CONTEXT = "lead2_access_context"


def _latest(store, revision, *, history=False):
    results = {}
    for _, _, row in store.records(RESULT):
        results.setdefault(row["request"], {}).update(row)
    updates = {row["request"]: row for _, _, row in store.records(CONTEXT) if row["revision"] == revision}
    latest = {}
    for ref, _, item in store.records("decision_request"):
        if item["gate"] != GATE:
            continue
        subject = item["subject"]
        result = results.get(ref, {})
        if subject["lead2_revision"] != revision:
            if ref in updates:
                # Carry an answer only for a recurring need. Never carry permission or proof.
                result = {"status": "field", "reply": result.get("reply"), "carried": True}
            elif not history:
                continue
        if probe := updates.get(ref, {}).get("probe"):
            subject["environment_check"] = probe
            item["ask"]["proposal"] += f"\nChecked: {probe}"
        latest[subject["id"]] = ref, item, result
    return latest


def pending(store, revision):
    rows = sorted(_latest(store, revision).values(), key=lambda row: not row[1]["subject"].get("walkOnly"))
    return {ref: item for ref, item, result in rows if not result}


def supersede(store, revision, keys, source):
    for ref, item in pending(store, revision).items():
        subject = item["subject"]
        if subject["id"] in keys and subject.get("temporary") and not owner_cards.pending(store, ref):
            result = store.record(RESULT, dict(request=ref, status="superseded", source=source))
            rule_hits.resolve(store, ref, result, {subject["id"]: "superseded"})


def ask_access(store, revision, key, need, substitute="", question="", *, probe="", change="",
               temporary=False, walk_options=None):
    choices = walk_options or chat.options(
        ("enabled", "Make it available", "Choose when ready. Run only the stated check within your limits."),
        ("field", "Skip for now", "Use the approved stand-in if available. Keep the real check owed."),
    )
    title = "How should the walk continue?" if walk_options else "Can you make this available?"
    text = "\n".join(filter(None, (need, change, question, f"Local check: {substitute}" if substitute else "")))
    with store.transaction():
        latest = _latest(store, revision, history=True).get(key)
        if latest:
            ref, item, result = latest
            subject = item["subject"]
            same = subject["lead2_revision"] == revision
            answered = result.get("status") in {"field", "enabled", "verified"}
            settled = answered and not change and not walk_options and not subject.get("walkOnly")
            if settled or (same and not result) or (same and subject.get("walkOnly")):
                if probe or (not same and not result.get("carried")):
                    store.record(CONTEXT, dict(request=ref, revision=revision, probe=probe))
                return
        if probe:
            text += f"\nChecked: {probe}"
        ref = chat.request(store, GATE, revision, [chat.group(chat.ROUND, title, choices)],
                           proposal=text, summary=title, background=True, id=key, check=need,
                           reason=substitute, owner_action=question, temporary=temporary, environment_check=probe,
                           walkOnly=bool(walk_options))
        rule_hits.hit(store, "environment-prerequisite", key, 1, "ask-owner-for-access", ref, request=ref)
        return ref


def walk_choice(store, revision, key, need, choices):
    ask_access(store, revision, key, need, walk_options=choices)
    _, _, result = _latest(store, revision)[key]
    if not result:
        chat.pause_run(store, need)
    return result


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
    if picked == "other" and not subject.get("walkOnly"):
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
        disposition = "enabled" if picked == "enabled" else "owner-field-check"
        rule_hits.resolve(store, ref, result, {key: "walk-" + picked if subject.get("walkOnly") else disposition})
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
        if subject.get("walkOnly") or result.get("status") == "superseded":
            continue
        if result.get("status") == "verified" and result.get("candidate") == store.cursor().candidate:
            verified[key] = result
        else:
            why = result.get("observed") or subject["owner_action"] or "Real check still owed."
            if probe := subject.get("environment_check"):
                why += f" Checked: {probe}"
            fields[key] = {"check": subject["check"], "why": why}
            if reply := result.get("reply"):
                fields[key]["earlier_answer"] = store.read(reply)["words"] or "Answered. Keep the check on hold."
    return fields, verified
