"""C8/C10. Bind each request to saved fields. Only the displayed revision can show its effect."""

from seldon.lead2.store.contracts import TIMING, story_fields
from seldon.shared.states import ACCEPTED_RELEASE, LEAD2_READY
from .delivery_plan import placements

HINT = "Add a note any time: say 'note: ...'"
HEADING = "Your notes since the last card"
INPUT = "Owner notes"


def unread(store):
    notes = {ref: row for ref, _, row in store.records("owner_note")}
    for _, _, row in store.records("owner_note_effect"):
        notes.pop(row["note"], None)
    return notes


def unreviewed(store):
    receipts = store.records("owner_notes_reviewed")
    seen = {key for _, _, row in receipts for key in row["notes"]}
    # Older reviews have no note IDs. Exclude only effects already recorded when review closed.
    first = int(receipts[0][0][1:]) if receipts else None
    boundary = next((int(ref[1:]) for ref, _, row in reversed(store.records("transition"))
                     if row["event"] == "reviewed" and (not first or int(ref[1:]) < first)
                     and store.read(row["cause"]).get("kind") == "REVIEW"), 0)
    seen.update(row["note"] for ref, _, row in store.records("owner_note_effect") if int(ref[1:]) < boundary)
    return {ref: row for ref, _, row in store.records("owner_note") if ref not in seen}


def urgent(notes):
    return next((ref for ref, row in notes.items() if row["now"]), None)


def record(store, source, context, answer, refs, revision):
    requests = context.get("requests", {})
    for key, words in requests.items():
        edits = []
        for _, row, field, value in story_fields(answer):
            if row.get("request") != key and (row.get("request") or len(requests) != 1):
                continue
            ref = refs.get(row["ref"].strip().lstrip("$"))
            if field == "acceptance":
                value = refs.get(value.strip().lstrip("$"))
            edits.append((ref, field, value))
        if not edits and key in context.get("previously_read", ()):
            continue
        store.record("owner_note_effect", dict(note=key, source=source, words=words, edits=edits,
                     before=context["revision"], after=revision, plan=store.cursor().leadPlan))


def change_status(store, cursor):
    if cursor.state == LEAD2_READY:
        from seldon.lead2.store import SpecStore

        revision = SpecStore(store, readonly=True).snapshot().revision
        if direction := next((row for _, _, row in reversed(store.records("lead2_directed_scope"))
                              if row["subject"]["lead2_revision"] == revision), None):
            return "Included in the plan · " + direction["reason"]
        if any(row.get("change") and row["source"] == cursor.leadReturn
               for _, _, row in store.records("lead2_build_direction")):
            return "Building your requested change. We'll walk the updated app again."
    elif cursor.state in ACCEPTED_RELEASE:
        transition = store.records("transition")[-1][2]
        if transition["event"] == "keep-" + cursor.state:
            answer = store.read(transition["cause"]).get("answer", {})
            if answer.get("build_action") == "answer":
                return answer["reason"]


def said(store):
    """Everything the owner typed after the opening, by record, oldest first."""
    waiting = unread(store)
    words = {ref: row["words"] for ref, _, row in store.records("owner_note") if ref not in waiting}
    for ref, _, row in store.records("user_words"):
        if not row.get("rejected"):
            typed = [pick.get("text") for pick in row.get("picks", ())] + [row.get("verbatim") or row.get("ownerWords")]
            words[ref] = "\n".join(filter(None, typed))
    return {ref: words[ref] for ref in sorted(words, key=lambda ref: int(ref[1:])) if words[ref]}


def asked(store, target):
    """The owner's own words since the first walk. They stay until a tester has proven them by name."""
    first, now = (int(ref[1:]) for ref in (store.records("lead2_walk_target")[0][0], target))
    proven = {key for _, _, row in store.records("lead2_w3_witness") if not row["failed"] and row["target"] != target
              for key in row.get("rechecked", ())}
    return {ref: words for ref, words in said(store).items() if first < int(ref[1:]) < now and ref not in proven}


def build_change(store, delivery):
    base = (delivery.get("mission") or {}).get("base")
    if base and delivery["candidate"] != base and delivery["outcome"] in ("done", "demo"):
        for _, _, direction in reversed(store.records("lead2_build_direction")):
            if (direction.get("change") and direction["revision"] == delivery["revision"]
                    and store.read(direction["source"])["candidate"] == base):
                return direction["change"]


