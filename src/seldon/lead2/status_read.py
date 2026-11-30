"""C9/C20: project saved Fresh Lead events and spec revisions for the status pane."""

import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from textwrap import shorten

from ..desktop import mock_cards
from ..states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK, TERMINAL
from .build import _deliveries, _next_delivery, delivery_progress
from .evidence import promise_status
from .owner_guide import owner_steps, owner_text
from .prompts import idea_sentences
from .replay import script
from .store import SpecStore
from .timing import time_and_cost
from .walk_record import current_walk, observations, read_walk, release_notes, trace_gaps

STAGE = {"NEW": 0, "ALIGN": 1, "A": 1, "L2-STACK": 2, "L2-SPEC": 3, "L2-REVIEW": 4,
         "B": 5, LEAD2_READY: 6, LEAD2_BUILT: 6, LEAD2_WALK: 7, "C": 8, "ACCEPTED": 8, "SCRIPTED_C": 8}
BUILD_STATES = {LEAD2_READY, LEAD2_BUILT, LEAD2_WALK, "C", "ACCEPTED", "SCRIPTED_C"}
ACTIVITY = ["Your idea", "Asking round {round}", "Agreeing the stack", "Writing the plan",
            "Review round {review}", "Preparing your approval"]
EVENTS = ("transition", "attempt", "answer", "attempt_end", "decision_request", "user_words",
          "lead2_demo_point", "lead2_return", "lead2_walk", "lead2_walk_repair")
HOME_STAGES = ("Your idea", "Align the idea", "Agree the stack", "Write the plan", "Review & fix",
               "You approve", "Build", "Judge walks it", "Your OK")

def _frame(state, revision, rounds, reviews, gate="", detail=""):
    stage = 2 if gate.casefold() == "stack" else STAGE.get(state, 0)
    activity = (state if state not in STAGE else
                ACTIVITY[stage].format(round=rounds, review=max(1, reviews)) if stage < 6 else "")
    if gate:
        detail = {"A": f"Align · round {rounds}", "B": "Approve the plan at B",
                  "C": "Try this build and answer in chat"}.get(gate, gate)
    return dict(stage=stage, revision=revision, rounds=rounds, reviews=reviews,
                activity="Waiting on you" if gate else detail or activity,
                detail=detail if gate else "", approved=False)

def _chunk(order, progress):
    ref = _next_delivery(ref for ref, value in progress.items() if value in ("building", "planned"))
    return order[ref] if ref else next(reversed(order.values()), "")

def _timeline(store, spec, revisions):
    state, gate, revision, rounds, reviews = "NEW", "", 0, 1, 0
    history = deque((ref, datetime.fromisoformat(when).timestamp()) for ref, when in revisions)
    records = sorted((int(ref[1:]), kind, body) for kind in EVENTS for ref, _, body in store.records(kind))
    finished = {body["result"]: body["finishedAt"] for _, kind, body in records
                if kind == "attempt_end" and "finishedAt" in body}
    order, last, stems, shown = {}, {}, {}, set()
    started, walking, repair = False, None, False

    def frame(detail=""):
        projected = _frame(state, revision, rounds, reviews, gate, detail)
        if state in BUILD_STATES:
            progress = delivery_progress(order, last, shown, state, started)
            complete = state == LEAD2_BUILT
            projected.update(chunk=_chunk(order, progress), built=complete,
                             features=[(order[ref], value) for ref, value in progress.items()],
                             deliveryTrace={ref: value for delivery, value in progress.items()
                                            for ref in stems.get(delivery, ())})
            if not gate:
                projected["activity"] = (detail or HOME_STAGES[STAGE[state]] if state not in (LEAD2_READY, LEAD2_BUILT) else
                    "Fixing walk findings" if repair else "Build complete" if complete else
                    "Ready to build" if not started else
                    "Checking deliveries" if last.get("outcome") == "done" else "Building")
        if walking or state == LEAD2_WALK:
            projected["judgment"] = _judge_rows(walking, state, repair, last.get("candidate"), revision)
        return projected

    frames = [frame()]
    for number, kind, event in records:
        detail = ""
        # A revision written by the answer belongs before the transition it caused.
        before = finished.get(event.get("cause"), event.get("startedAt", event.get("finishedAt", 0)))
        subject = event.get("subject", {}).get("lead2_revision", 0) or 0
        while history and (history[0][1] <= before or history[0][0] <= subject):
            revision, _ = history.popleft()
            frames.append(frame())

        if kind == "transition" and event["unit"] is None:
            if state == "A" and event["next"] == "ALIGN":
                rounds += 1
            if state == "B" and event["next"] == "L2-SPEC":
                reviews = 0
            gate = ""
            state = state if event["next"] == "STOPPED" else event["next"]
            if state == LEAD2_WALK and event["input"] == LEAD2_READY:
                repair = False
            if state == LEAD2_READY and event["input"] == "B":
                revision = spec.pins()["B"]
                while history and history[0][0] <= revision:
                    history.popleft()
                plan, order, _ = _deliveries(store, store.read(event["cause"]))
                graph = spec.snapshot(revision).graph
                stems = {ref: {p for story in row.get("stories", ()) for p in graph.follow(story)
                               if graph.nodes.get(p, {}).get("kind") == "promise"}
                         for ref, row in zip(order, plan["build_order"])}
                frames.append({**_frame("B", revision, rounds, reviews),
                               "activity": "Plan approved at B", "approved": True})
        elif kind == "decision_request":
            gate = event["gate"]
        elif kind == "user_words" and not event.get("rejected"):
            gate = ""
        elif kind == "attempt" and event["operation"] == "REVIEW" and not event.get("retryOf"):
            reviews += 1
        elif kind == "attempt" and state == "L2-REVIEW" and event["operation"] == "LEAD2-SPEC":
            detail = f"Review round {reviews} · applying your choice"
        elif kind == "attempt" and state == LEAD2_READY and event["operation"] == "WORK":
            started = True
        elif kind == "lead2_demo_point":
            shown.add(event.get("delivery"))
        elif kind == "lead2_return":
            last = event
        elif kind == "lead2_walk" and "results" in event:
            walking = {**event, "exercised": list(observations(store, read_walk(store, f"r{number}", event)).values())}
        elif kind == "lead2_walk_repair":
            repair = True
        projected = frame(detail)
        if projected != frames[-1]:
            frames.append(projected)
        if kind == "answer" and state == "L2-STACK" and (choices := event["answer"].get("stack")):
            frames.append({**_frame("L2-STACK", revision, rounds, reviews),
                           "activity": "Stack recommendations recorded",
                           "detail": " · ".join(choice["decision"] for choice in choices)})
    for revision, _ in history:
        frames.append(frame())
    return state, frames

