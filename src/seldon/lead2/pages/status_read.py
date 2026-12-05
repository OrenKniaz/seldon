"""C20: assemble the read-only status payload for the Plan, Walk and Proof tabs."""

from seldon.lead2.planning.prompts import idea_sentences
from seldon.lead2.planning import dream_map
from seldon.shared.owner_card_text import clean
from .status_common import BUILD_STATES, _idea, _name
from .status_common import HOME_STAGES as HOME_STAGES
from .status_look import read_look
from .status_plan import _frame, _rows, _timeline
from .status_proof import read_proof
from .status_summary import HomeSummary as HomeSummary
from .status_summary import last_activity as last_activity
from .status_summary import summary as summary
from seldon.lead2.store import SpecStore, plan_usage
from .timing import time_and_cost
from seldon.lead2.walk.walk_record import current_walk
from seldon.lead2.walk import checker_projection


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
        live = _frame(phase, revision, latest["rounds"], latest["reviews"], decision.get("gate", ""))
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
    waiting = (
        {"gate": decision["gate"], "title": decision["ask"]["delta"]}
        if decision and live["activity"] == "Waiting on you"
        else None
    )
    proof = read_proof(store, spec, revision, run)
    checker = checker_projection.status(store, revision, cursor.candidate)
    checker_states = checker_projection.promise_states(checker) if checker else {}
    expanded = clean(dream_map.latest(store), store)
    usage = plan_usage.summary(store)
    return {
        "idea": idea,
        "frames": frames,
        "waiting": waiting,
        "timeCost": time_and_cost(store),
        "mockups": read_look(store, cursor, decision),
        "releaseNotes": proof["notes"] if proof and run else None,
        "proof": proof,
        **({"checker": checker} if checker else {}),
        **({"planToolUsage": usage} if usage else {}),
        **({"dreamMap": {"svg": dream_map.svg(expanded), "outOfScope": expanded["outOfScope"]}}
           if expanded else {}),
        "trace": {ref: _rows(spec, ref, cursor.candidate, checker_states if ref == revision else None)
                  for ref in {f["revision"] for f in frames}},
    }


def _idea_line(words, answer):
    sentences = idea_sentences(words)
    refs = answer.get("idea_sentence", [])
    if len(refs) == 1:
        position = refs[0]
        if 0 < position <= len(sentences):
            return sentences[position - 1]
    return answer.get("idea_headline", "")
