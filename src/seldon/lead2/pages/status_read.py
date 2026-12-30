"""C20: assemble the read-only status payload for the Plan, Walk and Proof tabs."""

from seldon.lead2.planning.prompts import idea_sentences
from seldon.lead2.planning import align_turn, alignment, dream_map
from seldon.lead2.common.delivery_plan import delivery_name, wave_label
from seldon.shared import owner_cards
from seldon.shared.owner_card_text import clean, titled
from seldon.shared.owner_card_views import STAGES, owner_line, passage
from .status_common import BUILD_STATES, _idea, _name
from .status_common import HOME_STAGES as HOME_STAGES
from .status_look import read_look
from .status_plan import _frame, _rows, _timeline, interruption, story_cards
from .status_proof import read_proof
from .status_summary import HomeSummary as HomeSummary
from .status_summary import last_activity as last_activity
from .status_summary import summary as summary
from seldon.lead2.store import SpecStore
from .timing import time_and_cost
from seldon.lead2.walk.walk_record import current_walk, matches_offer
from seldon.lead2.common import chat

ALIGN_ACTION = {"understand": "Confirm the understanding", "expand": "Review expansion ideas",
                "lock": "Review the vision for lock", "reopen": "Keep or revise the understanding"}


def _views(store, frames):
    """One reading per displayed offer, with delivery only on that plan's revisions."""
    views, locks = {}, set()
    for frame in frames:
        request, plan = frame.get("request"), frame.get("plan")
        if not request:
            continue
        key = f"{request}/{plan}/{frame['revision']}" if plan else request
        frame["view"] = key
        if key in views:
            continue
        view = align_turn.read(store, request, plan=plan, revision=frame["revision"])
        turn = view["turn"]
        if turn["stage"] == "lock":
            locks.add(key)
        issues = [dict(id=g["id"], question=g["question"],
                       assumption=g["options"][0]["label"] if g.get("assumed") else "") for g in turn["issues"]]
        views[key] = {
            "map": view["mapView"], "stage": STAGES[turn["stage"]], "owner": owner_line(turn["owner"]),
            "passage": [list(line) for line in passage(turn)], "ambition": turn["ambition"],
            "focus": [ref for move in turn["moves"] for ref in move["focus"]],
            "issues": issues, "settled": turn["settled"], "changes": turn["changes"],
            "quality": turn["quality"], "risks": turn["risks"], "scope": turn["inScope"], "uses": turn["uses"],
        }
    if views:
        from seldon.lead2.planning import preview_job

        views = titled(clean(views, store), store)
        preview_job.attach(store, views, locks)
    return views


def waiting_title(store, decision):
    subject = decision["subject"]
    if "alignment" not in subject:
        return decision["ask"]["delta"]
    turn = store.read(subject["alignment"])
    summary = (turn.get("noteEffect") or {}).get("why") or turn["reason"]
    action = next((g["question"] for g in decision["ask"]["groups"] if g["id"] not in {"size", "round"}),
                  ALIGN_ACTION[subject["alignStage"]] + ".")
    return " ".join([*idea_sentences(summary)[:1], action])


