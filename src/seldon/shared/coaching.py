"""Coach the next reply from the rejected draft and its declared contract."""

import json
import re

from .schema import validation_errors


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _syntax(error):
    text, pos = error.doc, error.pos
    start = max(0, min(pos - 30, len(text) - 60))
    # A complete member illustrates quoting even when the enclosing object is broken.
    example = {}
    for match in re.finditer(r'("(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*"|-?\d+|true|false|null)', text):
        try:
            example.update(json.loads("{" + match[0] + "}"))
        except ValueError:
            continue
        if len(example) == 2 or match.end() > pos:
            break
    return ("Return the same answer as one JSON object. Separate members with commas, "
            "balance brackets and omit commentary or extra objects.\n"
            f"Example fragment {_json(example)}\nError at answer, line {error.lineno}, column {error.colno}, "
            f"character {pos}. {error.msg}. Got {_json(text[pos:pos+1] or 'end of input')} "
            f"near {_json(text[start:start+60])}")


def _field(schema, value, path):
    key = "answer"
    for key in re.findall(r"\w+", path)[1:]:
        if branches := schema.get("anyOf"):
            schema = min(branches, key=lambda s: len(validation_errors(value, s)))
        if key.isdigit() and isinstance(value, list) and int(key) < len(value):
            schema, value = schema.get("items", {}), value[int(key)]
        else:
            schema = schema.get("properties", {}).get(key, {})
            value = value.get(key) if isinstance(value, dict) else None
    return key, schema, value


def _sample(contract, got):
    if choices := contract.get("enum"):
        return choices[0]
    kind = contract.get("type")
    if kind == "array":
        if contract.get("maxItems") == 0 or not got and not contract.get("minItems"):
            return []
        item = got[0] if isinstance(got, list) and got else got
        return [_sample(contract["items"], item)]
    if kind == "object":
        fields = contract["properties"]
        key = next((k for k in fields if isinstance(got, dict) and got.get(k)), next(iter(fields), None))
        if not key:
            return {}
        return {key: _sample(fields[key], got.get(key) if isinstance(got, dict) else got)}
    if kind == "string":
        return str(got) if got not in (None, "") else "text"
    if kind == "integer":
        return contract.get("minimum", 0)
    if kind == "boolean":
        return True
    return None


def message(question, draft, errors, *, syntax=None, field=None):
    if syntax:
        return _syntax(syntax)
    path = errors[0].partition(": ")[0]
    if not re.fullmatch(r"(answer|draft)(\.\w+|\[\d+\])*", path):
        path = "answer." + field if field and field != "answer" else "answer"
    schema = question.get("schema", {})
    if field or (path.startswith("answer.") and isinstance(draft, dict) and "answer" not in draft):
        schema = schema.get("properties", {}).get("answer", schema)
    key, contract, got = _field(schema, draft, path)
    addresses = question.get("facts", {}).get("Rejected draft addresses", {})
    name = path.split(".")[-1].partition("[")[0]
    if field and name in addresses:
        index = int(path.split("[")[1].split("]")[0]) if "[" in path else 0
        address = addresses[name][index]
        if name == "build_order":
            # The missing record can be elsewhere. A null example would delete the wave.
            return f"Draft {address} is {_json(got)}.\n" + "\n".join(errors)
        help_text = f"Correct {path} using its draft address. " + schema["properties"]["changes"]["description"]
        if isinstance(got, list):
            got = got[index]
        example = {"changes": [dict(field=name, id=address, value=None)]}
        help_text += " Use null only to remove a row."
        if isinstance(got, dict) and "ref" in got and "evidence" in got:
            example["changes"][0]["value"] = {**got, "ref": ""}
            help_text += " Give separate items separate references. Keep a single value for a revision."
        elif name == "questions":
            help_text = "Keep the displayed question and option IDs. Correct only the edits attached to this option."
            example = {"question_id": got["id"], "option_id": got["recommended_id"]}
        elif name == "topics":
            help_text = f"Give {path} an existing idea ID or a reason. Omit unknown idea IDs."
            example = {"field": name, "id": address, "value": {**got, "ideaIds": [], "reason": "<reason>"}}
        elif name == "owner_person":
            help_text = "Set owner_person to the named person's ID. Leave it empty for an unnamed owner."
            example["changes"][0]["value"] = ""
    elif field in ("drawings", "screens"):
        help_text = f"Complete {path} with the listed surface and look IDs. Omit already supplied pairs."
        screen = next(iter(draft["screens"]), {})
        example = {"surface" if field == "drawings" else "id": screen.get("id", "main")}
        got = [row["id"] for row in draft["screens"]]
    elif name.startswith("option_") and isinstance(got, list) and got:
        help_text = f"Attach {name} to a displayed question and option ID. Omit unattached changes."
        example = {name: []}
    elif name == "merge_people":
        help_text = "Merge two distinct existing person IDs. Omit a merge when either ID is unknown."
        example = {name: []}
    else:
        expected = contract.get("type", "declared value")
        help_text = contract.get("description") or f"Use a JSON {expected} for {path}. Omit undeclared fields."
        if not contract:
            help_text = f"Remove {path} if undeclared. Use the displayed IDs in the listed fields."
        if contract.get("enum"):
            help_text = f"Copy one listed value for {path} exactly. Do not substitute a description."
        sample = _sample(contract, got)
        example = sample if key == "answer" or key.isdigit() else {key: sample} if contract else {}
    actual = _json(got) if path != "answer" or not isinstance(got, dict) else "the submitted draft"
    return f"{help_text}\nExample fragment {_json(example)}\nError at {path}, got {actual}. " + "\n".join(errors)


def retry(question, draft, errors, **details):
    guide = message(question, draft, errors, **details)
    return {**question, "renderContext": {**question.get("renderContext", {}), "coaching": guide}}
