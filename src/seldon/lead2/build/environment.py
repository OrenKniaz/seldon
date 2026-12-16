"""R17: keep owner access requests independent of the controller's blocking decision."""

from hashlib import sha256
from pathlib import Path

from seldon.lead2.common import chat, repeated_work as loop
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common.owner_decisions import GATE, RESULT, access, answers, needs_for
from seldon.shared import gitwork, inference, owner_cards, rule_hits
from seldon.shared.schema import REFS, TEXT, choice, obj
from seldon.shared.states import LEAD2_WALK, advance
from seldon.shared.store import encode
from .build_brief import normalise, question


def review(store, provider, last, proposals, other):
    """Reuse only the same review inputs. W3 still checks the candidate after repairs."""
    source = store.cursor().leadReturn
    if gitwork.git(last["workspace"], "rev-parse", "HEAD") != last["candidate"]:
        chat.pause_run(store, "Builder HEAD changed. Restore the returned candidate before review.")
    facts = store.read(store.read(last["attempt"])["question"])["facts"]
    outcomes = facts["Approved spec"]["outcomes"]
    approved = {key: outcomes[key] for key in sorted(proposals.keys() | other.keys())}
    draft = question("REVIEW", obj(confirmed=REFS, reason=TEXT),
                     "Inspect this candidate read-only. Challenge each claim with the strongest permitted "
                     "local check. Confirm only IDs where the named input alone prevents the stated check. "
                     "An owner hold or documented absence suffices. Never connect or change permissions. "
                     "Explain any local defect or unknown. Identify the gap for unexplained outcomes.",
                     Candidate=last["candidate"], **{"Proposed deferrals": proposals, "Other gaps": other,
                     "Owner decisions": facts["Owner decisions"], "Approved outcomes": approved})
    draft["execution"]["inspectProject"] = last["workspace"]
    claim = dict(revision=last["revision"], wave=last["mission"]["destination"], ids=sorted(proposals),
                 evidence=sha256(encode(draft["facts"]).encode()).hexdigest())
    for _, _, prior in reversed(store.records("lead2_environment_review")):
        if prior["claim"] == claim:
            if prior["source"] != source:
                # delivery() projects the decision onto this return, retaining the original answer.
                prior = dict(prior, source=source)
                store.record("lead2_environment_review", prior)
            return prior

    def save(ref, answer):
        ids = proposals.keys() & {key.lstrip("$") for key in answer["confirmed"]}
        store.record("lead2_environment_review", dict(claim=claim, answer=ref, ids=sorted(ids),
                                                      source=source, reason=answer["reason"]))

    inference.call(store, provider, draft, normalise=normalise, consume=save)
    return store.records("lead2_environment_review")[-1][2]


def delivery(store, source):
    """Keep the builder's original report and project the independent decision on its return."""
    last = store.read(source)
    for _, _, review in reversed(store.records("lead2_environment_review")):
        if review["source"] == source:
            for key in review["ids"]:
                last["outcomes"][key].update(status="deferred", review=review["answer"])
            break
    return last


def deferred(delivery):
    return {key: row for key, row in delivery.get("outcomes", {}).items() if row["status"] == "deferred"}


def awaiting_access(store, revision, delivery):
    """A deferred check stays answerable in the background through C."""
    held = {key for row in deferred(delivery).values() for key in row["inputs"]}
    return any(not result and key not in held for key, (_, _, result) in access(store, revision).items())


def pending(store, revision):
    current = access(store, revision)
    rows = sorted(current.values(), key=lambda row: not row[1].get("walkOnly"))
    open_needs = {need["id"]: ref for ref, need, result in rows if not result}
    offers = {ref: store.read(ref) for ref in dict.fromkeys(open_needs.values())}
    for ref, item in offers.items():
        # A changed input can leave the other choices on the original card open.
        if needs := item["subject"].get("needs"):
            active = {g: row for g, row in needs.items() if open_needs.get(row["id"]) == ref}
            if len(active) != len(needs):
                item["subject"]["needs"] = active
                ask = item["ask"]
                ask["groups"] = [g for g in ask["groups"] if g["id"] in active]
                ask["proposal"] = "\n\n".join(g["question"] for g in ask["groups"])
    return offers


