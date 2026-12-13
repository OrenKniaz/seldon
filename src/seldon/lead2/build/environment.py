"""R17: keep owner access requests independent of the controller's blocking decision."""

from pathlib import Path

from seldon.lead2.common import chat, repeated_work as loop
from seldon.lead2.common.field_access import access_fields
from seldon.shared import inference, owner_cards, rule_hits
from seldon.shared.schema import TEXT, obj
from seldon.shared.states import LEAD2_WALK, advance
from .build_brief import question

GATE = "Enable verification"
RESULT = "lead2_environment_result"


def _needs(subject):
    return subject.get("needs") or {chat.ROUND: subject}


def _latest(store, revision):
    results = {}
    for _, _, row in store.records(RESULT):
        results.setdefault((row["request"], row.get("id")), {}).update(row)
    latest = {}
    for ref, _, item in store.records("decision_request"):
        if item["gate"] != GATE:
            continue
        subject = item["subject"]
        for need in _needs(subject).values():
            key = need["id"]
            result = results.get((ref, key), results.get((ref, None), {}))
            if need.get("walkOnly") and subject["lead2_revision"] != revision:
                continue
            # Remember the answer. Permission and evidence belong to the revision that received them.
            if result and result.get("revision", subject["lead2_revision"]) != revision:
                result = dict(result, status="field")
            latest[key] = ref, need, result
    return latest


def pending(store, revision):
    current = _latest(store, revision)
    rows = sorted(current.values(), key=lambda row: not row[1].get("walkOnly"))
    offers = {ref: store.read(ref) for ref, _, result in rows if not result}
    for ref, item in offers.items():
        # A changed input can leave the other choices on the original card open.
        if needs := item["subject"].get("needs"):
            active = {g: row for g, row in needs.items() if current[row["id"]][0] == ref}
            if len(active) != len(needs):
                item["subject"]["needs"] = active
                ask = item["ask"]
                ask["groups"] = [g for g in ask["groups"] if g["id"] in active]
                ask["proposal"] = "\n\n".join(g["question"] for g in ask["groups"])
    return offers


def _changed(store, provider, before, after):
    if before == after:
        return False
    draft = question("LEAD2-ACCESS-CHANGE", obj(changed={"type": "boolean"}, reason=TEXT),
                     "Does this require materially different access, action or limits from the owner? "
                     "A paraphrase or another failed attempt does not change the need.",
                     **{"Previous need": before, "Proposed need": after})
    return inference.call(store, provider, draft)[1]["changed"]


def requests(store, provider, revision, delivery, plan):
    fields = access_fields(plan)
    needs = {}
    for row in delivery["outcomes"].values():
        for key in row.get("inputs", ()):
            if row["probe"] or key not in needs:
                needs[key] = row
    current = _latest(store, revision)
    batch = []
    changes = delivery["access_changes"]
    for key, row in (needs | delivery["marks"]).items():
        field = fields.get(key, {})
        if field.get("deferred"):
            continue
        # A shared blocker describes the outcome. Each input has its own approved check.
        planned = field.get("need")
        check = changes.get(key, planned or row["need"])
        if key in current:
            previous = current[key][1]
            if planned and planned == previous.get("planned") and key not in changes:
                continue
            if not _changed(store, provider, previous["check"], check):
                continue
        action = row.get("question", "")
        if check != row["need"] and len(row.get("inputs", ())) <= 1:
            action = " ".join(filter(None, (row["need"], action)))
        batch.append(dict(id=key, check=check, planned=planned, owner_action=action,
                          reason=field.get("stand_in", ""), environment_check=row["probe"]))
    return batch


def offer(store, revision, batch, walk_options=None):
    choices = walk_options or chat.options(
        ("enabled", "Make it available", "Choose when ready. Run only the stated check within your limits."),
        ("field", "Skip for now", "Use the approved stand-in if available. Keep the real check owed."),
    )
    title = "How should the walk continue?" if walk_options else "Can you make this available?"
    needs = {chat.ROUND if len(batch) == 1 else f"need-{i}": row for i, row in enumerate(batch, 1)}
    groups, lines = [], []
    for group, row in needs.items():
        probe = row["environment_check"]
        text = "\n".join(filter(None, [row["check"], row["owner_action"],
                                      "Local check: " + row["reason"] if row["reason"] else "",
                                      "Builder report (unverified): " + probe if probe else ""]))
        lines.append(text)
        groups.append(chat.group(group, text if not walk_options else title, choices))
    with store.transaction():
        subject = batch[0] if len(batch) == 1 else dict(needs=needs)
        ref = chat.request(store, GATE, revision, groups, proposal="\n\n".join(lines), summary=title,
                           background=True, **subject)
        for row in batch:
            rule_hits.hit(store, "environment-prerequisite", row["id"], 1, "ask-owner-for-access", ref, request=ref)


