"""C8: present planner picks and apply only the owner's ID-based exceptions."""

import json

from seldon.lead2.store.contracts import PRIORITY

QUESTION = "Feature priorities"
CODES = "Pick or give feature codes (M Must, S Should, N Nice)."


def priority_rows(graph):
    return [{"id": ref, "story": row.get("title") or row["story"], "priority": row.get("priority", "must"),
             "reason": row.get("priority_reason", "")}
            for ref, row in graph.nodes.items() if row["kind"] == "story"]


def story_codes(rows):
    for number, row in enumerate(rows, 1):
        yield row, {f"{number}{value[0].upper()}": value for value in PRIORITY["enum"]}


def normalise(ask, picked):
    """Expand displayed feature codes on either transport, keeping earlier partial picks."""
    pick = picked.get("priorities", {})
    if pick.get("optionId") != "change":
        return
    note = pick["text"]
    if note.lstrip().startswith("{"):
        overrides(ask, picked)
        return
    codes = {code: (row["id"], value) for row, options in story_codes(ask["priorities"])
             for code, value in options.items()}
    changes = overrides(ask, {row["group"]: row for row in ask["retained"]})
    tokens = note.upper().replace(",", " ").split()
    if not tokens:
        raise ValueError("Choose a feature priority or use the feature codes on this card.")
    for token in tokens:
        if token not in codes:
            raise ValueError("Use the feature codes on this card after +.")
        ref, value = codes[token]
        changes[ref] = value
    pick["text"] = json.dumps(changes)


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
        raise ValueError("Choose a feature priority or use the feature codes on this card.")
    return {ref: value for ref, value in (retained | values).items() if current[ref] != value}
