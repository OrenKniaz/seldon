"""R15: count attempts by ID, carry their history, and route declared limits."""

from seldon.shared.schema import TEXT, array, obj

_BOOL = {"type": "boolean"}
_DETAILS = dict(id=TEXT, reason=TEXT, owner_need={"type": "string"}, environment_bound=_BOOL)
RETURN_FIELDS = dict(retry=array(obj(**_DETAILS, different=_BOOL)), cannot_complete=array(obj(**_DETAILS)))
GUIDE = (
    "Before working on each ID in Earlier attempts, decide whether a new approach or new information "
    "makes this try materially different. Put that decision in retry with the ID and reason. "
    "If different is true, use the approach you described in this turn. If false, leave the item alone "
    "and say what the owner would need. It is a good outcome to report work you cannot complete here. "
    "Use cannot_complete for any other item you judge cannot be completed here. "
    "Set environment_bound when the owner can check it in the required environment."
)

ATTEMPT = "lead2_loop_attempt"
ROUND = "lead2_loop_round"
GATE = "Repeated work"
ROUTE_AFTER = 3


def _same_scope(left, right):
    return left == right or type(left) is int and type(right) is int


def history(store, scope, ids):
    result = {key: [] for key in ids}
    events = store.records(ATTEMPT) + list(_retained_build(store, scope, result))
    for _, _, row in sorted(events, key=lambda entry: int(entry[0][1:])):
        if not _same_scope(row["scope"], scope):
            continue
        for key in result.keys() & row["items"].keys():
            item = row["items"][key]
            tries = result[key]
            tries.append(dict(attempt=len(tries) + 1, **item))
    return result


def _retained_build(store, scope, ids):
    for ref, _, row in store.records("lead2_return"):
        if not _same_scope(row.get("revision"), scope) or "loopSource" in row:
            continue
        items = {item["id"]: dict(tried=row.get("note", "")[:400], still_open=item["check"][:400], attempted=True)
                 for item in row.get("remaining", ()) if item["id"] in ids}
        if items:
            yield ref, ATTEMPT, {"scope": scope, "items": items}


def exhausted(store, scope, ids):
    return {key for key, tries in history(store, scope, ids).items()
            if repeated_rounds(tries, lambda row: row["attempted"])}


def context(store, scope, ids):
    return {key: tries[-ROUTE_AFTER:] for key, tries in history(store, scope, ids).items() if tries}


def brief(store, scope, ids, prompt, facts):
    earlier = {**facts.get("Earlier attempts", {}), **context(store, scope, ids)}
    return prompt + "\n\n" + GUIDE, {**facts, **({"Earlier attempts": earlier} if earlier else {})}


def owner_history(store, scope, ids, summary):
    lines = [summary]
    for key, tries in history(store, scope, ids).items():
        lines.append(f"\n{key}")
        for row in tries:
            detail = " ".join(dict.fromkeys(filter(None, (row.get("status"), row.get("difference"), row["tried"],
                                                          row["still_open"], row.get("reason"), row.get("owner_action")))))
            lines.append(f"- Attempt {row['attempt']} · {detail}")
    return "\n".join(lines)


def round_result(store, scope, phase, source, ids, verified):
    prior = {key for _, _, row in store.records(ROUND) if _same_scope(row["scope"], scope)
             for key in row["verified"]}
    store.record(ROUND, {"scope": scope, "phase": phase, "source": source, "ids": sorted(ids),
                         "verified": sorted(set(verified) - prior)})


def stagnant(store, scope, phase, after=None):
    rounds = [row for ref, _, row in store.records(ROUND) if _same_scope(row["scope"], scope)
              and row["phase"] == phase and (not after or int(ref[1:]) > int(after[1:]))][-ROUTE_AFTER:]
    return set().union(*(row["ids"] for row in rounds)) if repeated_rounds(rounds, lambda row: not row["verified"]) else set()