def walk_choice(store, revision, key, need, choices):
    if key not in _latest(store, revision):
        offer(store, revision, [dict(id=key, check=need, owner_action="", reason="", environment_check="",
                                      walkOnly=True)], choices)
    _, _, result = _latest(store, revision)[key]
    if not result:
        chat.pause_run(store, need)
    return result


def held(store, revision, granted=()):
    unavailable = release(store, revision)[0].keys() - set(granted)
    delivery = store.cursor().leadReturn
    last = store.read(delivery) if delivery else {}
    dependencies = last.get("dependencies", {})
    return unavailable | {ref for key in unavailable for ref in dependencies.get(key, ())}


def consume(store, revision, provider):
    for ref, item in pending(store, revision).items():
        if response := owner_cards.deliver(store, {"request": ref}):
            return _reply(store, revision, provider, ref, item, response)
    return False


def _reply(store, revision, provider, ref, item, response):
    reply, words, choices = chat.read_reply(store, lambda _: response, ref, item)
    needs = _needs(item["subject"])
    picks = {}
    for choice in choices:
        group = choice["group"]
        if group not in needs:
            continue
        need = needs[group]
        picked = choice["optionId"]
        if picked == "other" and not need.get("walkOnly"):
            picked = loop.owner_direction(
                store, provider, "LEAD2-BUILD-DIRECTION", item["ask"]["groups"][0]["options"],
                choice["text"] or words, **{"Environment request": need["check"],
                                           "Readiness": "Only explicit permission now enables access. "
                                                        "For a future offer, choose clarify."})["option"]
        limits = reply.get("words") if picked == "enabled" or len(needs) == 1 else ""
        picks[group] = picked, choice["text"] or limits or choice["label"]
    with store.transaction():
        clarify = picks.keys() != needs.keys() or any(p == "clarify" for p, _ in picks.values())
        reason = "Choose whether to grant or skip each access request."
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                          "rejected": clarify, **({"reason": reason} if clarify else {})})
        if clarify:
            return True
        enabled = None
        for group, (picked, limits) in picks.items():
            key = needs[group]["id"]
            result = store.record(RESULT, dict(request=ref, id=key, revision=revision, status=picked,
                                               reply=raw, limits=limits))
            disposition = "enabled" if picked == "enabled" else "owner-field-check"
            rule_hits.resolve(store, ref, result, {key: "walk-" + picked if needs[group].get("walkOnly") else disposition})
            if picked == "enabled":
                enabled = result
        if enabled and store.cursor().state == LEAD2_WALK:
            advance(store, "repair", enabled, decision=None, failure="")
    return True


def grants(store, revision):
    return {key: dict(request=ref, check=item["check"],
                      limits=result.get("limits") or store.read(result["reply"])["words"])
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
        store.record(RESULT, dict(request=grant["request"], id=key, revision=execution["revision"], candidate=candidate,
                                  delivery=delivery, status="verified" if proven else "field",
                                  observed=observed, file=str(folder / file) if file else None))


def release(store, revision):
    fields, verified = {}, {}
    for key, (ref, subject, result) in _latest(store, revision).items():
        if subject.get("walkOnly") or result.get("status") == "superseded":
            continue
        if result.get("status") == "verified" and result.get("candidate") == store.cursor().candidate:
            verified[key] = result
        else:
            why = result.get("observed") or subject["owner_action"] or "Real check still owed."
            if probe := subject.get("environment_check"):
                why += f" Builder report (unverified): {probe}"
            fields[key] = {"check": subject["check"], "why": why}
            if reply := result.get("reply"):
                fields[key]["earlier_answer"] = result.get("limits") or store.read(reply)["words"]
    return fields, verified
