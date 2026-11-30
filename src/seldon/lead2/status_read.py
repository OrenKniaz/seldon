"""C9/C20: project saved Fresh Lead events and spec revisions for the status pane."""

import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from textwrap import shorten

from ..desktop import mock_cards
from ..states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK, TERMINAL
from .build import _deliveries, delivery_progress
from .evidence import promise_status
from .owner_guide import owner_steps, owner_text
from .prompts import idea_sentences
from .replay import script
from .store import SpecStore
from .timing import time_and_cost
from .walk_record import current_walk, observations, read_walk, release_notes, trace_gaps

BUILD_STAGES = {LEAD2_WALK: 7, "C": 8, "ACCEPTED": 8, "SCRIPTED_C": 8}
STAGE = {"NEW": 0, "ALIGN": 1, "A": 1, "L2-STACK": 2, "L2-SPEC": 3, "L2-REVIEW": 4,
         "B": 5, LEAD2_READY: 6, LEAD2_BUILT: 6, **BUILD_STAGES}
ACTIVITY = ["Your idea", "Asking round {round}", "Agreeing the stack", "Writing the plan",
            "Review round {review}", "Preparing your approval"]
EVENTS = ("transition", "attempt", "answer", "attempt_end", "decision_request", "user_words",
          "lead2_demo_point", "lead2_return", "lead2_walk", "lead2_walk_repair")
HOME_STAGES = ("Your idea", "Align the idea", "Agree the stack", "Write the plan", "Review & fix",
               "You approve", "Build", "Judge walks it", "Your OK")

def _frame(state, revision, rounds, reviews, gate="", detail=""):
    stage = 2 if gate.casefold() == "stack" else STAGE[state]
    activity = ACTIVITY[stage].format(round=rounds, review=max(1, reviews)) if stage < 6 else ""
    if gate:
        detail = {"A": f"Align · round {rounds}", "B": "Approve the plan at B",
                  "C": "Try this build and answer in chat"}.get(gate, gate)
    return dict(stage=stage, revision=revision, rounds=rounds, reviews=reviews,
                activity="Waiting on you" if gate else detail or activity,
                detail=detail if gate else "", approved=False)

def _build_frame(state, order, last, started, progress):
    chunk = next((order[ref] for ref, value in progress.items() if value in ("building", "planned")),
                 next(reversed(order.values()), ""))
    complete = state == LEAD2_BUILT
    activity = ("Build complete" if complete else "Ready to build" if not started else
                "Checking deliveries" if last.get("outcome") == "done" else "Building")
    return dict(chunk=chunk, features=[(order[ref], value) for ref, value in progress.items()],
                activity=activity, built=complete)

