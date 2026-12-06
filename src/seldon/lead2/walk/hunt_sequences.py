"""C2/C26: name hunter sequences and join their dispositions by ID."""

from seldon.lead2.common import repeated_work as loop
from seldon.shared.schema import TEXT, array, choice, obj

LABELS = {
    "stale": "Stale two-session edit",
    "repeat": "Repeat submit",
    "blank": "Blank and whitespace input",
    "reload": "Reload mid-flow",
    "back": "Back after confirm",
}
ANSWERS = array(obj(id=TEXT, status=choice("attempted", "not applicable", "owner question"),
                    probe={"anyOf": [{"type": "integer"}, {"type": "null"}]}, reason=TEXT))


def defaults(body, schema):
    body = loop.defaults(body, schema)
    if isinstance(body, dict) and "sequences" in schema["properties"]:
        return {"sequences": [], **body}
    return body


def project(dispositions):
    return {key: {"label": label, **dispositions.get(key, {"status": "not attempted"})}
            for key, label in LABELS.items()}
