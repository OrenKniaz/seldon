"""C4/I10: validate provider answers and render typed facts."""

import json
from itertools import count

from . import coaching
from .answers import render_constraint_values
from .schema import validate


def labelled(facts):
    return "\n\n".join(label + "\n" + (value if isinstance(value, str) else
                          json.dumps(value, ensure_ascii=False, indent=2)) for label, value in facts.items())

class AnswerRejected(ValueError):
    def __init__(self, errors, corrected):
        self.errors = errors
        problem = "The corrected reply still has an invalid format." if corrected else "The reply has an invalid format."
        super().__init__(f"{problem} Ask Seldon to resume and try again. {errors[0]}")

def decode(text):
    """Keep one complete JSON value, allowing a fence or redundant trailing closers."""
    text = text.lstrip()
    first, _, rest = text.partition("\n")
    if first.strip() in {"```json", "```"}:
        text = rest.lstrip()
    decoder = json.JSONDecoder()
    try:
        value, end = decoder.raw_decode(text)
    except json.JSONDecodeError as error:
        # A duplicate closer at the parser's stop before the enclosing array/object.
        i = error.pos
        if not (0 < i < len(text) and text[i] in "}]" and text[i - 1] == text[i]
                and text[i + 1:].lstrip().startswith("]" if text[i] == "}" else "}")):
            raise
        text = text[:i] + text[i + 1:]
        value, end = decoder.raw_decode(text)
    if text[end:].strip(" \t\r\n}]`"):
        raise json.JSONDecodeError("Extra data", text, end)
    return value


def ask(provider, question, record, retries=2, normalise=None, *, correct_schema=False):
    original = question
    rejected = []
    for attempt in count():
        raw = provider(question)
        errors = []
        answer = decoded = syntax = None
        try:
            flat = question.get("renderContext", {}).get("flatAnswer")
            try:
                decoded = decode(raw)
            except json.JSONDecodeError as parser:
                syntax = parser
                if not flat or normalise is None:
                    raise
                decoded = raw
            if normalise:
                decoded = normalise(decoded, question["schema"])
            changes = render_constraint_values(decoded) if original["kind"] == "ALIGN" else []
            validate(decoded, question["schema"])
            answer = decoded if flat else decoded["answer"]
        except (ValueError, KeyError) as error:
            errors = str(syntax or error).splitlines()
        record({"rawAnswer": raw, "errors": errors,
                **({"schemaErrors": errors, "schemaCorrection": attempt > 0} if correct_schema else {}),
                **({"normalisations": changes} if not errors and changes else {})},
               attempt + 1 if attempt != retries else None)
        if not errors:
            return answer
        if retries is None:
            rejected.clear()  # Ongoing planner repair needs only the latest rejected answer.
        rejected.append({"Rejected answer": raw, "Errors": errors})
        if attempt == retries:
            raise AnswerRejected(errors, attempt > 0)
        question = coaching.retry(original, decoded, errors, syntax=syntax)
        question["facts"] = {**original["facts"], "Exact corrections": rejected}
