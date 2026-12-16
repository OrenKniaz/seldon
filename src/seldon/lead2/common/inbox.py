"""C8/C10. Bind each request to saved fields. Only the displayed revision can show its effect."""

from seldon.lead2.store.contracts import story_fields
from .delivery_plan import placements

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


def record(store, source, context, answer, refs, revision):
    requests = context.get("requests", {})
    for key, words in requests.items():
        edits = []
        for row, field, value in story_fields(answer):
            if row.get("request") != key and (row.get("request") or len(requests) != 1):
                continue
            ref = refs.get(row["ref"].strip().lstrip("$"))
            if field == "acceptance":
                value = refs.get(value.strip().lstrip("$"))
            edits.append((ref, field, value))
        store.record("owner_note_effect", dict(note=key, source=source, words=words, edits=edits,
                     before=context["revision"], after=revision, plan=store.cursor().leadPlan))


def _effect(store, spec, row, revision, plan):
    if store.read(row["source"])["answer"].get("build_action") == "qa":
        return "Requested independent QA of the current build."
    before, after = spec.snapshot(row["before"]), spec.snapshot(revision)
    prior = store.read(row["plan"]) if row["plan"] else {}
    old = placements(before.graph, prior)
    point = store.cursor().checkin
    start = store.read(point)["through"] + 1 if point else 1
    corrected = placements(before.graph, prior, start) if start > 1 else old
    new = placements(after.graph, plan, start)
    saved = spec.snapshot(row["after"]).graph
    lines = []
    for ref, field, value in row["edits"]:
        if field == "defer":
            lines.append("Not applied: " + value)
            continue
        left, right = before.graph.nodes.get(ref, {}), after.graph.nodes.get(ref, {})
        node = right or left
        title = node.get("title") or node.get("story") or node.get("action") or node.get("decision", "Request")
        target = value if field == "acceptance" else ref
        wave = new.get(target, corrected.get(target))
        where = f"Wave {wave}" if wave else "No wave assigned"
        if field == "acceptance":
            retained = (ref, value) in before.graph.links
            matches = (ref, value) in saved.links and (ref, value) in after.graph.links
            delta = ("" if retained else "unlinked → ") + after.graph.nodes.get(value, {}).get("result", "")
        elif field == "remove":
            retained = False
            matches = left and ref not in saved.nodes and not right
            delta = (left.get("result") or title) + " → removed"
        elif field == "wave":
            retained = old.get(ref) == value
            matches = new.get(ref) == value and saved.nodes.get(ref, {}).get(field) == value
            previous = f"Wave {old[ref]}" if ref in old else "Unassigned"
            delta = where if retained else f"{previous} → {where}"
        else:
            retained = left.get(field) == value
            matches = right.get(field) == value and saved.nodes.get(ref, {}).get(field) == value
            delta = str(value) if retained else f"{left.get(field, 'unset')} → {value}"
        if not matches:
            delta = f"Not applied: no matching saved {field} change"
        else:
            status = "Applied" if after.accepted else "Proposed"
            if retained:
                status = "Already saved" if before.accepted else "Already proposed"
            delta = f"{status} · {delta}"
        lines.append(f"{title} · {field} · {delta}" + (f" · {where}" if field != "wave" or not matches else ""))
    return " · ".join(lines) or "Not applied: no story edit was saved for this request."


def timing(cursor):
    if cursor.decision:
        when = "after you answer the current question"
    elif cursor.state == "L2-READY":
        when = "after the builder finishes its current attempt and before it starts another"
    elif cursor.state in {"L2-WALK", "C"}:
        when = "after the current walk step and any pending decision"
    elif cursor.state == "L2-REVIEW":
        when = "after the current review step"
    else:
        when = "after the current planning step"
    return f"Queued for the planner’s next revision {when}."


def pending_rows(store, request):
    message = timing(store.cursor())
    return [dict(title=row["words"], summary=message, text=message)
            for ref, row in unread(store).items() if int(ref[1:]) > int(request[1:])]


def since_card(store, revision, plan_ref):
    from seldon.lead2.store import SpecStore

    cards = store.records("decision_request")
    previous = int(cards[-1][0][1:]) if cards else 0
    effects = {row["note"]: row for ref, _, row in store.records("owner_note_effect")
               if int(ref[1:]) > previous and "edits" in row}
    words = {ref: row["words"] for ref, _, row in store.records("owner_note") if int(ref[1:]) > previous}
    words.update({key: row["words"] for key, row in effects.items()})
    spec = SpecStore(store, readonly=True)
    plan = store.read(plan_ref) if effects and plan_ref else {}
    rows = []
    for key, text in words.items():
        effect = (_effect(store, spec, effects[key], revision, plan) if key in effects
                  else timing(store.cursor()))
        rows.append(dict(title=text, summary=effect, text=effect))
    return rows
