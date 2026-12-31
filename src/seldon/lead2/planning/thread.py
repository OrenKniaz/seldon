"""C8/C23: the provider remembers turns. The run log owns decisions and recovery."""

from pathlib import Path

from seldon.shared.store import encode

KINDS = {"LEAD2-ALIGN", "LEAD2-STACK", "LEAD2-SPEC", "LEAD2-EXISTING-PROJECT", "LEAD2-PLACEMENT"}


def replies(store):
    # A refinement also points at the original release. Its own scope receipt is authoritative.
    approvals = {row["userWords"]: row for _, _, row in store.records("approval")
                 if "userWords" in row and not row.get("previousDirection") and not row.get("interpretedBy")}
    result = {ref: dict(note=row["words"], effect="Direction only. No approval.")
              for ref, _, row in store.records("owner_note")}
    for ref, _, row in store.records("user_words"):
        if row.get("rejected") or not row.get("request"):
            continue
        receipt = approvals.get(ref, {})
        request = receipt.get("request", row["request"])
        card = store.read(request)
        gate = card.get("gate", "release")
        approved = receipt.get("effect") == "approve" and gate != "Review choices"
        subject = {"A": "vision", "B": "build plan", "C": "release", "scope": "scope change"}.get(gate, gate)
        text = f"The owner approved the {subject}." if approved else {
            "scope": "They withheld approval. The displayed proposal is NOT approved.",
            "Stack": "Review their choices. The stack is NOT approved.",
            "C": "They requested follow-up. This does NOT approve new work.",
            "B": "The build plan is NOT approved. Address the owner's reply before building.",
            "A": "Use their choices and corrections. The vision is NOT approved yet.",
            "Review choices": "Apply their review choices. The plan is NOT approved.",
        }.get(gate, "They gave direction. This is NOT approval.")
        result[ref] = dict(card=request, gate=gate, revision=card.get("subject", {}).get("lead2_revision"),
                           owner=row.get("verbatim", row.get("ownerWords", row["words"])),
                           choices=row.get("picks") or row.get("selections", []), approved=approved, effect=text)
    return result


def conversation(store):
    kickoff = store.cursor().kickoff
    opening = store.read(kickoff)
    events = {kickoff: {"owner": opening["words"]}, **replies(store)}
    if opening.get("handoff"):
        events[kickoff]["macro"] = opening["handoff"]["dream"]
    for ref, _, row in store.records("decision_request"):
        events[ref] = dict(card=row["gate"], shown=row["ask"], subject=row["subject"])
    for ref, _, row in store.records("answer"):
        if row["kind"] in KINDS:
            events[ref] = dict(planner=row["answer"])
        elif row["kind"] == "REVIEW" and row["answer"].get("findings"):
            events[ref] = dict(review=row["answer"]["findings"])
    for ref, _, row in store.records("provider_reply"):
        if row["errors"] and store.read(row["attempt"])["operation"] in KINDS:
            events[ref] = dict(rejected=row["rawAnswer"], reason=row["errors"])
    for ref, _, row in store.records("consumption_failure"):
        if row["kind"] in KINDS:
            events[ref] = dict(rejected=row["answer"], reason=row["reason"])
    for ref, _, row in store.records("approval"):
        if row.get("interpretedBy"):
            approved = row["effect"] == "approve"
            events[ref] = dict(approved=approved, vision="Approved." if approved else "Still not approved.")
    for ref, _, row in store.records("lead2_return"):
        events[ref] = dict(build=row["outcome"], candidate=row["candidate"], ready=row["ready"],
                           deviations=row.get("deviations"), feedback=row.get("beadFeedback"))
    for ref, _, row in store.records("lead2_walk"):
        # Send results, not replay paths or the checklist for work still to come.
        findings, untested = {}, []
        for key in row["notes"]:
            note = store.read(key)
            if note["kind"] == "untested":
                untested.append(key)
                continue
            evidence = note.get("reproduction", {})
            findings[note.get("finding") or key] = dict(
                symptom=evidence.get("observed") or note["reason"], expected=evidence.get("expected"),
                mustFix=note.get("mustFix"))
        events[ref] = dict(tester=row["candidate"], findings=findings, untested=untested)
        if qa := row.get("leanQA"):
            events[ref]["summary"] = store.read(qa).get("walkSummary")
    return dict(sorted(events.items(), key=lambda item: int(item[0][1:])))


def directory(store):
    folder = Path(store.cursor().scratch) / "planner"
    folder.mkdir(exist_ok=True)
    return folder


def prepare(store, question, chosen, plan):
    folder = directory(store)
    question["execution"]["plannerDir"] = str(folder)
    history = conversation(store)
    facts = question["facts"]
    facts.pop("Owner's words", None)
    for key in ("Pinned Git files (path to blob hash)", "Project inspection", "Prior source directions",
                "Macro dream", "Sources",
                "Existing project source documents (macro input)", "Planner's reading of the existing project"):
        if key in facts:
            plan[key] = facts.pop(key)
    (folder / "plan.json").write_text(encode(plan), encoding="utf-8")
    (folder / "conversation.json").write_text(encode(list(history.items())), encoding="utf-8")
    attempts = {key: row for key, _, row in store.records("attempt") if row["operation"] in KINDS}
    previous = next((row for _, _, row in reversed(store.records("call_session"))
                     if row["attempt"] in attempts and "through" in row), None)
    session, through = None, 0
    if previous:
        prior = attempts[previous["attempt"]]["provider"]
        if all(prior.get(key) == chosen.get(key) for key in ("provider", "model")):
            session, through = previous["session"], previous["through"] or 0
    end = int(next(reversed(history))[1:])
    updates = {ref: row for ref, row in history.items()
               if int(ref[1:]) > through and not row.keys() & {"planner", "rejected"}}
    approved = {event["card"] for event in updates.values() if event.get("approved") and "card" in event}
    for key, row in updates.items():
        if "shown" in row:
            field = "proposal" if row["card"] == "scope" and key not in approved else "delta"
            updates[key] = dict(card=row["card"], shown=row["shown"].get(field))
    if notes := facts.pop("Owner notes", {}):
        facts["Owner notes"] = {k: updates[k].pop("note") for k in notes if k in updates}
    facts.update({"Since last turn": updates, "Draft revision": plan.get("Revision")})
    question["prompt"] += (f"\nRead-only records in {folder}: plan.json (current draft, handles and sources), "
                           "conversation.json (full cards and replies in order). Consult as needed.")
    return session, end, through if attempts else None


def restore(store, question, plan):
    facts = {k: v for k, v in question["facts"].items() if k != "Since last turn"}
    facts.update({"Saved conversation in order": list(conversation(store).items()), "Current plan": plan})
    return dict(question, facts=facts)
