"""C4/C10: apply a planner's correction to its rejected draft by record ID."""

from collections import Counter, defaultdict

from seldon.lead2.common import chat, repeated_work as loop
from seldon.lead2.store.contracts import TITLE
from seldon.shared import rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.decisions import Waiting
from seldon.shared.schema import array, choice, obj
from seldon.shared.states import advance

PENDING = "lead2_correction_open"


def scope(cursor):
    return f"correction:{cursor.state}:{cursor.requestedChange or cursor.A or cursor.kickoff}"


def pending(store, cycle):
    return next((row["issues"] for _, _, row in reversed(store.records(PENDING)) if row["scope"] == cycle), {})


def prepare(store, revision, cycle):
    issues = pending(store, cycle)
    if issues and issues.keys() <= loop.limits(store, cycle).keys():
        return _park(store, cycle, issues)
    waiting = loop.exhausted_counts(store, cycle, issues)
    if waiting:
        with store.transaction():
            cursor = store.cursor()
            recent = [row for _, _, row in store.records(loop.ROUND)
                      if row["scope"] == cycle and row["phase"] == "correction"][-loop.ROUTE_AFTER:]
            history_ids = {key for row in recent for key in row["ids"]}
            request = loop.offer(store, revision, cycle, {key: issues[key] for key in waiting},
                                 "How should we handle these unresolved plan corrections?",
                                 can_report=bool(cursor.leadPlan and not cursor.requestedChange), history_ids=history_ids)
            if request:
                cause = store.records(PENDING)[-1][0]
                for key, count in waiting.items():
                    rule_hits.hit(store, "planning-correction-attempts", key, count, "ask-owner", cause,
                                  request=request)
        raise Waiting()
    return issues


def failed(store, cycle, attempt, field, reason, answer):
    if any(row["source"] == attempt for _, _, row in store.records(loop.ATTEMPT)):
        return
    issue = {f"draft:{field}": reason}
    attempted = answer.get("correction_note") or answer.get("reason") or "Returned a draft."
    loop.record(store, cycle, attempt, issue, answer, tried=attempted, failed=issue)
    loop.round_result(store, cycle, "correction", attempt, issue, [])
    store.record(PENDING, {"scope": cycle, "issues": issue})


def accepted(store, cycle, source, answer, issues):
    if not issues:
        return
    loop.record(store, cycle, source, issues, answer,
                tried=answer.get("correction_note") or answer.get("reason") or "Revised the draft.", failed=issues)
    loop.round_result(store, cycle, "correction", source, issues, issues.keys() - loop.limits(store, cycle).keys())
    _notes(store, cycle, store.cursor().review or source)
    store.record(PENDING, {"scope": cycle, "issues": {}})


def _notes(store, cycle, review):
    for key, row in loop.limits(store, cycle).items():
        reason = " ".join(filter(None, (row["reason"], row["owner_need"])))
        store.record("lead2_planning_note", {"id": key, "reason": reason, "review": review,
                                             "environment_bound": row["environment_bound"], "limited": True,
                                             "correction": True})


def _park(store, cycle, issues):
    cursor = store.cursor()
    if cursor.leadPlan and not cursor.requestedChange and cursor.state in {"L2-SPEC", "L2-REVIEW"}:
        ref = store.record(PENDING, {"scope": cycle, "issues": {}})
        _notes(store, cycle, cursor.review or ref)
        if cursor.state == "L2-REVIEW":
            advance(store, "reviewed", ref, review=cursor.review or ref)
        else:
            advance(store, "planned", ref, review=None)
        return True
    chat.pause_run(store, "Planning needs a usable draft before B. " + " ".join(issues.values()))


def reply(store, spec, user, ref, item):
    def apply(choice, words, raw, subject):
        cycle = subject["loop_scope"]
        if choice == "report":
            loop.defer(store, cycle, raw, subject["loop_issues"])
        elif words:
            store.record("lead2_correction_direction", {"scope": cycle, "words": words})
    return loop.reply(store, spec, user, ref, item, apply)


def _addresses(draft) -> dict[str, dict[str, int | None]]:
    """Map IDs under their owning field to original row offsets, or None for a scalar."""
    addresses = {}
    for field, value in draft.items():
        if not isinstance(value, list):
            addresses[field] = {field: None}
            continue
        rows = {f"{field}:{offset + 1}": offset for offset in range(len(value))}
        names = [row.get("ref") or row.get("id") if isinstance(row, dict) else row for row in value]
        counts = Counter(names)
        # Positional IDs retain their meaning even if a draft name collides with one.
        rows.update({name: offset for offset, name in enumerate(names)
                     if isinstance(name, str) and name and counts[name] == 1 and name not in rows})
        addresses[field] = rows
    return addresses


def question(store, revision, cycle, original, reason, draft, attempt, field, *, track=True):
    issues = {}
    if track:
        failed(store, cycle, attempt, field, reason, draft)
        issues = prepare(store, revision, cycle)
    addresses = _addresses(draft)
    fields = original["schema"]["properties"]["answer"]["properties"]
    operations = []
    for field, schema in fields.items():
        if field in loop.RETURN_FIELDS:
            continue
        value = schema.get("items", schema)
        operations.append(obj(field=choice(field), id=TITLE, value={"anyOf": [value, {"type": "null"}]}))
    schema = obj(answer=obj(**loop.RETURN_FIELDS, changes=array({"anyOf": operations}),
                            correction_note={"type": "string"}))
    # Each row shows its preferred ID. The consumer also accepts its original positional ID.
    shown = {field: list({offset: ref for ref, offset in rows.items()}.values())
             for field, rows in addresses.items() if rows}
    prompt = (
        f"{reason}\nSend only corrections to your last draft. Use an address listed under its field as id. "
        "Supply the corrected record as value, or null to remove a list item. "
        "To add a new list item, use an empty id and supply its value. "
        "Leave all other records and links alone. If a fix cannot be made, omit the bad record and "
        "explain in correction_note. Otherwise leave correction_note empty."
    )
    facts = {"Owner's words": "", "Rejected draft addresses": shown}
    if direction := original["facts"].get("Owner correction direction"):
        facts["Owner correction direction"] = direction
    prompt, facts = loop.brief(store, cycle, issues, prompt, facts)
    request = {**original, "prompt": prompt, "schema": schema, "renderContext": {"lead2": True}, "facts": facts}
    return request, lambda patch: _apply(draft, addresses, patch)


def _apply(draft, addresses, patch):
    answer = {**draft, **{key: patch[key] for key in loop.RETURN_FIELDS}, "correction_note": patch["correction_note"]}
    replacements, additions = defaultdict(dict), defaultdict(list)
    scalars = set()
    for change in patch["changes"]:
        field, ref, value = change["field"], change["id"], change["value"]
        if isinstance(draft[field], list):
            if not ref and value is not None:
                additions[field].append(value)
                continue
            if ref in addresses[field]:
                replacements[field][addresses[field][ref]] = value
                continue
        elif ref in addresses[field] and value is not None and field not in scalars:
            answer[field] = value
            scalars.add(field)
            continue
        raise Mismatch(field, f"Use an ID from the rejected draft for {field}: {ref!r}.")
    for field in replacements.keys() | additions.keys():
        retained = (replacements[field].get(offset, row) for offset, row in enumerate(draft[field]))
        answer[field] = [row for row in retained if row is not None] + additions[field]
    return answer
