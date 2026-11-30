"""C14/C26: keep the walker's suite in Git and run it on the candidate."""

from pathlib import Path

from seldon.shared import desktop, gitwork
from seldon.shared.processes import UncertainCleanup, execute

SUITE = "checks/walk/"


def checkout(project, candidate, prior):
    """Use the prior suite with the new product tree, keeping the build ID separate."""
    suite = prior.get("suite")
    if not suite or suite == prior["candidate"]:
        return candidate
    if candidate == prior["candidate"]:
        return suite
    scripts = [(path.decode(), mode.decode(), oid.decode())
               for entry in gitwork.tree_entries(project, suite)
               for header, path in [entry.split(b"\t", 1)] for mode, _, oid in [header.split()]
               if path.startswith(SUITE.encode())]
    return gitwork.import_commits(project, candidate, [scripts])[0] if scripts else candidate


def capture(workspace, candidate):
    """Capture only changes in the walker's suite from its disposable checkout."""
    head = gitwork.git(workspace, "rev-parse", "HEAD")
    if not (Path(workspace) / SUITE).is_dir():
        return head
    gitwork.git(workspace, "read-tree", head)
    gitwork.git(workspace, "add", "-A", "--", SUITE)
    tree = gitwork.git(workspace, "write-tree")
    return head if tree == gitwork.git(workspace, "rev-parse", f"{head}^{{tree}}") else gitwork.commit(workspace, tree, candidate)


def saved_script(store, row):
    value = row.get("script")
    return store.read(value)["script"] if isinstance(value, str) and value.startswith("r") and value[1:].isdigit() else value


def script(store, row):
    value = saved_script(store, row)
    return value["name"] if isinstance(value, dict) else value


def run(store, workspace, evidence, rows, last, reason=""):
    scripts = {row["id"]: script(store, row) for row in rows}
    names = list(dict.fromkeys(filter(None, scripts.values())))
    missing = [key for key, name in scripts.items() if not name]
    reason = reason or ("No saved script for " + ", ".join(missing) if missing else "")
    result = {} if reason else execute(["node", "checks/kit/walk.cjs", *names], workspace, timeout=60,
        env=desktop.environment(dict.fromkeys(("TEMP", "TMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))))
    passed = result.get("exitCode") == 0 and result.get("cleanupVerified")
    error = result.get("stderr", b"").decode(errors="replace")
    reason = reason or ("" if passed else error.strip().partition("\n")[0] or "The saved browser checks did not pass.")
    ref = store.record("lead2_replay", {"candidate": last["candidate"], "revision": last["revision"],
        "observations": [row["ref"] for row in rows if "ref" in row], "seconds": result.get("seconds", 0),
        "passed": bool(passed), "reason": reason, "output": result.get("stdout", b"").decode(errors="replace"),
        "error": error})
    if result.get("executionStarted") and not result["cleanupVerified"]:
        raise UncertainCleanup("Replay cleanup could not be verified. Keep the worktree for diagnosis.")
    return ref, reason