def status(store, *, overview=False):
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
    if phase in BUILD_STATES and state in BUILD_STATES:
        live = {**latest, "revision": revision}
    else:
        stage = decision.get("subject", {}).get("alignStage")
        detail = ALIGN_ACTION.get(stage, "")
        live = _frame(phase, revision, latest["rounds"], latest["reviews"], decision.get("gate", ""), detail)
        live.update({key: latest[key] for key in ("request", "alignment", "plan", "demos") if key in latest})
        if live["stage"] <= 1:
            live["alignStep"] = stage or latest.get("alignStep", "understand")
    current, background, processing = owner_cards.visible(store, cursor)
    if activity := interruption(store, cursor):
        live.update(activity=activity, detail=cursor.failure.partition(";")[0])
    elif processing and not current:
        live.update(activity=owner_cards.PROCESSING, detail="")
    elif live["stage"] == 4 and not decision and latest["revision"] == revision:
        live = latest
    if live != latest:
        frames.append(live)
    words = store.read(cursor.kickoff)["words"].strip()
    idea = _idea(store, words, spec.snapshot(revision).graph)
    run = current_walk(store, revision)
    idea["label"] = _name(store, idea["label"] if words.startswith("# ") else "New plan")
    answer = store.read(cursor.vision)["answer"] if cursor.vision else {}
    idea["line"] = _idea_line(words, answer)
    idea["agreed"] = bool(cursor.A)
    waiting = (
        {"gate": decision["gate"], "title": waiting_title(store, decision)}
        if current and live["activity"] == "Waiting on you"
        else None
    )
    if not waiting and (access := next(iter(background.values()), None)):
        waiting = {"gate": access["gate"], "title": access["ask"]["proposal"]}
    proof = read_proof(store, spec, revision, run)
    if (run and current and waiting and decision["subject"].get("walk")
            and matches_offer(run, proof["notes"], decision["subject"])):
        item = owner_cards.read_offer(store, cursor.decision)
        proof["choice"] = chat.visible_request(cursor.decision, item)["ask"]["groups"][0]
    waiting = titled(waiting, store, revision) if waiting else None
    if overview:
        views = _views(store, [live])
        trace = _rows(spec, revision, cursor.candidate)
        return home_view(idea, live, waiting, views, story_cards(spec.snapshot(revision).graph), trace, proof)
    current = alignment.state(store)
    expanded = clean(dream_map.latest(store), store) if "map" not in current else None
    # Keep the compact current walk for state.json readers. Replay always selects a bound view.
    understanding = None
    if mapped := current.get("map"):
        understanding = clean({
            "stage": decision.get("subject", {}).get("alignStage"),
            "surfaces": dream_map.journeys(mapped),
            "missingWalks": [role["label"] for role in mapped["roles"]
                             if role["id"] in current.get("missingWalks", [])],
            "outOfScope": [row["label"] for row in mapped["outOfScope"]],
            "settled": alignment.settled(current), "ideas": current.get("ideas", []),
            "thin": current.get("thin", []),
        }, store)
    frame_revisions = {f["revision"] for f in frames}
    plan_refs = {f["plan"] for f in frames if "plan" in f}
    agreed = spec.snapshot(spec.pins().get("A", 0)).graph.nodes if revisions else {}
    return {
        "idea": idea,
        "frames": frames,
        "waiting": waiting,
        "timeCost": time_and_cost(store),
        "mockups": read_look(store, cursor, decision),
        "releaseNotes": proof["notes"] if proof and run else None,
        "proof": proof,
        "understanding": understanding,
        "views": _views(store, frames),
        "planWork": {ref: [{"id": f"delivery-{i}", "label": wave_label(i, row),
                           "demo": row.get("demo") or delivery_name(row), "stories": row["stories"]}
                           for i, row in enumerate(store.read(ref)["build_order"], 1)] for ref in plan_refs},
        "stories": {ref: [{**story, "agreed": story["id"] in agreed}
                          for story in story_cards(spec.snapshot(ref).graph)] for ref in frame_revisions},
        **({"dreamMap": {"svg": dream_map.svg(expanded), "outOfScope": expanded["outOfScope"]}}
           if expanded else {}),
        "trace": {ref: _rows(spec, ref, cursor.candidate, {key: row["status"] for key, row in proof["notes"].get("requiredPromises", {}).items()}
                             if ref == revision and run and proof else None)
                  for ref in frame_revisions},
    }


def home_view(idea, frame, waiting, views, stories, trace, proof):
    """Only send what the same story dial needs. No replay, designs, guides or evidence files."""
    revision = frame["revision"]
    notes = proof.get("notes") if proof and proof["current"] else None
    if notes:
        notes = {key: notes.get(key) for key in (
            "candidate", "revision", "recommendAccept", "gaps", "ownerFieldChecks", "deliveryExclusions"
        )}
        notes["requiredPromises"] = dict.fromkeys(proof["notes"].get("requiredPromises", {}))
    if proof:
        checks = {ref: dict(status=row["status"], receipt=row["receipt"])
                  for ref, row in proof["checks"].items()}
        proof = {key: proof[key] for key in ("candidate", "revision", "current", "stories", "gaps", "choice")
                 if key in proof}
        proof["checks"] = checks
    return {
        "idea": idea, "frames": [frame], "waiting": waiting, "proof": proof, "releaseNotes": notes,
        "views": {ref: {"map": {"surfaces": view["map"]["surfaces"]}} for ref, view in views.items()},
        "stories": {revision: stories},
        "trace": {revision: [dict(promise=row["promise"], stories=row["stories"]) for row in trace]},
    }


def _idea_line(words, answer):
    sentences = idea_sentences(words)
    refs = answer.get("idea_sentence", [])
    if len(refs) == 1:
        position = refs[0]
        if 0 < position <= len(sentences):
            return sentences[position - 1]
    return answer.get("idea_headline", "")
