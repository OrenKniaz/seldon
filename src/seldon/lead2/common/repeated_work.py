"""R15: count attempts by ID, carry their history, and route declared limits."""

from seldon.shared import rule_hits
from seldon.shared.schema import TEXT, array, obj

_BOOL = {"type": "boolean"}
_DETAILS = dict(id=TEXT, reason=TEXT, owner_need={"type": "string"}, environment_bound=_BOOL)
RETURN_FIELDS = dict(retry=array(obj(**_DETAILS, different=_BOOL)), cannot_complete=array(obj(**_DETAILS)))
GUIDE = ("For IDs you retry, use Earlier attempts to say whether your approach is materially different "
         "and why. Report it in retry. If it is the same, say what the owner would need. "
         "Use cannot_complete for work you cannot complete here. Set environment_bound for owner field checks.")

ATTEMPT = "lead2_loop_attempt"
ROUND = "lead2_loop_round"
GATE = "Repeated work"
ROUTE_AFTER = 3


def _same_scope(left, right):
    return left == right or type(left) is int and type(right) is int


def history(store, scope, ids, *, work=None, after=None):
    result = {key: [] for key in ids}
    for ref, _, row in store.records(ATTEMPT):
        if not _same_scope(row["scope"], scope) or work is not None and work != row.get("work", False):
            continue
        for key in result.keys() & row["items"].keys():
            if after and int(ref[1:]) <= after.get(key, 0):
                continue
            item = row["items"][key]
            tries = result[key]
            tries.append(dict(attempt=len(tries) + 1, **item))
    return result


def exhausted_counts(store, scope, ids):
    after = {}
    for ref, _, row in store.records(rule_hits.RESOLUTION):
        directed = {key for key, action in row["items"].items()
                    if action in {"send-owner-direction", "retry-on-resume", "retry", "skip"}}
        if not directed or not store.read(row["receipt"])["words"].strip():
            continue
        if _same_scope(store.read(row["request"])["subject"]["loop_scope"], scope):
            after.update(dict.fromkeys(directed, int(ref[1:])))
    return {key: count for key, tries in history(store, scope, ids, work=False, after=after).items()
            if (count := sum(row["attempted"] for row in tries)) >= ROUTE_AFTER}


def context(store, scope, ids, *, work=None):
    return {key: tries[-ROUTE_AFTER:] for key, tries in history(store, scope, ids, work=work).items() if tries}


def brief(store, scope, ids, prompt, facts):
    earlier = {**facts.get("Earlier attempts", {}), **context(store, scope, ids)}
    return prompt + "\n\n" + GUIDE, {**facts, **({"Earlier attempts": earlier} if earlier else {})}


def owner_history(store, scope, ids, summary, *, work=None):
    lines = [summary]
    for key, tries in history(store, scope, ids, work=work).items():
        lines.append(f"\n{key}")
        for row in tries:
            detail = " ".join(dict.fromkeys(filter(None, (row.get("status"), row.get("difference"), row["tried"],
                                                          row["still_open"], row.get("reason"), row.get("owner_action")))))
            lines.append(f"- Attempt {row['attempt']} · {detail}")
    return "\n".join(lines)


def round_result(store, scope, phase, source, ids, verified, *, changed=False):
    prior = {key for _, _, row in store.records(ROUND) if _same_scope(row["scope"], scope)
             for key in row["verified"]}
    store.record(ROUND, {"scope": scope, "phase": phase, "source": source, "ids": sorted(ids),
                         "verified": sorted(set(verified) - prior), "changed": changed})


