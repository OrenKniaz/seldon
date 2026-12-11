"""C15/C20: read walk history, observed results and their display status."""

from seldon.shared.states import LEAD2_WALK
from seldon.lead2.walk.check_results import uses_current_qa
from seldon.lead2.walk.owner_guide import owner_text
from seldon.lead2.walk.replay import script
from .status_common import record_number
from seldon.lead2.walk.observations import observations, observed_reason, read_walk


def judgment_rows(run, state, repair, candidate, revision):
    if not run or not uses_current_qa(run):
        return {"*": "under review"} if state == LEAD2_WALK else {}
    statuses = {
        "works": "walked",
        "broken": "fixing" if repair else "failed",
        "can't-test-here": "not-verifiable-here",
    }
    stale = (candidate and run["candidate"] != candidate) or run["revision"] != revision
    rows = sorted(run["exercised"], key=_broken)
    judgments = {}
    for row in rows:
        if row.get("outcome"):
            outcome = "broken" if row.get("wrong_or_lost_result") else row["outcome"]
            for promise in row.get("promises", ()):
                judgments[promise] = "stale" if stale else statuses[outcome]
    return judgments


def _broken(row):
    return row.get("outcome") == "broken" or row.get("wrong_or_lost_result", False)


def walk_rows(store, ref, event):
    return {**event, "exercised": list(observations(store, read_walk(store, ref, event)).values())}


def walk_history(store, revision, current):
    return [
        current if current and current["ref"] == ref else read_walk(store, ref, row)
        for ref, _, row in store.records("lead2_walk")
        if row["revision"] == revision and "results" in row
    ]


def observed_row(store, row):
    return {
        key: row.get(key)
        for key in (
            "id",
            "ref",
            "candidate",
            "revision",
            "promises",
            "artifact",
            "outcome",
            "story",
            "stories",
            "source",
            "wrong_or_lost_result",
        )
    } | {"reason": owner_text(observed_reason(row), store.cursor().scratch), "test": script(store, row) or ""}


def walk_sequence(store, history, shown, rows):
    defects = {}
    ends = store.records("attempt_end")
    finished = {body["result"]: body.get("finishedAt") for _, _, body in ends}
    work = {ref for ref, _, body in store.records("attempt") if body["operation"] == "WORK"}
    steps = []
    for walked in history:
        walk_target = store.read(walked["target"])
        if walk_target.get("prior"):
            delivery_ref = walk_target["delivery"]
            at = _repair_finished_at(delivery_ref, ends, work)
            steps.append(dict(kind="fix", ref=delivery_ref, candidate=walked["candidate"], at=at))
        steps.append(
            dict(
                kind="rewalk" if walk_target.get("prior") else "walk",
                ref=walked["ref"],
                candidate=walked["candidate"],
                at=finished.get(walked.get("source")),
            )
        )
        results = rows if walked["ref"] == shown["ref"] else observations(store, walked)
        for key, row in results.items():
            if not _broken(row) and key not in defects:
                continue
            defects.setdefault(key, {})[row["ref"]] = observed_row(store, row)
    return steps, {key: list(entries.values()) for key, entries in defects.items()}


def _repair_finished_at(delivery_ref, ends, work):
    delivery_number = record_number(delivery_ref)
    for ref, _, body in ends:
        attempt = body["attempt"]
        if attempt in work and record_number(attempt) < delivery_number < record_number(ref):
            return body.get("finishedAt")