def _judge_rows(run, state, repair, candidate, revision):
    if not run:
        return {"*": "under review"} if state == LEAD2_WALK else {}
    statuses = {"works": "walked", "broken": "fixing" if repair else "failed",
                "can't-test-here": "not-verifiable-here"}
    stale = (candidate and run["candidate"] != candidate) or run["revision"] != revision
    rows = sorted(run["exercised"], key=lambda row: row.get("outcome") == "broken" or row.get("wrong_or_lost_result", False))
    return {p: "stale" if stale else statuses["broken" if row.get("wrong_or_lost_result") else row["outcome"]]
            for row in rows if row.get("outcome") for p in row.get("promises", ())}

def _label(text):
    clause = re.split(r"[.!?;:](?:\s|$)|\s[—–]\s|,\s", text.strip(), maxsplit=1)[0]
    words = (clause if len(clause.split()) >= 3 else text).split()
    return shorten(" ".join(words[:8]), width=60, placeholder="…")

def _cell(node, primary, *fields):
    return {"label": _label(node.get("title") or node[primary]),
            "text": "\n\n".join(node[key] for key in (primary, *fields) if node[key])}

def _idea(store, words, graph):
    label = words.partition("\n")[0][2:] if words.startswith("# ") else _label(words)
    ref = store.records("lead2_owner_person")
    node = graph.nodes.get(ref[-1][2]["person"], {}) if ref else {}
    return {"label": label, "owner": node.get("name") or "you", "text": words}

def _name(store, fallback):
    return (store.read(ref)["answer"].get("product_name", "").strip() if (ref := store.cursor().vision) else "") or fallback

def _rows(spec, revision, commit):
    if not revision:
        return []
    graph = spec.snapshot(revision).graph
    nodes, rows = graph.nodes, []
    for ref, status in promise_status(spec, revision, commit).items():
        ancestors, descendants = graph.follow(ref, upstream=True), graph.follow(ref)
        stories = {key: node for key, node in nodes.items() if key in ancestors and node["kind"] == "story"}
        children = {key: node for key, node in nodes.items() if key in descendants}
        rows.append(dict(promise=ref, status=status, group=next(iter(stories), ""),
            feature=_cell(nodes[ref], "result", "action", "not_met_if"),
            stories=[{**_cell(node, "story"), "priority": node.get("priority", "must")} for node in stories.values()],
            checks=[_cell(node, "action", "expected") for node in children.values() if node["kind"] == "check"],
            walks=[_cell(node, "scenario", "interruption") for node in children.values() if node["kind"] == "walk"],
            modules=[{"id": key, **_cell(node, "decision", "reason", "words")}
                     for key, node in children.items() if node["kind"] == "design"]))
    return rows

