"""Owner input between decisions. A note is read only when its turn commits."""

from seldon.shared.schema import obj

HINT = "Add a note any time: say 'note: ...'"
HEADING = "Your notes since the last card"
INPUT = "Owner notes"


def unread(store):
    notes = {ref: row for ref, _, row in store.records("owner_note")}
    for _, _, row in store.records("owner_note_effect"):
        notes.pop(row["note"], None)
    return notes


def urgent(notes):
    return next((ref for ref, row in notes.items() if row["now"]), None)


def attach(question, notes, *, building=False):
    if not notes:
        return
    question["facts"][INPUT] = {ref: row["words"] for ref, row in notes.items()}
    fields = dict(inbox_effects=obj(**{ref: {"type": "string"} for ref in notes}))
    guide = ("\nInterpret these owner notes in context. In inbox_effects explain to the owner what "
             "each changed or which decision it needs. A note never approves a change.")
    schema = question["schema"]
    if building:
        guide += (" Stay within the approved plan. If a note needs a change to it, leave that "
                  "change unbuilt and set needs_scope to ask the planner.")
        question["schema"] = obj(**schema["properties"], **fields, needs_scope={"type": "boolean"})
        context = question["renderContext"]
        if "resumePrompt" in context:
            context["resumePrompt"] += guide
    else:
        guide += (" Update the living synthesis with the intent, preserving exact values. "
                  "For a changed commitment propose a revision for the owner to choose, "
                  "setting needs_choice true where available.")
        question["schema"] = obj(answer=obj(**schema["properties"]["answer"]["properties"], **fields))
    question["prompt"] += guide


def record(store, source, notes, answer):
    for ref in notes:
        effect = answer.get("inbox_effects", {}).get(ref, "").strip()
        store.record("owner_note_effect", dict(note=ref, source=source, effect=effect))


def since_card(store):
    notes = store.records("owner_note")
    if not notes:
        return []
    cards = store.records("decision_request")
    previous = int(cards[-1][0][1:]) if cards else 0
    effects = {row["note"]: row["effect"] or "No explanation was returned."
               for ref, _, row in store.records("owner_note_effect") if int(ref[1:]) > previous}
    rows = []
    for ref, _, row in notes:
        if ref in effects or int(ref[1:]) > previous:
            effect = effects.get(ref, "Queued for the next turn.")
            rows.append(dict(title=row["words"], summary=effect, text=effect))
    return rows