def _effect(store, spec, row, revision, plan, built, summarized, *, short):
    if not row["edits"]:
        answer = store.read(row["source"]).get("answer", {})
        if answer.get("ideas") and (alignments := store.records("lead2_alignment")):
            graph = spec.snapshot(revision).graph
            stories = [graph.nodes[idea["storyId"]]["story"] for idea in alignments[-1][2].get("ideas", [])
                       if idea.get("ownerReply") == row["note"] and idea.get("storyId") in graph.nodes]
            if stories:
                return "Included · " + " · ".join(stories)
        action = answer.get("build_action")
        if action == "qa":
            return "Requested independent QA of the current build."
        if action == "answer":
            return answer["reason"]
        if row["note"] in built:
            return "Built. " + built[row["note"]]
        if row["before"] != revision == row["after"] and answer.get("check"):
            return answer["reason"]
        if any(d.get("change") and d["planner"] == row["source"]
               for _, _, d in store.records("lead2_build_direction")):
            return "Sent to the builder."
        return "Note recorded. No scope change shown"
    before, after = spec.snapshot(row["before"]), spec.snapshot(revision)
    prior = store.read(row["plan"]) if row["plan"] else {}
    old = placements(before.graph, prior)
    point = store.cursor().checkin
    start = store.read(point)["through"] + 1 if point else 1
    corrected = placements(before.graph, prior, start) if start > 1 else old
    new = placements(after.graph, plan, start)
    saved = after.graph if row["after"] == revision else spec.snapshot(row["after"]).graph
    version = f"in revision {revision}" + ("" if after.accepted else ", awaiting approval")
    lines = []
    included = []
    priorities = {}
    parts = {}
    updated = {}
    for ref, field, value in row["edits"]:
        if field == "defer":
            lines.append("Declined · " + value)
            continue
        left, right = before.graph.nodes.get(ref, {}), after.graph.nodes.get(ref, {})
        written = saved.nodes.get(ref, {})
        node = right or written or left
        title = node.get("title") or node.get("story") or node.get("action") or node.get("decision", "Request")
        target = value if field == "acceptance" else ref
        wave = corrected.get(target) if field == "remove" else new.get(target)
        where = f"Wave {wave}" if wave else "No wave assigned"
        if field == "timing":
            expected = None if value == "resume" else value
            saved_timing = written.get("timing") == expected and right.get("timing") == expected
            label = TIMING[value] if saved_timing and right else "No longer current"
            lines.append(f"{title} · {label}" if after.accepted else f"{title} · Proposed · {label}")
            continue
        if field == "acceptance":
            retained = (ref, value) in before.graph.links
            recorded = (ref, value) in saved.links
            current = (ref, value) in after.graph.links
            outcome = after.graph if current else saved
            delta = outcome.nodes.get(value, {}).get("result", "Acceptance link")
            if current and not retained:
                delta = "New link to " + delta
            replacement = "link removed" if value in after.graph.nodes else "outcome removed"
        elif field == "remove":
            retained = False
            recorded = bool(left) and not written
            current = not right
            delta = (left.get("result") or title) + " → removed"
            replacement = "restored"
        elif field == "wave":
            # Completing a delivery moves the schedule, not the story's saved wave.
            previous = left.get(field, old.get(ref))
            retained = previous == value
            recorded = written.get(field) == value
            current = right.get(field) == value
            start_wave = f"Wave {previous}" if previous else "Unassigned"
            delta = f"Wave {value}" if retained else f"{start_wave} → Wave {value}"
            replacement = f"Wave {right[field]}" if field in right else "wave removed"
        else:
            retained = left.get(field) == value
            recorded = written.get(field) == value
            current = right.get(field) == value
            # The scope card already shows the addition and owns the full comparison.
            if (ref in summarized and not after.accepted and recorded and current and not retained
                    and field in {"action", "result", "not_met_if"}):
                if f"Proposed {version}" not in lines:
                    lines.append(f"Proposed {version}")
                continue
            delta = str(value) if retained else f"{left.get(field, 'unset')} → {value}"
            replacement = right.get(field, "unset") if right else "removed"
        if short:
            requested = {"wave": f"part {value}", "acceptance": delta, "remove": "removal"}.get(field, value)
            if not recorded:
                lines.append(f"Not saved · {title} · {requested}")
            elif not current:
                lines.append(f"Replaced · {title} · {requested} → {replacement}")
            elif field == "remove":
                lines.append(("Removed" if after.accepted else "Proposed removal") + " · " + title)
            elif field == "priority":
                label = {"must": "a must", "should": "a should", "nice": "nice to have"}[value]
                priorities[ref] = (f"{title} is {'still' if retained else 'now'} {label}", wave, retained)
            elif field == "wave":
                if plan and wave != value:
                    actual = f"scheduled for part {wave}" if wave else "not scheduled yet"
                    lines.append(f"{title} · saved for part {value}, {actual}.")
                else:
                    parts[ref] = (title, value, retained)
            elif field == "story":
                updated[ref] = (title, value)
            else:
                included.append(delta if field == "acceptance" else f"{title} · {value}")
            continue
        if field == "wave" and not recorded:
            actual = f"saved Wave {written[field]}" if field in written else "no wave saved"
            delta = f"Requested Wave {value} · {actual} in revision {row['after']}"
        elif not recorded:
            delta = f"No matching {field} saved in revision {row['after']}"
        elif not current:
            delta = f"Superseded {version} · {delta} → {replacement}"
        elif field == "wave" and wave != value:
            delta = f"Saved for Wave {value}"
            if not after.accepted and not (retained and before.accepted):
                delta = f"Proposed {version} · {delta}"
        elif retained and before.accepted:
            delta = f"Already saved · {delta}"
        else:
            status = "Applied" if after.accepted else f"Proposed {version}"
            delta = f"{status} · {delta}"
        if field == "wave" and wave != right.get(field):
            delta += f" · scheduled for {where}" if wave else " · No wave scheduled"
        lines.append(f"{title} · {field} · {delta}" + (f" · {where}" if field != "wave" else ""))
    if len(updated) == 1:
        included.append(next(iter(updated.values()))[1])
    elif updated:
        included.append("Updated " + ", ".join(title for title, _ in updated.values()) + ".")
    for ref, (text, wave, retained) in priorities.items():
        if ref in updated and retained:
            continue
        included.append(text + (f" and comes in part {wave}." if wave else "."))
        if wave:
            parts.pop(ref, None)
    by_part = {}
    for ref, (title, number, retained) in parts.items():
        if not retained or ref not in updated:
            by_part.setdefault(number, []).append(title)
    for number, titles in by_part.items():
        prefix = "Part" if plan else "Planned for part"
        included.append(f"{prefix} {number} · {', '.join(titles)}.")
    if included:
        status = "In the plan." if after.accepted else "Proposed for your approval."
        lines.insert(0, status + " " + " ".join(dict.fromkeys(included)))
    return " · ".join(dict.fromkeys(lines) if short else lines)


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


