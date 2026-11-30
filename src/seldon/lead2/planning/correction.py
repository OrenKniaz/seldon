"""C4/C10: apply a planner's correction to its rejected draft by record ID."""

from collections import Counter, defaultdict

from seldon.lead2.store.contracts import TITLE
from seldon.shared.answers import Mismatch
from seldon.shared.schema import array, choice, obj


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


def question(original, reason, draft):
    addresses = _addresses(draft)
    fields = original["schema"]["properties"]["answer"]["properties"]
    operations = []
    for field, schema in fields.items():
        value = schema.get("items", schema)
        operations.append(obj(field=choice(field), id=TITLE, value={"anyOf": [value, {"type": "null"}]}))
    schema = obj(answer=obj(changes=array({"anyOf": operations}), correction_note={"type": "string"}))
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
    request = {**original, "prompt": prompt, "schema": schema, "renderContext": {"lead2": True},
               "facts": {"Owner's words": "", "Rejected draft addresses": shown}}
    return request, lambda patch: _apply(draft, addresses, patch)


def _apply(draft, addresses, patch):
    answer = {**draft, "correction_note": patch["correction_note"]}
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
