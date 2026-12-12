"""C4/I10: validate provider answers and render typed facts."""

import json

from .answers import render_constraint_values
from .schema import validate


def labelled(facts):
    return "\n\n".join(label + "\n" + (value if isinstance(value, str) else
                          json.dumps(value, ensure_ascii=False, indent=2)) for label, value in facts.items())

class AnswerRejected(ValueError):
    def __init__(self, message, answer):
        super().__init__(message)
        self.answer = answer

def _decode(text):
    """One JSON reply. A stray closing bracket or fence after a complete object is noise, not a second answer."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        if not error.msg.startswith("Extra data"):
            raise
        value, end = json.JSONDecoder().raw_decode(text.lstrip())
        if text.lstrip()[end:].strip(" \t\r\n}]`"):
            raise
        return value


def ask(provider, question, record, retries=2, normalise=None, *, correct_schema=False):
    original = question
    rejected = []
    for attempt in range(retries + 1):
        raw = provider(question)
        raw_body = raw
        if correct_schema:
            lines = raw.strip().splitlines()
            if len(lines) >= 3 and lines[0] in {"```json", "```"} and lines[-1] == "```":
                raw_body = "\n".join(lines[1:-1])
        errors = []
        answer = None
        try:
            flat = question.get("renderContext", {}).get("flatAnswer")
            try:
                decoded = _decode(raw_body)
            except ValueError:
                if not flat or normalise is None:
                    raise
                decoded = raw_body
            if normalise:
                decoded = normalise(decoded, question["schema"])
            changes = render_constraint_values(decoded) if original["kind"] == "ALIGN" else []
            validate(decoded, question["schema"])
            answer = decoded if flat else decoded["answer"]
        except (ValueError, KeyError) as error:
            errors = str(error).splitlines()
        record({"rawAnswer": raw, "errors": errors,
                **({"schemaErrors": errors, "schemaCorrection": attempt > 0} if correct_schema else {}),
                **({"normalisations": changes} if not errors and changes else {})},
               attempt + 1 if attempt < retries else None)
        if not errors:
            return answer
        rejected.append({"Rejected answer": raw, "Errors": errors})
        if attempt == retries:
            raise AnswerRejected(f"{original['kind']}: {retries} exact-fix retries exhausted; "
                                 + "; ".join(errors), answer)
        question = {**original, "facts": {**original["facts"], "Exact corrections": rejected}}
