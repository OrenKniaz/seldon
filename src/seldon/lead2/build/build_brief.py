"""C1/C9/C13: write the builder brief and define its typed answers."""

STRING = {"type": "string"}

FIXTURES = """Before asking for a missing input, trace any external path through the project's evidence
docs and permitted archives. Check the baseline, contents and recorded hashes. Quote the deciding
passage with its source and identify only the gap that remains.
In launch_recipe give QA reproducible fixture inputs and independently known expected results before
the walk. For calculations choose distinct valid inputs with nonzero, distinguishable outputs that
expose a reversed sign or wrong formula. Include units, tolerances and expected plot features as relevant.
Check actual results yourself, including on granted checks. A toast never proves a result."""

WALK_CHECKS = """Before observing results, verify the recipe's expected values against the agreed story
and fixture. Record inputs and independent expectations in the replay first. If a tie, all-zero result
or invalid input could hide an error, use a declared distinct nonzero case or derive and declare one
from the agreement. If you cannot, ask for it in ownerQuestions and leave the check in notTried.
Assert the visible or saved values, including sign, units and tolerance where relevant. A success or
warning toast proves no result. Record expected and observed values in the witness. On mismatch file
a finding for that evidence step with a runnable replay and no positive claim, even if the action succeeded.
For each UI check save a viewport PNG with shot(name) and include its path in screenshots on the claim or finding.
Scroll and capture separate views for fixed layouts. Open your own images and judge what a user sees.
Check tables against plots, repeated ticks, inconsistent label numbering and defaults against the documented baseline.
Look for stacked notifications obscuring controls at 1280px. Report contradictions as findings. Report
cosmetic inconsistencies as Minor unless they impede use. Leave unseen visual results unverified."""


def question(kind, schema, prompt, **facts):
    if kind == "LEAD2-W3":
        prompt = WALK_CHECKS + "\n\n" + prompt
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