PENDING = "Waiting for your reply before I can review this."


def pending_rows(store, request):
    message = timing(store.cursor())
    return [dict(title=row["words"], summary=message, text=message, effect=PENDING)
            for ref, row in unread(store).items() if int(ref[1:]) > int(request[1:])]


def since_card(store, revision, plan_ref, built, summarized, *, request=None):
    from seldon.lead2.store import SpecStore

    cards = store.records("decision_request")
    end = int(request[1:]) if request else float("inf")
    previous = next((int(r[1:]) for r, _, _ in reversed(cards) if int(r[1:]) < end), 0)
    effects = {row["note"]: row for ref, _, row in store.records("owner_note_effect")
               if previous < int(ref[1:]) < end and "edits" in row}
    words = {ref: row["words"] for ref, _, row in store.records("owner_note")
             if previous < int(ref[1:]) < end}
    words.update({key: row["words"] for key, row in effects.items()})
    spec = SpecStore(store, readonly=True)
    plan = store.read(plan_ref) if effects and plan_ref else {}
    rows = []
    for key, text in words.items():
        if key in effects:
            effect = _effect(store, spec, effects[key], revision, plan, built, summarized,
                             short=request is not None)
        else:
            effect = PENDING if request else timing(store.cursor())
        rows.append(dict(title=text, summary=effect, text=effect))
    return rows
