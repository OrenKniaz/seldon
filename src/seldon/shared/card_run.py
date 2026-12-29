"""C19/C29: shared card layout preference and the run's glance."""

import sqlite3
import time
from contextlib import closing

from seldon.lead2.pages.status_page import registry_path
from seldon.lead2.common import disk, inbox
from seldon.lead2.store import SpecStore

STAGES = ("Understand", "Shape", "Build", "Prove")
SLOTS = ("Dream and look", "Plan", "Build", "Release")
SHAPING = {"L2-STACK", "L2-SPEC", "L2-REVIEW", "B"}
PROVING = {"L2-WALK", "C", "L2-BUILT", "ACCEPTED", "SCRIPTED_C"}
DONE = {"ACCEPTED", "SCRIPTED_C", "STOPPED", "L2-BUILT"}


def layout(value=None):
    return setting("ownerCardsLayout", value) or "one"


def setting(name, value=None):
    path = registry_path().with_name("user-settings.sqlite3")
    if value is None:
        if not path.is_file():
            return None
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
            return row[0] if row else None
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, value))
    return value


def slot(state, gate=""):
    if gate in {"C", "Walk decision"} or state in PROVING:
        return 3
    if state == "L2-READY":
        return 2
    return int(gate == "B" or state in SHAPING and gate != "Mockups")


def glance(store, run, item, offers, processing=""):
    cursor = store.cursor()
    state = cursor.state
    effective = state
    if state == "STOPPED":
        effective = next((row["input"] for _, _, row in reversed(store.records("transition"))
                          if row["next"] == "STOPPED"), state)
    gate = item.get("gate", "")
    showing = slot(effective, gate)
    step = (3 if effective in PROVING else 2 if showing == 2 else
            1 if effective in SHAPING else 0)
    setup = store.read(cursor.kickoff)["setup"]
    vision = store.read(cursor.vision)["answer"] if cursor.vision else {}
    stamps = [row["startedAt"] for _, _, row in store.records("attempt") if row.get("startedAt")]
    stamps.extend(row["offeredAt"] for _, row in offers if row.get("offeredAt"))
    stamps.extend(row["receivedAt"] for _, _, row in store.records("user_words") if row.get("receivedAt"))
    start = setup.get("ownerCardsStartedAt") or min(stamps, default=time.time())
    end = max(stamps, default=start) if state in DONE else time.time()
    progress = SpecStore(store, readonly=True).build_status() if cursor.B else {}
    features = [{"title": name, "state": status} for name, status in progress.get("features", {}).items()]
    align_stage = item.get("subject", {}).get("alignStage")
    align_label = {"understand": "Check the product understanding", "expand": "Review expansion ideas",
                   "lock": "Review the vision for lock"}.get(align_stage, "Review the dream")
    waiting = {"Mockups": "Choose a look", "A": align_label, "B": "Approve the reviewed plan",
               "C": "Review the walked release"}
    activity = {
               "ALIGN": "Shaping the dream", "A": "Updating the dream map",
               "L2-STACK": "Shaping the stack", "L2-SPEC": "Writing the plan",
               "L2-REVIEW": "Reviewing the plan", "B": "Preparing the plan for approval",
               "L2-READY": "Building the approved plan", "L2-WALK": "Walking the product",
               "C": "Preparing the release review", "ACCEPTED": "Release accepted",
               "SCRIPTED_C": "Scripted acceptance recorded", "STOPPED": "Run stopped",
               "L2-BUILT": "Build ready",
    }
    current = waiting.get(gate, gate + " · Waiting for your answer") if gate else activity.get(state, state)
    change = inbox.change_status(store, cursor) if not gate else None
    now = processing or cursor.failure.split("\n", 1)[0] or change or current
    pauses = store.records("lead2_pause")
    if pauses and not pauses[-1][2]["paused"]:
        replies = store.records("owner_card_submission")
        if not replies or int(replies[-1][0][1:]) < int(pauses[-1][0][1:]):
            now += " · Controller restarted"
    builder = progress.get("builderRevision")
    approved = progress.get("acceptedRevision")
    if builder:
        now += f" · Builder revision {builder}"
        if approved != builder:
            now += f" · Approved revision {approved} pending handoff"
    subject = item.get("subject", {})
    evidence = ""
    if subject.get("release") and (walk := subject.get("walk")):
        from seldon.lead2.walk.walk_record import evidence_link

        evidence = evidence_link(store.read(store.read(walk)["source"]), walk)
    needs_owner = bool(gate or cursor.failure)
    details = {}
    if cursor.failure and not gate:
        # Older controllers paused for a schema retry. Resume needs no owner decision.
        faults = store.records("lead2_fault")
        if faults and faults[-1][2]["reason"] == cursor.failure:
            if detail := faults[-1][2].get("details"):
                details["repairDetails"] = detail
            needs_owner = not any(row["ruleId"] == "provider-answer-limit" and row["cause"] == faults[-1][0]
                                  for _, _, row in store.records("rule_hit"))
    return {**details, "run": run, "disk": disk.line(store), "title": vision.get("product_name") or "Seldon",
            **({"evidenceIndex": evidence} if evidence else {}),
            "stage": step, "slot": showing, "stages": STAGES, "slots": SLOTS, "now": now,
            "elapsedSeconds": max(0, int(end - start)), "terminal": state in DONE,
            "builderRevision": builder, "acceptedRevision": approved,
            "features": features, "layout": layout(), "needsOwner": needs_owner and not processing}


def thread(store, offers):
    """Only committed A replies. Several turns can share a revision."""
    replies = {row["request"]: (ref, row) for ref, _, row in store.records("user_words")
               if "request" in row and not row.get("rejected") and row.get("effect") != "ignored"}
    rows = []
    for request, item in offers:
        subject = item["subject"]
        if item["gate"] != "A" or "alignStage" not in subject:
            continue
        alignment = (store.read(subject["alignment"]) if "alignment" in subject
                     else {"reason": item["ask"].get("delta", "")})
        if rows and rows[-1]["request"] == alignment.get("previous"):
            rows[-1]["result"] = [*alignment["changes"], alignment["reason"]]
        if request not in replies:
            continue
        receipt, reply = replies[request]
        rows.append(dict(request=request, result=[], stage=subject["alignStage"], receipt=receipt,
                         brief="" if rows else store.read(store.cursor().kickoff)["words"],
                         words=reply.get("ownerWords", reply["words"]), picks=reply.get("picks", []), reason=alignment["reason"],
                         moves=alignment.get("moves", []), changes=alignment.get("changes", []),
                         noteEffect=alignment.get("noteEffect"), groups=item["ask"]["groups"]))
    return rows
