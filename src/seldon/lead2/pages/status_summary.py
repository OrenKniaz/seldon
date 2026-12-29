"""C20: read the compact run summary shown on the status home."""

from dataclasses import dataclass
from textwrap import shorten

from seldon.shared import owner_cards
from seldon.shared.states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK, TERMINAL
from seldon.lead2.common.delivery_plan import _deliveries, delivery_progress
from .status_common import BUILD_STATES, HOME_STAGES, STAGE, _chunk, _idea, _name, record_number
from seldon.lead2.store import SpecStore
from seldon.lead2.walk.engine import first_card
from seldon.lead2.walk.walk_record import current_walk, matches_offer, release_notes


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
    current, background, processing = owner_cards.visible(store, cursor)
    decision = store.read(current) if current else {}
    gate, state = decision.get("gate"), cursor.state
    phase = store.records("transition")[-1][2]["input"] if state == "STOPPED" else state
    stage = 2 if gate == "Stack" else STAGE.get(phase, 0)
    label = HOME_STAGES[stage]
    if phase in (LEAD2_READY, LEAD2_BUILT):
        last = store.read(cursor.leadReturn) if cursor.leadReturn else {}
        _, order, _ = _deliveries(store, store.read(cursor.B))
        shown = {row.get("delivery") for _, _, row in store.records("lead2_demo_point")}
        handoff = store.read(cursor.checkin) if cursor.checkin else {}
        if chunk := _chunk(order, delivery_progress(order, last, shown, phase, True, handoff)):
            label += f" · {chunk}"
    if state == "L2-REVIEW":
        change = max(
            (
                record_number(ref)
                for ref, _, row in store.records("transition")
                if row["input"] == "B" and row["next"] == "L2-SPEC"
            ),
            default=0,
        )
        reviews = sum(
            record_number(ref) > change and row["operation"] == "REVIEW" and not row.get("retryOf")
            for ref, _, row in store.records("attempt")
        )
        if reviews:
            label += f" · round {reviews}"
    if state in TERMINAL:
        chip = {"STOPPED": "Stopped", LEAD2_BUILT: "Built"}.get(state, "Done")
        label = {
            "STOPPED": f"Stopped at {label}",
            "ACCEPTED": "Done · accepted by you",
            "SCRIPTED_C": "Done · scripted acceptance",
        }.get(state, label)
    elif gate or background:
        chip = "Waiting on you"
        if gate == "B":
            label = "Waiting on you · approve the plan"
    elif cursor.failure or ((pauses := store.records("lead2_pause")) and pauses[-1][2]["paused"]):
        chip = "Paused"
    elif processing:
        chip = owner_cards.PROCESSING
    else:
        chip = "Walking" if phase == LEAD2_WALK else "Building" if phase in BUILD_STATES else "Planning"
    spec = SpecStore(store, readonly=True)
    subject = decision.get("subject", {})
    if chip == "Walking" or subject.get("walk"):
        run = current_walk(store, spec.snapshot().revision)
        notes = release_notes(store, run) if run else None
        if notes and (not current or matches_offer(run, notes, subject)):
            label = first_card(store, run, notes)["lead"][0]
    words = kickoff["words"].strip()
    idea = _idea(store, words, spec.snapshot(None if spec.revisions() else 0).graph)
    body = words.partition("\n")[2].strip() if words.startswith("# ") else words
    return HomeSummary(
        _name(store, idea["label"]),
        idea["owner"],
        shorten(body, width=140, placeholder="…"),
        stage,
        label,
        chip,
        when,
    )


def last_activity(database):
    modified = database.stat().st_mtime
    try:
        wal = database.with_suffix(".sqlite3-wal").stat()
    except FileNotFoundError:
        return modified
    return max(modified, wal.st_mtime) if wal.st_size else modified
