"""Dispose of replay worktrees after the owned processes have stopped."""

from seldon.shared import gitwork
from seldon.shared.processes import UncertainCleanup


def dispose(store, workspace, ref, receipt=None):
    if workspace and (not receipt or not receipt.get("executionStarted") or receipt["cleanupVerified"]):
        if not gitwork.remove_worktree(store.project, workspace):
            store.record("lead2_worktree_cleanup",
                         dict(receipt=ref, workspace=workspace, cleanupVerified=False))


def check_replay_cleanup(ref, receipt):
    if receipt.get("executionStarted") and not receipt["cleanupVerified"]:
        raise UncertainCleanup(f"Replay cleanup is unverified. Inspect receipt {ref} before resuming.")
