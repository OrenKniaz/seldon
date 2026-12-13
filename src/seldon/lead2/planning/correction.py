"""C4/C10: apply a planner's correction to its rejected draft by record ID."""

from collections import Counter, defaultdict
from dataclasses import replace

from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store.contracts import TITLE
from seldon.shared import rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.decisions import Waiting
from seldon.shared.schema import array, choice, obj

PENDING = "lead2_correction_open"


def scope(store):
    # One planning turn can span several calls and owner directions.
    return f"correction:{store.records('transition')[-1][0]}"


def pending(store, cycle):
    return next((row for _, _, row in reversed(store.records(PENDING)) if row["scope"] == cycle), {})


def prepare(store, revision, cycle):
    outstanding = pending(store, cycle)
    issues = outstanding.get("issues", {})
    waiting = loop.exhausted_counts(store, cycle, issues) if issues else {}
    if not waiting:
        return outstanding
    with store.transaction():
        request = loop.offer(store, revision, cycle, issues,
                             "How should we handle these unresolved plan corrections?", can_report=False)
        if request:
            store.cursor(replace(store.cursor(), failure=""))
            cause = store.records(PENDING)[-1][0]
            for key, count in waiting.items():
                rule_hits.hit(store, "planning-correction-attempts", key, count, "ask-owner", cause,
                              request=request)
    raise Waiting()


def failed(store, cycle, attempt, field, reason, answer, draft=None):
    previous = pending(store, cycle)
    # A bad patch still owes the original repair, even if its error is in a different field.
    key = f"draft:{field}"
    if previous.get("draft"):
        draft = draft or previous["draft"]
        if key not in previous["issues"]:
            reason = f"{key} · {reason}"
            key = next(iter(previous["issues"]))
    issue = {key: reason}
    attempted = answer.get("correction_note") or answer.get("reason") or "Returned a draft."
    with store.transaction():
        loop.record(store, cycle, attempt, issue, answer, tried=attempted, failed=issue, count_withheld=True)
        loop.round_result(store, cycle, "correction", attempt, issue, [])
        store.record(PENDING, {"scope": cycle, "issues": issue, "draft": draft})


def accepted(store, cycle, source):
    if issues := pending(store, cycle).get("issues"):
        loop.round_result(store, cycle, "correction", source, issues, issues)
        store.record(PENDING, {"scope": cycle, "issues": {}})


def reply(store, spec, user, ref, item):
    def apply(choice, words, raw, subject):
        if choice == "report":
            # Keep the unresolved draft, never substitute it for a usable plan or review.
            store.cursor(replace(store.cursor(), failure="Resume to retry the unresolved draft."))
        elif words:
            store.record("lead2_correction_direction", {"scope": subject["loop_scope"], "words": words})
    return loop.reply(store, spec, user, ref, item, apply, retry_on_resume=True)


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


def question(store, cycle, original, reason, draft, issues):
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
    links = {ref: row for field, handles in shown.items() if isinstance(draft[field], list)
             for ref, row in zip(handles, draft[field], strict=True)
             if isinstance(row, dict) and "targets" in row}
    if links:
        facts["Draft links"] = links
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
        elif ref in addresses[field] and field not in scalars and (value is not None or isinstance(draft[field], str)):
            answer[field] = "" if value is None else value  # A cleared text field is empty, not missing.
            scalars.add(field)
            continue
        raise Mismatch(field, f"Use an ID from the rejected draft for {field}: {ref!r}.")
    for field in replacements.keys() | additions.keys():
        retained = (replacements[field].get(offset, row) for offset, row in enumerate(draft[field]))
        answer[field] = [row for row in retained if row is not None] + additions[field]
    return answer