def record(store, scope, source, ids, answer, *, tried, failed, statuses=None, work_attempt=True):
    """Consume the agent's decision only for IDs this turn owns."""
    ids = set(ids)
    retry = {row["id"]: row for row in answer.get("retry", ()) if row["id"] in ids}
    limits = declared_limits(answer, ids)
    items = {}
    for key in sorted(ids):
        method = tried if isinstance(tried, str) else tried.get(key, "")
        attempted = work_attempt and retry.get(key, {}).get("different") is not False
        row = {"tried": method[:400], "still_open": failed.get(key, "")[:400], "attempted": attempted}
        if item := (statuses or {}).get(key):
            row.update({name: item[name] for name in ("status", "reason", "owner_action")})
        if key in retry and retry[key]["different"]:
            row["difference"] = retry[key]["reason"][:400]
        if key in limits:
            row["limit"] = {name: limits[key][name] for name in ("reason", "owner_need", "environment_bound")}
        items[key] = row
    if items:
        store.record(ATTEMPT, {"scope": scope, "source": source, "items": items})
    return limits.keys()


def declared_limits(answer, ids):
    limits = {row["id"]: row for row in answer.get("cannot_complete", ()) if row["id"] in ids}
    limits.update({row["id"]: row for row in answer.get("retry", ()) if row["id"] in ids and row["different"] is False})
    return limits


def limits(store, scope):
    return {key: {**item["limit"], "source": row["source"], "check": item["still_open"]}
            for _, _, row in store.records(ATTEMPT) if row["scope"] == scope
            for key, item in row["items"].items() if "limit" in item}


def defaults(body, schema):
    if isinstance(body, dict):
        return {**{key: [] for key in RETURN_FIELDS if key in schema["properties"]}, **body}
    return body


def offer(store, revision, scope, issues, question, *, can_report=True, history_ids=(), **subject):
    from . import chat

    choices = chat.options(("pause", "Pause here", "Wait for the owner to resume."))
    if can_report:
        choices[:0] = chat.options(("report", "Carry it to release notes", "Keep the open items visible at C."))
    else:
        choices += chat.options(("report", "Keep the draft issue", "Record the limit and wait for a usable plan."))
    proposal = owner_history(store, scope, issues.keys() | set(history_ids), "\n".join(issues.values()))
    chat.request(store, GATE, revision, [chat.group(chat.ROUND, question, choices)],
                 proposal=proposal, summary=question, loop_scope=scope, loop_issues=issues, **subject)


def reply(store, spec, user, ref, item, apply):
    from dataclasses import replace
    from seldon.shared.decisions import Waiting
    from . import chat

    response, words, choices = chat.read_reply(store, user, ref, item)
    choice = choices[0]["optionId"]
    subject = item["subject"]
    with store.transaction():
        cursor = store.cursor()
        if cursor.decision != ref:
            return None, "", None
        if spec.snapshot().revision != subject["lead2_revision"]:
            store.cursor(replace(cursor, decision=None))
            return None, "", None
        raw = store.record("user_words", {**response, "words": words, "origin": item["origin"]})
        store.cursor(replace(cursor, decision=None, failure=""))
        if choice == "pause":
            chat.set_paused(store, True)
        if choice != "pause":
            apply(choice, chat.reply_text(response, choices), raw, subject)
    if choice == "pause":
        raise Waiting()


def defer(store, scope, source, issues):
    rows = [dict(id=key, reason=reason, owner_need="", environment_bound=False) for key, reason in issues.items()]
    record(store, scope, source, issues, {"cannot_complete": rows}, tried="Owner carried this to C.", failed=issues,
           work_attempt=False)


def repeated_rounds(rounds, matches):
    return sum(matches(round_) for round_ in rounds) >= ROUTE_AFTER


def owner_direction(store, provider, kind, choices, words, *, work_ids=(), **facts):
    from seldon.lead2.build.build_brief import question
    from seldon.shared import inference
    from seldon.shared.schema import REFS, TEXT, choice, obj

    prompt = ("Read the owner's words and choose the option they asked for. "
              "If their intention is unclear, choose clarify.")
    fields = dict(option=choice(*(row["id"] for row in choices), "clarify"), reason=TEXT)
    if work_ids:
        fields["work_ids"] = REFS
        prompt += " Select only the listed work IDs the owner referred to."
    draft = question(
        kind, obj(**fields), prompt, **{"Owner's words": words, "Displayed options": choices, **facts},
    )
    _, answer = inference.call(store, provider, draft)
    return answer
