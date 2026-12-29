"""Carry stopped walk progress separately from proof and dispose of replay worktrees."""

from seldon.lead2.build import environment
from seldon.lead2.common import chat, repeated_work as loop
from seldon.lead2.pages.timing import walk_calls
from seldon.shared import gitwork
from seldon.shared.processes import UncertainCleanup

from .preview import launch_fields


def _observed(ledger):
    return {key for group in ("findings", "positiveProofClaims")
            if isinstance(rows := ledger.get(group), list)
            for row in rows if isinstance(row, dict) and isinstance(row.get("evidenceIds"), list)
            for key in row["evidenceIds"] if isinstance(key, str)}


def progress(folder, paths, workspace, ledger, diagnosis, scope, stopped):
    steps = scope.keys() & _observed(ledger)
    current = ledger.get("currentStep")
    point = [diagnosis["limit"], current, sorted(steps)]
    repeated = any(row.get("point") == point for _, row in stopped)
    # A walk can span many slices. Count stops against the retry route only when stuck.
    fresh = steps.difference(*(_observed(row.get("partialLedger", {})) for _, row in stopped))
    ask = repeated or (len(stopped) + 1 >= loop.ROUTE_AFTER and not fresh)
    return dict(point=point, ask=ask, partialLedger=ledger, **launch_fields(folder, paths, workspace),
                activity=ledger.get("activity") or diagnosis.get("lastEvent"))


def retry(store, revision, target, stopped):
    if not stopped:
        return {}, ""
    ref, last = stopped[-1]
    context = {key: last.get(key) for key in ("reason", "partialLedger", "launch", "launchError", "activity")}
    context["evidenceDirectory"] = last["evidence"]
    if last.get("ask"):
        reason = f"The walk stopped again. {last['reason']}."
        result = environment.walk_choice(store, revision, f"walk:{ref}",
            "\n".join([reason, *walk_calls(store, target)]), chat.options(
                ("field", "Skip this walk", "Carry the delivery forward as unchecked."),
                ("again", "Try again", "Use the saved progress on the same build.")))
        if result["status"] == "field":
            return {}, reason + " The owner skipped the remaining walk."
        context["direction"] = store.read(result["reply"])["words"]
    return context, ""


def dispose(store, workspace, ref, receipt=None):
    if workspace and (not receipt or not receipt.get("executionStarted") or receipt["cleanupVerified"]):
        if not gitwork.remove_worktree(store.project, workspace):
            store.record("lead2_worktree_cleanup",
                         dict(receipt=ref, workspace=workspace, cleanupVerified=False))


def check_replay_cleanup(ref, receipt):
    if receipt.get("executionStarted") and not receipt["cleanupVerified"]:
        raise UncertainCleanup(f"Replay cleanup is unverified. Inspect receipt {ref} before resuming.")