def _timeline(store, spec, revisions):
    state, gate, revision, rounds, reviews = "NEW", "", 0, 1, 0
    frames = [_frame(state, revision, rounds, reviews)]
    history = deque((ref, datetime.fromisoformat(when).timestamp()) for ref, when in revisions)
    records = sorted((int(ref[1:]), kind, body) for kind in EVENTS for ref, _, body in store.records(kind))
    finished = {body["result"]: body["finishedAt"] for _, kind, body in records
                if kind == "attempt_end" and "finishedAt" in body}
    order, last, stems, shown = {}, {}, {}, set()
    started, walking, repair = False, None, False

    def frame(detail=""):
        projected = _frame(state, revision, rounds, reviews, gate, detail)
        if state in (LEAD2_READY, LEAD2_BUILT) or state in BUILD_STAGES:
            progress = delivery_progress(order, last, shown, state, started)
            build = _build_frame(state, order, last, started, progress)
            projected["deliveryTrace"] = {ref: value for delivery, value in progress.items()
                                          for ref in stems.get(delivery, ())}
            if gate:
                build["activity"] = projected["activity"]
            elif state in BUILD_STAGES:
                build["activity"] = detail or HOME_STAGES[STAGE[state]]
            elif repair:
                build["activity"] = "Fixing walk findings"
            projected.update(build)
        if walking or state == LEAD2_WALK:
            candidate = last.get("candidate")
            projected["judgment"] = _judge_rows(walking, state, repair, candidate, revision)
        return projected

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
            state = event["next"] if event["next"] in STAGE else state
            if state == LEAD2_WALK and event["input"] == LEAD2_READY:
                repair = False
            if state == LEAD2_READY and event["input"] == "B":
                revision = spec.pins()["B"]
                while history and history[0][0] <= revision:
                    history.popleft()
                approval = store.read(event["cause"])
                order, _ = _deliveries(store, approval)
                plan = store.read(approval["subject"]["plan"])["build_order"]
                graph = spec.snapshot(revision).graph
                stems = {ref: {p for story in row.get("stories", ()) for p in graph.follow(story)
                               if graph.nodes.get(p, {}).get("kind") == "promise"}
                         for ref, row in zip(order, plan)}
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
    while history:
        revision, _ = history.popleft()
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
    statuses = promise_status(spec, revision, commit)
    rows = []
    for ref, node in graph.nodes.items():
        if ref not in statuses:
            continue
        stories = graph.follow(ref, upstream=True)
        children = graph.follow(ref)
        story_nodes = [(key, item) for key, item in graph.nodes.items()
                       if key in stories and item["kind"] == "story"]
        rows.append(dict(
            promise=ref,
            group=story_nodes[0][0] if story_nodes else "",
            feature=_cell(node, "result", "action", "not_met_if"),
            stories=[{**_cell(item, "story"), "priority": item.get("priority", "must")}
                     for _, item in story_nodes],
            checks=[_cell(item, "action", "expected") for key, item in graph.nodes.items()
                    if key in children and item["kind"] == "check"],
            walks=[_cell(item, "scenario", "interruption") for key, item in graph.nodes.items()
                   if key in children and item["kind"] == "walk"],
            modules=[{"id": key, **_cell(item, "decision", "reason", "words")} for key, item in graph.nodes.items()
                     if key in children and item["kind"] == "design"],
            status=statuses[ref],
        ))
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
    gate = store.read(cursor.decision)["gate"] if cursor.decision else ""
    phase = state = cursor.state
    if state == "STOPPED":
        phase = store.records("transition")[-1][2]["input"]
    stage = 2 if gate == "Stack" else STAGE.get(phase, 0)
    label = HOME_STAGES[stage]
    if phase in (LEAD2_READY, LEAD2_BUILT):
        last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
        order, _ = _deliveries(store, store.read(cursor.B))
        shown = {row.get("delivery") for _, _, row in store.records("lead2_demo_point")}
        build = _build_frame(phase, order, last, True, delivery_progress(order, last, shown, phase, True))
        if build["chunk"]:
            label += f" · {build['chunk']}"
    if state == "L2-REVIEW":
        change = max((int(ref[1:]) for ref, _, row in store.records("transition")
                      if row["input"] == "B" and row["next"] == "L2-SPEC"), default=0)
        reviews = sum(int(ref[1:]) > change and row["operation"] == "REVIEW" and not row.get("retryOf")
                      for ref, _, row in store.records("attempt"))
        if reviews:
            label += f" · round {reviews}"
    if state in TERMINAL:
        chip = "Stopped" if state == "STOPPED" else "Done"
        if state == "STOPPED":
            label = f"Stopped at {label}"
        elif state == "ACCEPTED":
            label = "Done · accepted by you"
        elif state == "SCRIPTED_C":
            label = "Done · scripted acceptance"
        elif state == LEAD2_BUILT:
            chip = "Built"
    elif gate:
        chip = "Waiting on you"
        if gate == "B":
            label = "Waiting on you · approve the plan"
    elif cursor.failure or ((pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]):
        chip = "Paused"
    else:
        chip = "Walking" if phase == LEAD2_WALK else "Building" if stage >= 6 else "Planning"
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
        if wal.st_size:
            modified = max(modified, wal.st_mtime)
    except FileNotFoundError:
        pass
    return modified

