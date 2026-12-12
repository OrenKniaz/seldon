"""R17: keep owner access requests independent of the controller's blocking decision."""

from collections import defaultdict

from seldon.lead2.common import chat, repeated_work as loop
from seldon.lead2.common import work_marks
from seldon.shared import owner_cards, rule_hits
from seldon.shared.states import LEAD2_WALK
from seldon.shared.processes import reconcile_call

GATE = "Enable verification"
RESULT = "lead2_environment_result"


def _latest(store, revision):
    results = {row["request"]: row for _, _, row in store.records(RESULT)}
    return {item["subject"]["id"]: (ref, item, results.get(ref, {}))
            for ref, _, item in store.records("decision_request")
            if item["gate"] == GATE and item["subject"]["lead2_revision"] == revision}


def pending(store, revision):
    return {ref: item for ref, item, result in _latest(store, revision).values() if not result}


def enabled(store, revision):
    return {key for key, (_, _, result) in _latest(store, revision).items()
            if result.get("status") in {"enabled", "verified"}}


def ask_access(store, revision, key, need, substitute=""):
    offer(store, revision, dict(id=key, check=need, reason=substitute,
                                owner_action="Enable access for the independent walk.", verification=None))


def _need_key(need):
    return " ".join(need.casefold().split())


def _builder_reservations(store, revision):
    reserved = {}
    for _, _, row in store.records("lead2_return"):
        if row["revision"] == revision and (need := row.get("environment_need")):
            reserved.setdefault(_need_key(need), (row["blocker"], need))
    return reserved


def builder_reserved(store, revision, blocker, need):
    reserved = _builder_reservations(store, revision)
    if need:
        return _need_key(need) in reserved
    return any(key == blocker for key, _ in reserved.values())


def builder_fields(store, revision):
    checks = defaultdict(list)
    available = enabled(store, revision)
    for key, need in _builder_reservations(store, revision).values():
        if key not in available:
            checks[key].append(need)
    return {key: {"check": " ".join(needs), "why": "Needs owner access."} for key, needs in checks.items()}


def held(store, revision):
    unavailable = _latest(store, revision).keys() - enabled(store, revision)
    delivery = store.cursor().leadReturn
    last = store.read(delivery) if delivery else {}
    dependencies = last.get("dependencies", {}) if last.get("revision") == revision else {}
    dependent = {ref for key in unavailable for ref in dependencies.get(key, ())}
    return unavailable | dependent | work_marks.fields(store, revision).keys() | builder_fields(store, revision).keys()


def offer(store, revision, row):
    key = row["id"]
    latest = _latest(store, revision).get(key)
    if latest and latest[2].get("status") != "again":
        return
    choices = chat.options(
        ("enabled", "Done, I enabled/connected it", "Run the saved verification for this item."),
        ("field", "Make it an owner check at C", "Carry the outstanding check to release review."),
        ("pass", "Pass", "Skip this check for now and disclose it at C."),
    )
    title = "Can you enable verification for this item?"
    text = f"{key} · {row['check']}\n{row['reason']}\n{row['owner_action']}"
    with store.transaction():
        _request(store, revision, row, key, choices, title, text)


def _request(store, revision, row, key, choices, title, text):
    ref = chat.request(store, GATE, revision, [chat.group(chat.ROUND, title, choices)],
                       proposal=loop.owner_history(store, revision, [key], text), summary=title,
                       background=True, **{k: row[k] for k in ("id", "check", "reason", "owner_action", "verification")})
    counts = loop.exhausted_counts(store, revision, [key])
    if key in counts:
        result = store.record(RESULT, {"request": ref, "status": "field"})
        rule_hits.hit(store, "environment-attempts", key, counts[key], "owner-field-check", result)
    else:
        rule_hits.hit(store, "environment-prerequisite", key, 1, "ask-owner-for-access", ref, request=ref)


def consume(store, revision, provider):
    for ref, item in pending(store, revision).items():
        if response := owner_cards.deliver(store, {"request": ref}):
            return _reply(store, revision, provider, ref, item, response)
    return False


def _reply(store, revision, provider, ref, item, response):
    from seldon.lead2.walk import builder_proof

    reply, words, choices = chat.read_reply(store, lambda _: response, ref, item)
    picked = choices[0]["optionId"]
    subject = item["subject"]
    key = subject["id"]
    if picked == "other":
        picked = loop.owner_direction(store, provider, "LEAD2-BUILD-DIRECTION", item["ask"]["groups"][0]["options"],
                                      chat.reply_text(reply, choices), **{"Environment request": item["ask"]["proposal"]})["option"]
    proof = None
    counts = loop.exhausted_counts(store, revision, [key])
    if picked == "enabled" and subject["verification"] and key not in counts:
        command = subject["verification"]
        argv = [command["executable"], *command["arguments"]] if command["executable"] else []
        reconcile_call(store)
        proof = builder_proof.replay(store, ref, dict(candidate=store.cursor().candidate, revision=revision,
                                                       builder_test=argv, item=key))
    with store.transaction():
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                          "rejected": picked == "clarify"})
        if picked == "clarify":
            return True
        status = picked
        if picked == "enabled" and not subject["verification"] and store.cursor().state == LEAD2_WALK:
            targets = store.records("lead2_walk_target")
            if targets and targets[-1][2]["delivery"] == store.cursor().leadReturn:
                store.record("lead2_walk_target", targets[-1][2])
        if proof:
            verified = proof["status"] == "proven"
            loop.record(store, revision, proof["id"], [key], {}, tried="Re-ran the saved item verification.",
                        failed={} if verified else {key: f"Verification {proof['status']}. {subject['reason']}"})
            loop.round_result(store, revision, "environment", proof["id"], [key], [key] if verified else [])
            status = "verified" if verified else "again"
        result = store.record(RESULT, {"request": ref, "status": status, "reply": raw,
                                       **({"proof": proof["id"]} if proof else {})})
        rule_hits.resolve(store, ref, result, {key: {"field": "owner-field-check", "pass": "owner-skipped",
                                                      "again": "verification-still-unavailable"}.get(status, status)})
        if picked == "enabled" and key in counts:
            rule_hits.hit(store, "environment-attempts", key, counts[key], "owner-field-check", result)
        if status == "again":
            offer(store, revision, subject)
    return True


def release(store, revision):
    fields, passed = work_marks.fields(store, revision) | builder_fields(store, revision), {}
    for key, (_, item, result) in _latest(store, revision).items():
        subject = item["subject"]
        if result.get("status") in {"enabled", "verified"}:
            continue
        details = " ".join(filter(None, (subject["reason"], subject["owner_action"])))
        why = loop.owner_history(store, revision, [key], details)
        if result.get("status") == "pass":
            passed[key] = why
        else:
            fields[key] = {"check": subject["check"], "why": why}
    return fields, passed