@dataclass(frozen=True)
class HomeSummary:
    name: str
    owner: str
    idea: str
    stage: int
    label: str
    chip: str
    when: float | None

    @property
    def earlier(self):
        return self.chip in ("Built", "Done", "Stopped", "Missing")

def summary(store, when):
    cursor = store.cursor()
    kickoff = store.read(cursor.kickoff)
    if kickoff.get("mode") != "lead2":
        raise ValueError("Expected a Fresh Lead run")
    gate, state = store.read(cursor.decision)["gate"] if cursor.decision else "", cursor.state
    phase = store.records("transition")[-1][2]["input"] if state == "STOPPED" else state
    stage = 2 if gate == "Stack" else STAGE.get(phase, 0)
    label = HOME_STAGES[stage]
    if phase in (LEAD2_READY, LEAD2_BUILT):
        last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
        _, order, _ = _deliveries(store, store.read(cursor.B))
        shown = {row.get("delivery") for _, _, row in store.records("lead2_demo_point")}
        if chunk := _chunk(order, delivery_progress(order, last, shown, phase, True)):
            label += f" · {chunk}"
    if state == "L2-REVIEW":
        change = max((int(ref[1:]) for ref, _, row in store.records("transition")
                      if row["input"] == "B" and row["next"] == "L2-SPEC"), default=0)
        reviews = sum(int(ref[1:]) > change and row["operation"] == "REVIEW" and not row.get("retryOf")
                      for ref, _, row in store.records("attempt"))
        if reviews:
            label += f" · round {reviews}"
    if state in TERMINAL:
        chip = {"STOPPED": "Stopped", LEAD2_BUILT: "Built"}.get(state, "Done")
        label = {"STOPPED": f"Stopped at {label}", "ACCEPTED": "Done · accepted by you",
                 "SCRIPTED_C": "Done · scripted acceptance"}.get(state, label)
    elif gate:
        chip = "Waiting on you"
        if gate == "B":
            label = "Waiting on you · approve the plan"
    elif cursor.failure or ((pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]):
        chip = "Paused"
    else:
        chip = "Walking" if phase == LEAD2_WALK else "Building" if phase in BUILD_STATES else "Planning"
    words = kickoff["words"].strip()
    spec = SpecStore(store, readonly=True)
    idea = _idea(store, words, spec.snapshot(None if spec.revisions() else 0).graph)
    body = words.partition("\n")[2].strip() if words.startswith("# ") else words
    return HomeSummary(_name(store, idea["label"]), idea["owner"], shorten(body, width=140, placeholder="…"),
                       stage, label, chip, when)

def last_activity(database):
    modified = database.stat().st_mtime
    try:
        wal = database.with_suffix(".sqlite3-wal").stat()
    except FileNotFoundError:
        return modified
    return max(modified, wal.st_mtime) if wal.st_size else modified

def status(store):
    spec = SpecStore(store, readonly=True)
    revisions = spec.revisions()
    state, frames = _timeline(store, spec, revisions)
    cursor = store.cursor()
    decision = store.read(cursor.decision) if cursor.decision else {}
    revision = decision.get("subject", {}).get("lead2_revision")
    if revision is None:
        revision = spec.snapshot().revision if revisions else 0
    latest = frames[-1]
    phase = state if cursor.state == "STOPPED" else cursor.state
    live = ({**latest, "revision": revision} if phase in BUILD_STATES and state in BUILD_STATES else
            _frame(phase, revision, latest["rounds"], latest["reviews"], decision.get("gate", "")))
    if cursor.state == "STOPPED" or not decision and (cursor.failure or (
        (pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]
    )):
        live.update(activity="Stopped" if cursor.state == "STOPPED" else "Paused",
                    detail=cursor.failure.partition(";")[0] or live["detail"])
    elif live["stage"] == 4 and not decision and latest["revision"] == revision:
        live = latest
    if live != latest:
        frames.append(live)
    words = store.read(cursor.kickoff)["words"].strip()
    idea = _idea(store, words, spec.snapshot(revision).graph)
    run = current_walk(store, revision)
    idea["label"] = _name(store, idea["label"])
    answer = store.read(cursor.vision)["answer"] if cursor.vision else {}
    sentences, refs = idea_sentences(words), answer.get("idea_sentence", [])
    idea["line"] = (sentences[refs[0] - 1] if len(refs) == 1 and 0 < refs[0] <= len(sentences)
                    else answer.get("idea_headline", ""))
    waiting = ({"gate": decision["gate"], "title": decision["ask"]["delta"]}
               if decision and live["activity"] == "Waiting on you" else None)
    proof = _proof(store, spec, revision, run)
    return {"idea": idea, "frames": frames, "waiting": waiting, "timeCost": time_and_cost(store),
            "mockups": mock_cards(cursor.scratch, decision, store.records("lead2_approved_mock")),
            "releaseNotes": proof["notes"] if proof and run else None, "proof": proof,
            "trace": {ref: _rows(spec, ref, cursor.candidate) for ref in {f["revision"] for f in frames}}}