def status(store):
    spec = SpecStore(store, readonly=True)
    revisions = spec.revisions()
    state, frames = _timeline(store, spec, revisions)
    cursor = store.cursor()
    decision = store.read(cursor.decision) if cursor.decision else {}
    revision = decision.get("subject", {}).get("lead2_revision")
    if revision is None:
        revision = spec.snapshot().revision if revisions else 0
    counts = frames[-1]
    build_stage = state in (LEAD2_READY, LEAD2_BUILT) or state in BUILD_STAGES
    live = ({**counts, "revision": revision} if build_stage else
            _frame(cursor.state if cursor.state in STAGE else state, revision,
                   counts["rounds"], counts["reviews"], decision.get("gate", "")))
    if cursor.state == "STOPPED" or not decision and (cursor.failure or (
        (pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]
    )):
        live.update(activity="Stopped" if cursor.state == "STOPPED" else "Paused",
                    detail=cursor.failure.partition(";")[0] or live["detail"])
    elif live["stage"] == 4 and not decision and frames[-1]["revision"] == revision:
        live = frames[-1]
    if frames[-1] != live:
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
    return {"idea": idea, "frames": frames, "waiting": waiting, "timeCost": time_and_cost(store),
            "mockups": mock_cards(cursor.scratch, decision, store.records("lead2_approved_mock")),
            "releaseNotes": release_notes(store, run) if run else None, "proof": _proof(store, spec, revision, run),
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
    defects, shots = {}, {}
    for row in sorted(rows.values(), key=lambda row: int(row["ref"][1:])):
        if artifact := row.get("artifact"):
            for story in row.get("stories", ()):
                shots.setdefault(story, {})[artifact] = {"artifact": artifact, "candidate": row["candidate"]}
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
        for key, row in observations(store, walked).items():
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
    accepted_at = next((row.get("receivedAt") for _, _, row in reversed(store.records("user_words"))
                        if accepted and offer_ref and row.get("request") == offer_ref and not row.get("rejected")), None)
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
        if node["kind"] == "design":
            upstream = graph.follow(ref, upstream=True)
            design[ref] = {**_cell(node, "decision", "reason", "words"), "decision": node["decision"],
                           "ownerChoice": node.get("owner_choice") is True,
                           "stories": sorted(key for key in upstream if graph.nodes[key]["kind"] == "story"),
                           "promises": sorted(key for key in upstream if graph.nodes[key]["kind"] == "promise")}
    return dict(revision=revision, candidate=shown["candidate"], current=run is not None, walk=shown["ref"],
                approval="Scripted acceptance" if accepted.get("scripted") else "Accepted by you" if accepted else "",
                launch=bool(shown["launch"]), guide=owner_steps(shown["guide_text"], store.cursor().scratch),
                stories=stories, notes=release_notes(store, shown), design=design,
                steps=steps,
                shots={story: list(items.values()) for story, items in shots.items()},
                offer=accepted_at or offer.get("offeredAt"),
                map=delivery["code_map"], fixes=delivery.get("fixes", {}), changed=target.get("changed", []),
                gaps=list(trace_gaps(store, shown, rows)), rows=[_observed(store, row) for row in rows.values()],
                replay=owner_text(recheck.get("reason", ""), store.cursor().scratch),
                defects={key: list(entries.values()) for key, entries in defects.items()})
def _observed(store, row):
    check = script(store, row)
    return {key: row.get(key) for key in ("id", "ref", "candidate", "promises", "artifact", "outcome",
                                         "story", "stories", "source", "wrong_or_lost_result")} | {
        "reason": owner_text(row["reason"], store.cursor().scratch), "test": check or ""}