def record(store, scope, source, ids, answer, *, tried, failed, work_attempt=True, changed_work=None,
           count_withheld=False):
    """Consume the agent's decision only for IDs this turn owns."""
    ids = set(ids)
    retry = {row["id"]: row for row in answer.get("retry", ()) if row["id"] in ids}
    limits = declared_limits(answer, ids, include_retry=changed_work is None)
    items = {}
    for key in sorted(ids):
        method = tried if isinstance(tried, str) else tried.get(key, "")
        attempted = work_attempt and (count_withheld or changed_work is not None
                                      or retry.get(key, {}).get("different") is not False)
        row = {"tried": method[:400], "still_open": failed.get(key, "")[:400], "attempted": attempted}
        if changed_work is not None:
            row["changed"] = key in changed_work
        if key in retry:
            row.update(difference=retry[key]["reason"][:400], owner_action=retry[key]["owner_need"][:400])
        if key in limits:
            row["limit"] = {name: limits[key][name] for name in ("reason", "owner_need", "environment_bound")}
        items[key] = row
    if items:
        with store.transaction():
            ref = store.record(ATTEMPT, {"scope": scope, "source": source, "items": items,
                                         **({"work": True} if changed_work is not None else {})})
            if work_attempt:
                for key in sorted(limits):
                    action = "owner-field-check" if limits[key]["environment_bound"] else "carry-unverified"
                    rule_hits.hit(store, "declared-limit", key, 1, action, ref)


def declared_limits(answer, ids, *, include_retry=True):
    limits = {row["id"]: row for row in answer.get("cannot_complete", ()) if row["id"] in ids}
    if include_retry:
        limits.update({row["id"]: row for row in answer.get("retry", ()) if row["id"] in ids and not row["different"]})
    return limits


def limits(store, scope):
    legacy = {row["loopSource"] for _, _, row in store.records("lead2_return")
              if row["revision"] == scope and "loopSource" in row}
    return {key: {**item["limit"], "source": row["source"], "check": item["still_open"]}
            for _, _, row in store.records(ATTEMPT) if row["scope"] == scope
            for key, item in row["items"].items() if "limit" in item
            and (row["source"] not in legacy or item.get("status") == "cannot_complete")}


def defaults(body, schema):
    if isinstance(body, dict):
        return {**{key: [] for key in RETURN_FIELDS if key in schema["properties"]}, **body}
    return body


def work_guard(store, scope, ids):
    rows = store.records("lead2_build_direction") + store.records("lead2_walk_repair")
    directions = {int(ref[1:]): row["threshold"] for ref, _, row in rows
                  if "threshold" in row and _same_scope(row["revision"], scope)}
    after = {key: seq for seq in sorted(directions) for key in directions[seq]}
    attempts = history(store, scope, ids, work=True, after=after)
    capped = {key for key, tries in attempts.items() if len(tries) >= ROUTE_AFTER}
    return attempts, capped, after.keys()


def work_options(history, reasked, keep="continue", report="report"):
    from . import chat

    retry = (keep, "Repair these findings", "Try another repair and recheck the result.")
    field = ("field", "Make it an owner check at C", "Continue with this item unverified.")
    notes = (report, "Carry it to release notes", "Disclose the unresolved work at C.")
    changed = any(row.get("changed") for tries in history for row in tries)
    first = field if reasked else retry if changed else notes
    return chat.options(first, *(option for option in (retry, field, notes) if option != first))


def notices(store, scope, issues, *, before=None):
    """Count the edits once. Include their provider retries in spend."""
    sources = {row["source"] for ref, _, row in store.records(ATTEMPT)
               if row["scope"] == scope and (not before or int(ref[1:]) < int(before[1:]))
               and any(row["items"].get(k, {}).get("attempted") for k in issues)}
    calls = {store.read(ref).get("attempt", ref) for ref in sources}
    for ref, _, row in reversed(store.records("attempt")):
        if ref in calls and row.get("retryOf"):
            calls.add(row["retryOf"])
    metrics = {m["attempt"]: m for _, _, m in store.records("lead2_call_metric")}

    def total(field, unit):
        values = [metrics.get(ref, {}).get(field) for ref in calls]
        if not values or None in values:
            return f"{unit} unavailable"
        estimate = field == "freshPlusOutputTokens" and any(
            (metrics[ref].get("usage") or {}).get("approximate") for ref in calls)
        return ("about " if estimate else "") + f"{sum(values):,.0f} {unit}"

    issue = ("Seldon couldn’t write the plan down." if scope.startswith("correction:")
             else next(iter(issues.values())).splitlines()[0])
    seconds = total("elapsedSeconds", "seconds")
    tokens = total("freshPlusOutputTokens", "fresh + output tokens")
    count = len(sources)
    return [issue, f"{count} {'attempt' if count == 1 else 'attempts'} so far · {seconds} · {tokens}"]


