"""C20: assemble the read-only status payload for the Plan, Walk and Proof tabs."""

from seldon.lead2.planning.prompts import idea_sentences
from seldon.lead2.planning import alignment, dream_map
from seldon.shared.owner_card_text import clean
from .status_common import BUILD_STATES, _idea, _name
from .status_common import HOME_STAGES as HOME_STAGES
from .status_look import read_look
from .status_plan import _frame, _rows, _timeline, story_cards
from .status_proof import read_proof
from .status_summary import HomeSummary as HomeSummary
from .status_summary import last_activity as last_activity
from .status_summary import summary as summary
from seldon.lead2.store import SpecStore
from .timing import time_and_cost
from seldon.lead2.walk.walk_record import current_walk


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
    if phase in BUILD_STATES and state in BUILD_STATES:
        live = {**latest, "revision": revision}
    else:
        stage = decision.get("subject", {}).get("alignStage")
        detail = {"understand": "Confirm the understanding", "expand": "Review expansion ideas",
                  "lock": "Review the vision for lock"}.get(stage, "")
        live = _frame(phase, revision, latest["rounds"], latest["reviews"], decision.get("gate", ""), detail)
    if (
        cursor.state == "STOPPED"
        or not decision
        and (cursor.failure or ((pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]))
    ):
        live.update(
            activity="Stopped" if cursor.state == "STOPPED" else "Paused",
            detail=cursor.failure.partition(";")[0] or live["detail"],
        )
    elif live["stage"] == 4 and not decision and latest["revision"] == revision:
        live = latest
    if live != latest:
        frames.append(live)
    words = store.read(cursor.kickoff)["words"].strip()
    idea = _idea(store, words, spec.snapshot(revision).graph)
    run = current_walk(store, revision)
    idea["label"] = _name(store, idea["label"])
    answer = store.read(cursor.vision)["answer"] if cursor.vision else {}
    idea["line"] = _idea_line(words, answer)
    idea["agreed"] = bool(cursor.A)
    current = alignment.state(store)
    waiting = (
        {"gate": decision["gate"], "title": decision["ask"]["delta"]}
        if decision and live["activity"] == "Waiting on you"
        else None
    )
    proof = read_proof(store, spec, revision, run)
    expanded = clean(dream_map.latest(store), store) if "map" not in current else None
    understanding = None
    if mapped := current.get("map"):
        understanding = clean({
            "phase": current["phase"], "stage": decision.get("subject", {}).get("alignStage"),
            "surfaces": dream_map.journeys(mapped),
            "missingWalks": [role["label"] for role in mapped["roles"]
                             if role["id"] in current.get("missingWalks", [])],
            "inScope": current["inScope"],
            "outOfScope": [row["label"] for row in mapped["outOfScope"]],
            "settled": alignment.settled(current),
            "questions": [row["question"] for row in current["questions"]
                          if row["id"] not in current.get("answered", [])]
                         + [row["label"] for row in mapped["gaps"]
                            if "gap:" + row["id"] not in current.get("answered", [])],
            "ideas": current.get("ideas", []),
            "thin": current.get("thin", []),
        }, store)
    frame_revisions = {f["revision"] for f in frames}
    return {
        "idea": idea,
        "frames": frames,
        "waiting": waiting,
        "timeCost": time_and_cost(store),
        "mockups": read_look(store, cursor, decision),
        "releaseNotes": proof["notes"] if proof and run else None,
        "proof": proof,
        "understanding": understanding,
        "stories": {ref: story_cards(spec.snapshot(ref).graph) for ref in frame_revisions},
        **({"dreamMap": {"svg": dream_map.svg(expanded), "outOfScope": expanded["outOfScope"]}}
           if expanded else {}),
        "trace": {ref: _rows(spec, ref, cursor.candidate, {key: row["status"] for key, row in proof["notes"].get("requiredPromises", {}).items()}
                             if ref == revision and run and proof else None)
                  for ref in frame_revisions},
    }


def _idea_line(words, answer):
    sentences = idea_sentences(words)
    refs = answer.get("idea_sentence", [])
    if len(refs) == 1:
        position = refs[0]
        if 0 < position <= len(sentences):
            return sentences[position - 1]
    return answer.get("idea_headline", "")
