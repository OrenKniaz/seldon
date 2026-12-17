"""C1/C9/C13: write the builder brief and define its typed answers."""

STRING = {"type": "string"}

FIXTURES = """Before asking for a missing input, trace any external path through the project's evidence
docs and permitted archives. Check the baseline, contents and recorded hashes. Quote the deciding
passage with its source and identify only the gap that remains.
In launch_recipe give QA reproducible fixture inputs and independently known expected results before
the walk. For calculations choose distinct valid inputs with nonzero, distinguishable outputs that
expose a reversed sign or wrong formula. Include units, tolerances and expected plot features as relevant.
Check actual results yourself, including on granted checks. A toast never proves a result."""


def question(kind, schema, prompt, **facts):
    return {
        "kind": kind,
        "schema": schema,
        "prompt": prompt,
        "facts": facts,
        "execution": {},
        "renderContext": {"lead2": True, "flatAnswer": True},
    }


def normalise(body, schema):
    """Use reported fields that carry meaning and default omissions before consumption."""
    body = body if isinstance(body, dict) else {"note": str(body or "").strip()}
    body = body["answer"] if isinstance(body.get("answer"), dict) else body
    return {key: _field(body.get(key), field) for key, field in schema["properties"].items()}


def _field(value, field):
    if field["type"] == "object":
        return normalise(value, field)
    if field["type"] == "array":
        rows = value if isinstance(value, list) else [value]
        item = field["items"]
        if item["type"] == "object":
            return [normalise(row, item) for row in rows if isinstance(row, dict)]
        return [row.strip() for row in rows if isinstance(row, str) and row.strip()]
    if field["type"] == "boolean":
        return str(value).lower() == "true"
    text = value.strip() if isinstance(value, str) else ""
    if "enum" in field:
        default = next((x for x in ("partial", "in_progress", "not_yet") if x in field["enum"]), "pending")
        return text.lower() if text.lower() in field["enum"] else default
    return text or ("Continue the unfinished work." if field.get("minLength") else "")