def edit_group():
    from . import chat

    return chat.group(chat.ROUND, "How should we continue?", chat.options(
        ("retry", "Retry", "Ask the planner to fix this draft."),
        ("pause", "Pause here", "Retry when you resume."),
        ("skip", "Skip my correction", "Continue with the saved plan without the change quoted above.")))


def offer(store, revision, scope, issues, *, correction):
    from . import chat

    messages = notices(store, scope, issues)
    messages.insert(0, f"Your correction isn’t in the plan yet. You asked for this change\n“{correction}”")
    group, proposal = edit_group(), "\n".join(issues.values())
    return chat.request(store, GATE, revision, [group], proposal=proposal, summary=group["question"],
                        details={"notices": messages},
                        loop_scope=scope, loop_issues=issues)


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
            store.record("user_words", {**response, "words": words, "origin": item["origin"],
                         "rejected": True, "reason": "The plan changed before this reply could be applied."})
            store.cursor(replace(cursor, decision=None))
            return None, "", None
        raw = store.record("user_words", {**response, "words": words, "origin": item["origin"]})
        pause = choice == "pause"
        action = {"pause": "retry-on-resume", "other": "send-owner-direction",
                  "report": "carry-unverified"}.get(choice, choice)
        rule_hits.resolve(store, ref, raw, dict.fromkeys(subject["loop_issues"], action))
        store.cursor(replace(cursor, decision=None, failure=""))
        if choice not in {"retry", "pause"}:
            apply(choice, chat.reply_text(response, choices), raw, subject)
        if pause:
            chat.set_paused(store, True)
    if pause:
        raise Waiting()


def defer(store, scope, source, issues, *, field=False):
    rows = [dict(id=key, reason=reason, owner_need="", environment_bound=field) for key, reason in issues.items()]
    record(store, scope, source, issues, {"cannot_complete": rows}, tried="Owner carried this to C.", failed=issues,
           work_attempt=False)


def owner_direction(store, provider, kind, choices, words, *, work_ids=(), previous=None, binding=None, **facts):
    from seldon.lead2.build.build_brief import question
    from seldon.shared import inference
    from seldon.shared.schema import TEXT, array, choice, obj

    prompt = ("Read the owner's words and choose the option they asked for. "
              "If their intention is unclear, choose clarify.")
    fields = dict(option=choice(*(row["id"] for row in choices), "clarify"), reason=TEXT)
    if work_ids:
        fields["work_ids"] = array(choice(*work_ids))
        facts["Findings"] = work_ids
        prompt += (" The owner chose Fix. Select the findings they mean, respecting exclusions. "
                   "Use all for instructions that apply to the whole list. If unclear, return no IDs.")
    if previous is not None:
        fields.update(continuation=choice("", "now", "after-check"), condition={"type": "string"})
        facts["Earlier continuation"] = previous
        prompt += (" Retain the earlier continuation unless the new words change it. If they want to see "
                   "the change before proceeding, leave continuation empty, including on approval. "
                   "On approval retain or withdraw the existing continuation; new conditions require refinement.")
    draft = question(
        kind, obj(**fields), prompt, **{"Owner's words": words, "Displayed options": choices, **facts},
    )
    def check(answer):
        if previous is not None and answer["continuation"] == "after-check" and not answer["condition"].strip():
            raise ValueError("After-check needs an observable condition.")

    source, answer = inference.call(store, provider, draft, check=check, binding=binding)
    return {**answer, "answerRef": source} if binding is not None else answer