def _proof(store, spec, revision, run):
    history = [read_walk(store, ref, row) for ref, _, row in store.records("lead2_walk")
               if row["revision"] == revision and "results" in row]
    if not history:
        return None
    shown = run or history[-1]
    rows = observations(store, shown)
    target = store.read(shown["target"])
    delivery = store.read(target["delivery"])
    defects = {}
    ends = store.records("attempt_end")
    finished = {body["result"]: body.get("finishedAt") for _, _, body in ends}
    work = {ref for ref, _, body in store.records("attempt") if body["operation"] == "WORK"}
    steps = []
    for walked in history:
        walk_target = store.read(walked["target"])
        if walk_target.get("prior"):
            delivery_ref = walk_target["delivery"]
            number = int(delivery_ref[1:])
            at = next((body.get("finishedAt") for ref, _, body in ends
                       if body["attempt"] in work and int(body["attempt"][1:]) < number < int(ref[1:])), None)
            steps.append(dict(kind="fix", ref=delivery_ref, candidate=walked["candidate"], at=at))
        steps.append(dict(kind="rewalk" if walk_target.get("prior") else "walk",
                          ref=walked["ref"], candidate=walked["candidate"],
                          at=finished.get(walked.get("source"))))
        for key, row in (rows if walked["ref"] == shown["ref"] else observations(store, walked)).items():
            if row.get("outcome") != "broken" and not row.get("wrong_or_lost_result") and key not in defects:
                continue
            defects.setdefault(key, {})[row["ref"]] = _observed(store, row)
    accepted = next((row for _, _, row in reversed(store.records("approval"))
                     if row.get("subject", {}).get("walk") == shown["ref"]), {})
    recheck = next((row for ref, _, row in reversed(store.records("lead2_replay"))
                    if int(ref[1:]) > int(shown["ref"][1:]) and row["candidate"] == store.cursor().candidate
                    and row["revision"] == revision), {})
    offer_ref, offer = next(((ref, row) for ref, _, row in reversed(store.records("decision_request"))
                             if row["gate"] == "C" and row["subject"].get("walk") == shown["ref"]), ("", {}))
    replies = reversed(store.records("user_words")) if accepted and offer_ref else ()
    accepted_at = next((row.get("receivedAt") for _, _, row in replies
                        if row.get("request") == offer_ref and not row.get("rejected")), None)
    graph = spec.snapshot(revision).graph
    people = {}
    for node in graph.nodes.values():
        if node["kind"] == "person" and node.get("name"):
            people.setdefault(node["role"], []).append(node["name"])
    stories = {ref: {**story, "people": [
        {"name": name, "role": role} for role in story["roles"] for name in people.get(role, [role])
    ]} for ref, story in shown["stories"].items()}
    design = {}
    for ref, node in graph.nodes.items():
        if node["kind"] != "design":
            continue
        upstream = graph.follow(ref, upstream=True)
        design[ref] = {**_cell(node, "decision", "reason", "words"), "decision": node["decision"],
                       "ownerChoice": node.get("owner_choice") is True, **{
            name: sorted(key for key in upstream if graph.nodes[key]["kind"] == kind)
            for name, kind in (("stories", "story"), ("promises", "promise"))}}
    return dict(revision=revision, candidate=shown["candidate"], current=run is not None, walk=shown["ref"],
                approval="Scripted acceptance" if accepted.get("scripted") else "Accepted by you" if accepted else "",
                launch=bool(shown["launch"]), guide=owner_steps(shown["guide_text"], store.cursor().scratch),
                stories=stories, notes=release_notes(store, shown), design=design,
                steps=steps,
                offer=accepted_at or offer.get("offeredAt"),
                map=delivery["code_map"], fixes=delivery.get("fixes", {}), changed=target.get("changed", []),
                gaps=list(trace_gaps(store, shown, rows)), rows=[_observed(store, row) for row in rows.values()],
                replay=owner_text(recheck.get("reason", ""), store.cursor().scratch),
                defects={key: list(entries.values()) for key, entries in defects.items()})
def _observed(store, row):
    return {key: row.get(key) for key in ("id", "ref", "candidate", "promises", "artifact", "outcome",
                                         "story", "stories", "source", "wrong_or_lost_result")} | {
        "reason": owner_text(row["reason"], store.cursor().scratch), "test": script(store, row) or ""}
