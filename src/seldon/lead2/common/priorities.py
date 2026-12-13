"""C8: present planner picks and apply only the owner's ID-based exceptions."""

import json

from seldon.lead2.store.contracts import PRIORITY


def priority_rows(graph):
    return [{"id": ref, "story": row.get("title") or row["story"], "priority": row.get("priority", "must"),
             "reason": row.get("priority_reason", "")}
            for ref, row in graph.nodes.items() if row["kind"] == "story"]


def story_codes(rows):
    for number, row in enumerate(rows, 1):
        yield row, {f"{number}{value[0].upper()}": value for value in PRIORITY["enum"]}


def chat_changes(ask, note):
    """Expand short codes into the same ID map as the widget, keeping earlier partial picks."""
    codes = {code: (row["id"], value) for row, options in story_codes(ask["priorities"])
             for code, value in options.items()}
    changes = overrides(ask, {row["group"]: row for row in ask["retained"]})
    for token in note.upper().replace(",", " ").split():
        if token not in codes:
            raise ValueError("Use the story codes on this card after +.")
        ref, value = codes[token]
        changes[ref] = value
    return json.dumps(changes)


def overrides(ask, picked):
    rows = ask.get("priorities")
    retained = {key.removeprefix("priority-"): row["optionId"] for key, row in picked.items()
                if key.startswith("priority-") and row["optionId"] in PRIORITY["enum"]}
    if rows is None:
        return retained
    choice = picked.get("priorities", {})
    if choice.get("optionId") != "change":
        return {} if choice else retained
    current = {row["id"]: row["priority"] for row in rows}
    try:
        values = json.loads(choice["text"])
    except json.JSONDecodeError:
        values = None
    if not isinstance(values, dict) or not values or any(
            ref not in current or value not in PRIORITY["enum"] for ref, value in values.items()):
        raise ValueError("Use a JSON object of displayed story IDs and Must, Should or Nice values in lowercase.")
    return {ref: value for ref, value in (retained | values).items() if current[ref] != value}
