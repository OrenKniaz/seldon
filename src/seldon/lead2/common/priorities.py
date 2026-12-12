"""C8: present planner picks and apply only the owner's ID-based exceptions."""

import json

from seldon.lead2.store.contracts import PRIORITY


def priority_rows(graph):
    return [{"id": ref, "story": row.get("title") or row["story"], "priority": row.get("priority", "must"),
             "reason": row.get("priority_reason", "")}
            for ref, row in graph.nodes.items() if row["kind"] == "story"]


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