def _unsettled(store, provider, decisions, previous, row):
    def unchanged():
        return (previous and previous["check"] == row["check"]
                and (not row["owner_action"] or previous["owner_action"] == row["owner_action"]))

    if unchanged():
        return False
    choices = dict(decisions)
    if previous:
        choices["previous"] = previous["check"]
    draft = question("LEAD2-ACCESS-CHANGE", obj(decision=choice("new", *choices), remaining={"type": "string"},
                                                reason=TEXT),
                     "Which owner decision already answers this need, including the requested action? "
                     "Use its ID for a refusal, repeated attempt or paraphrase. A direction is not approval. "
                     "Approved scope never grants real access. Choose new if unclear or materially changed. "
                     "For a mixed request choose new and put ONLY the unresolved request with the exact check "
                     "and limits in remaining. Otherwise leave remaining empty.",
                     **{"Owner decisions": choices, "Proposed need": row["check"], "Requested action": row["owner_action"]})
    answer = inference.call(store, provider, draft)[1]
    if answer["decision"] != "new":
        return False
    if answer["remaining"]:
        row.update(check=answer["remaining"], owner_action="")
    return not unchanged()


def requests(store, provider, revision, delivery, plan):
    fields = access_fields(plan)
    needs = {}
    for row in delivery["outcomes"].values():
        if row["status"] == "not_yet":
            continue
        for key in row.get("inputs", ()):
            if row["probe"] or key not in needs:
                needs[key] = row
    current = access(store, revision)
    batch = []
    changes = delivery["access_changes"]
    for key, row in (needs | delivery["marks"]).items():
        field = fields.get(key, {})
        if field.get("deferred"):
            continue
        # A shared blocker describes the outcome. Each input has its own approved check.
        planned = field.get("need")
        check = changes.get(key, planned or row["need"])
        previous = current[key][1] if key in current else {}
        if planned and planned == previous.get("planned") and key not in changes:
            continue
        action = row.get("question", "")
        if check != row["need"] and len(row.get("inputs", ())) <= 1:
            action = " ".join(filter(None, (row["need"], action)))
        batch.append(dict(id=key, check=check, planned=planned, owner_action=action,
                          reason=field.get("stand_in", ""), environment_check=row["probe"]))
    if not batch:
        return []
    decisions = answers(store, revision)
    return [row for row in batch if _unsettled(
        store, provider, decisions, current[row["id"]][1] if row["id"] in current else None, row)]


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
    if key not in access(store, revision):
        offer(store, revision, [dict(id=key, check=need, owner_action="", reason="", environment_check="",
                                      walkOnly=True)], choices)
    _, _, result = access(store, revision)[key]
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
            # A real check can require WORK. Finish the independent target before switching back.
            if store.cursor().state == LEAD2_WALK and not item["subject"].get("walkOnly"):
                target = store.records("lead2_walk_target")[-1][0]
                walks = store.records("lead2_walk")
                if not walks or walks[-1][2]["target"] != target:
                    continue
            return _reply(store, revision, provider, ref, item, response)
    return False


def _reply(store, revision, provider, ref, item, response):
    reply, words, choices = chat.read_reply(store, lambda _: response, ref, item)
    needs = needs_for(item["subject"])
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
        if enabled and store.cursor().state == "C":
            advance(store, "repair", enabled, decision=None, failure="")
        if enabled and store.cursor().state == LEAD2_WALK:
            advance(store, "repair", enabled, decision=None, failure="")
    return True


def grants(store, revision):
    return {key: dict(request=ref, check=item["check"],
                      limits=result.get("limits") or store.read(result["reply"])["words"])
            for key, (ref, item, result) in access(store, revision).items()
            if result.get("status") == "enabled"}


def check_results(question, answer, candidate):
    from seldon.lead2.walk.w3 import artifact

    execution = question["execution"]
    reported = {row["id"].lstrip("$"): row for row in answer.get("real_checks", ())}
    for key, grant in question["facts"].get("Granted checks", {}).items():
        row = reported.get(key, {})
        folder = Path(execution["evidence"]).parent
        file = artifact(folder, "findings/" + row.get("file", ""))
        observed = row.get("observed", "")
        proven = row.get("passed") and observed and file and (folder / file).stat().st_size
        yield dict(request=grant["request"], id=key, revision=execution["revision"], candidate=candidate,
                   status="verified" if proven else "field", observed=observed,
                   file=str(folder / file) if file else None)


def release(store, revision):
    fields, verified = {}, {}
    for key, (ref, subject, result) in access(store, revision).items():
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
