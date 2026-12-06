"""C18/C23: a silent foreground check leaves a resumable diagnosis."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from seldon.lead2.common import chat
from seldon.lead2.common import repeated_work as loop
from seldon.shared import gitwork, rule_hits
from seldon.shared.decisions import Waiting
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.walk_activity import WalkStalled
from . import replay

GATE = "Walk stall"


@contextmanager
def attempt(store, workspace, target, candidate, revision):
    clean, ref = True, target
    try:
        yield
    except WalkStalled as error:
        clean = error.cleanup_verified
        suite = replay.capture(workspace, candidate) if clean else None
        with store.transaction():
            ref = _record_stall(store, target, candidate, revision, error, clean, suite)
        if not clean:
            raise UncertainCleanup(f"Verify the walk process cleanup using {error.diagnostics} before resuming.")
    except UncertainCleanup:
        clean = False
        raise
    finally:
        if clean:
            reconcile_call(store)
            dispose(store, workspace, ref)


def _record_stall(store, target, candidate, revision, error, clean, suite):
    ref = store.record("lead2_walk_stall", {
        "target": target, "candidate": candidate, "revision": revision,
        "outcome": "stalled", "verdict": None, "suite": suite,
        "diagnostics": error.diagnostics, "cleanupVerified": clean,
        **error.diagnosis, "stories": [error.diagnosis["story"]] if error.diagnosis["story"] else [],
    })
    check = error.diagnosis["check"] or target
    stopped = error.diagnosis["lastStep"] or "no completed step"
    loop.record(store, revision, ref, [check], {}, tried=f"Reached {stopped}.",
                failed={check: error.diagnosis["expected"]})
    rule_hits.hit(store, "walk-foreground-silence", check, 1,
                  "save-for-resume" if clean else "pause-for-cleanup", ref)
    return ref


def dispose(store, workspace, ref, receipt=None):
    if workspace and (not receipt or not receipt.get("executionStarted") or receipt["cleanupVerified"]):
        if not gitwork.remove_worktree(store.root.parent, workspace):
            store.record("lead2_worktree_cleanup",
                         dict(receipt=ref, workspace=workspace, cleanupVerified=False))


def direction(store, ref):
    return next((row["direction"] for _, _, row in reversed(store.records("lead2_walk_direction"))
                 if row["stall"] == ref), "")


def check_replay_cleanup(ref, receipt):
    if receipt.get("executionStarted") and not receipt["cleanupVerified"]:
        raise UncertainCleanup(f"Replay cleanup is unverified. Inspect receipt {ref} before resuming.")


def deferred(store, target, revision):
    return next((row["check"] or target for _, _, row in reversed(store.records("lead2_walk_stall"))
                 if row["target"] == target and (row["check"] or target) in loop.limits(store, revision)), None)


def prepare(store, target, candidate, revision, replay_ref=None, receipt=None):
    receipt = receipt or {}
    check_replay_cleanup(replay_ref, receipt)
    history = [(ref, row) for ref, _, row in store.records("lead2_walk_stall")
               if (row["target"], row["candidate"], row["revision"]) == (target, candidate, revision)]
    if found := receipt.get("walkStall"):
        history.insert(0, (replay_ref, {
            **found, "candidate": candidate, "revision": revision, "suite": None, "cleanupVerified": True,
            "diagnostics": str(Path(receipt["evidenceDir"]) / "replay"),
        }))
    if not history:
        return None, None, {}
    ref, row = history[-1]
    if not row["cleanupVerified"]:
        raise UncertainCleanup(f"Verify the walk process cleanup using {row['diagnostics']} before resuming.")
    advice = direction(store, ref)
    check = row["check"] or target
    counts = loop.exhausted_counts(store, revision, [check])
    if check in counts:
        step = row["lastStep"] or "no completed step"
        report = (f"Build `{row['candidate']}`, revision {row['revision']}. "
                  f"Check `{row['check']}` stalled again with no verdict. "
                  f"Last completed step was {step}. Expected observation is {row['expected']} "
                  f"Diagnostics are in {row['diagnostics']}.")
        options = chat.options(("report", "Carry this to C", "Keep the unfinished check visible at release review."),
                               ("pause", "Pause", "Wait for the owner to resume."))
        groups = [chat.group(chat.ROUND, "How should the check continue?", options)]
        with store.transaction():
            request = chat.request(store, GATE, row["revision"], groups,
                                   proposal=loop.owner_history(store, revision, [check], report),
                                   summary="Saved check stalled", stall=ref, candidate=row["candidate"])
            if request:
                rule_hits.hit(store, "walk-stall-attempts", check, counts[check], "ask-owner", ref, request=request)
        raise Waiting()
    return ref, row["suite"], {
        "Stalled saved check": {
            key: row[key] for key in ("check", "stories", "lastStep", "expected", "diagnostics")
        },
        "Walk recovery": advice or (
            "Start with that check and its launch and seed prerequisites. Use fresh disposable data. "
            "Exercise the blocked step directly or add a meaningful checkpoint, then finish the other assigned stories."
        ),
        "Earlier attempts": loop.context(store, revision, [check]),
    }


def reply(store, user, ref, item):
    response, words, choices = chat.read_reply(store, user, ref, item)
    picked = next(row["optionId"] for row in choices if row["group"] == chat.ROUND)
    stall = item["subject"]["stall"]
    with store.transaction():
        source = store.record("user_words", {**response, "words": words, "origin": item["origin"]})
        row = store.read(stall)
        key = row["check"] or row["target"]
        if picked in {"owner", "pause"}:
            rule_hits.resolve(store, ref, source, {key: "pause"})
            chat.set_paused(store, True)
        else:
            store.cursor(replace(store.cursor(), decision=None, failure=""))
        if picked in {"report", "other"}:
            rule_hits.resolve(store, ref, source, {key: "carry-unverified"})
            loop.defer(store, row["revision"], source, {key: chat.reply_text(response, choices) or row["expected"]})
        elif picked not in {"owner", "pause"}:
            advice = ("Use a different method to observe the blocked action directly on disposable data."
                      if picked == "another" else words)
            store.record("lead2_walk_direction", {"stall": stall, "direction": advice, "source": source})
    if picked in {"owner", "pause"}:
        raise Waiting()
