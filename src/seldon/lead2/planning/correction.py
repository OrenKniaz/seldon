"""C4/C10: apply a planner's correction to its rejected draft by record ID."""

from collections import defaultdict

from seldon.shared.answers import Mismatch
from seldon.shared.schema import array, choice, obj
from seldon.lead2.store.contracts import TITLE


def question(original, reason, draft):
    fields = original["schema"]["properties"]["answer"]["properties"]
    operations = []
    for field, schema in fields.items():
        value = schema.get("items", schema)
        operations.append(obj(field=choice(field), id=TITLE, value={"anyOf": [value, {"type": "null"}]}))
    schema = obj(answer=obj(changes=array({"anyOf": operations}), correction_note={"type": "string"}))
    prompt = (
        f"{reason}\nSend only corrections to your last draft. For a list item, use its draft ID "
        "(for example link:2 for the second link row). Supply the corrected record as value, "
        "or null to remove it. To add a record use an empty ID. For a scalar use the field name as its ID. "
        "Leave all other records and links alone. If a fix cannot be made, omit the bad record and "
        "explain in correction_note. Otherwise leave correction_note empty."
    )
    request = {**original, "prompt": prompt, "schema": schema, "facts": {"Owner's words": ""}}
    return request, lambda patch: apply(draft, patch)


def apply(draft, patch):
    answer = {**draft, "correction_note": patch["correction_note"]}
    rows, additions = {}, defaultdict(list)
    scalars = set()
    for change in patch["changes"]:
        field, ref, value = change["field"], change["id"], change["value"]
        if isinstance(draft[field], list):
            if not ref and value is not None:
                additions[field].append(value)
                continue
            records = rows.setdefault(field, {f"{field}:{i}": row for i, row in enumerate(draft[field], 1)})
            if ref in records:
                records[ref] = value
                continue
        elif ref == field and value is not None and field not in scalars:
            answer[field] = value
            scalars.add(field)
            continue
        raise Mismatch(field, f"Use an ID from the rejected draft for {field}: {ref!r}.")
    for field in rows.keys() | additions.keys():
        retained = rows[field].values() if field in rows else draft[field]
        answer[field] = [row for row in retained if row is not None] + additions[field]
    return answer
