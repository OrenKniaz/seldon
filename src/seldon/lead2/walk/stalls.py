"""C18/C23: a silent foreground check leaves a resumable diagnosis."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from seldon.lead2.common import chat
from seldon.shared import gitwork
from seldon.shared.decisions import Waiting
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.walk_activity import WalkStalled
from . import replay

GATE = "Walk stall"


@contextmanager
def attempt(store, workspace, target, candidate, revision):
    clean = True
    try:
        yield
    except WalkStalled as error:
        clean = error.cleanup_verified
        store.record("lead2_walk_stall", {
            "target": target, "candidate": candidate, "revision": revision,
            "outcome": "stalled", "verdict": None,
            "suite": replay.capture(workspace, candidate) if clean else None,
            "diagnostics": error.diagnostics, "cleanupVerified": clean,
            **error.diagnosis, "stories": [error.diagnosis["story"]] if error.diagnosis["story"] else [],
        })
        if not clean:
            raise UncertainCleanup(f"Verify the walk process cleanup using {error.diagnostics} before resuming.")
    except UncertainCleanup:
        clean = False
        raise
    finally:
        if clean:
            reconcile_call(store)
            gitwork.git(store.root.parent, "worktree", "remove", "--force", workspace)


def position(row):
    return row["check"], row["story"], row["lastStep"]


def direction(store, ref):
    return next((row["direction"] for _, _, row in reversed(store.records("lead2_walk_direction"))
                 if row["stall"] == ref), "")


def check_replay_cleanup(ref, receipt):
    if receipt.get("executionStarted") and not receipt["cleanupVerified"]:
        raise UncertainCleanup(f"Replay cleanup is unverified. Inspect receipt {ref} before resuming.")


def prepare(store, target, candidate, revision, replay_ref, receipt):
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
    if not advice and any(position(old) == position(row) and set(row["steps"]) <= set(old["steps"])
                          for _, old in history[:-1]):
        step = row["lastStep"] or "no completed step"
        report = (f"Build `{row['candidate']}`, revision {row['revision']}. "
                  f"Check `{row['check']}` stalled again with no verdict. "
                  f"Last completed step was {step}. Expected observation is {row['expected']} "
                  f"Diagnostics are in {row['diagnostics']}.")
        choices = chat.options(
            ("another", "Try a different approach", "Exercise the blocked action directly with disposable data."),
            ("owner", "Run the check yourself", "Pause so you can try the blocked step and share what you see."),
            ("pause", "Pause", "Resume later from this check and its diagnosis."),
        )
        chat.request(store, GATE, row["revision"], [chat.group(chat.ROUND, "How should the check continue?", choices)],
                     proposal=report, summary="Saved check stalled", stall=ref, candidate=row["candidate"])
        raise Waiting()
    return ref, row["suite"], {
        "Stalled saved check": {
            key: row[key] for key in ("check", "stories", "lastStep", "expected", "diagnostics")
        },
        "Walk recovery": advice or (
            "Start with that check and its launch and seed prerequisites. Use fresh disposable data. "
            "Exercise the blocked step directly or add a meaningful checkpoint, then finish the other assigned stories."
        ),
    }


def reply(store, user, ref, item):
    response, words, choices = chat.read_reply(store, user, ref, item)
    picked = next(row["optionId"] for row in choices if row["group"] == chat.ROUND)
    stall = item["subject"]["stall"]
    with store.transaction():
        source = store.record("user_words", {**response, "words": words, "origin": item["origin"]})
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        if picked in {"owner", "pause"}:
            chat.set_paused(store, True)
        else:
            advice = ("Use a different method to observe the blocked action directly on disposable data."
                      if picked == "another" else words)
            store.record("lead2_walk_direction", {"stall": stall, "direction": advice, "source": source})
    if picked in {"owner", "pause"}:
        raise Waiting()
