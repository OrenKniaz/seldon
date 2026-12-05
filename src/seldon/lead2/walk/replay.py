"""C14/C26: keep the walker's suite in Git and run it on the candidate."""

import json
import re
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

from seldon.shared import desktop, gitwork
from seldon.shared.processes import execute
from seldon.shared.walk_activity import WalkActivity

SUITE = "checks/walk/"
RUNNER = Path(desktop.__file__).with_name("kit") / "walk.cjs"


def stage_kit(workspace):
    """Use the current check transport even with an older product checkout."""
    directory = Path(workspace) / "checks" / "kit"
    if not directory.resolve().is_relative_to(Path(workspace).resolve()):
        raise ValueError("The walk kit must be inside its disposable checkout.")
    directory.mkdir(parents=True, exist_ok=True)
    for source in RUNNER.parent.glob("*.cjs"):
        target = directory / source.name
        if target.is_symlink() or not target.is_file() or target.read_bytes() != source.read_bytes():
            target.unlink(missing_ok=True)
            copyfile(source, target)


def checkout(project, candidate, prior, *, extra=()):
    """Use the prior suite with the new product tree, keeping the build ID separate."""
    suite = prior.get("suite")
    if not suite or not gitwork.has_commit(project, suite):
        return None
    if candidate == prior["candidate"]:
        return suite
    scripts = [(path.decode(), mode.decode(), oid.decode())
               for entry in gitwork.tree_entries(project, suite)
               for header, path in [entry.split(b"\t", 1)] for mode, _, oid in [header.split()]
               if path.startswith(SUITE.encode()) or path.decode() in extra]
    written = {path for path, _, _ in scripts}
    scripts += [(path, "000000", "") for path in gitwork.paths(project, candidate)
                if path.startswith(SUITE) and path not in written]
    return gitwork.import_commits(project, candidate, [scripts])[0] if scripts else candidate


def capture(workspace, candidate):
    """Capture only changes in the walker's suite from its disposable checkout."""
    head = gitwork.git(workspace, "rev-parse", "HEAD")
    if not (Path(workspace) / SUITE).is_dir() and not gitwork.git(workspace, "ls-tree", head, SUITE.rstrip("/")):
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


def assertion_id(name):
    return name.strip().casefold()


def _observations(stderr, frame, names, assertions=None, attempted=None):
    """Separate runner frames from the diagnostic log without interpreting its prose."""
    outcomes, diagnostics = {}, {}

    def take(match):
        try:
            row = json.loads(match[1])
        except ValueError:
            return match[0]
        if not isinstance(row, dict) or not isinstance(row.get("diagnostic"), str):
            return match[0]
        if assertions is not None and isinstance(label := row.get("assertion"), str):
            key = assertion_id(label)
            tags = row.get("tupleIds")
            ids = {tag.strip().lower() for tag in (tags if isinstance(tags, list) else ())
                   if isinstance(tag, str) and tag.strip()}
            if attempted is not None and key:
                attempted.update(ids)
            if key and row.get("outcome") in ("passed", "failed"):
                previous = assertions.setdefault(key, {**row, "assertion": key, "tupleIds": []})
                if previous["outcome"] != row["outcome"]:
                    assertions[key] = dict(assertion=key, outcome="ambiguous",
                                           diagnostic="This assertion recorded conflicting outcomes.")
                else:
                    previous["tupleIds"] = sorted(ids.union(previous["tupleIds"]))
            return b""
        if "script" not in row:
            return match[0]
        name, outcome, diagnostic = row.get("script"), row.get("outcome"), row["diagnostic"]
        if (name not in names and name is not None) or outcome not in ("passed", "failed", "unavailable"):
            return match[0]
        if name is not None:
            outcomes[name] = outcome
        if outcome != "passed":
            diagnostics[name] = diagnostic
        return b""

    error_log = re.sub(rb"\x1e" + frame.encode("ascii") + rb"([^\x1f]*)\x1f", take, stderr)
    failed = [f"{name}: {diagnostics[name]}" for name in names if name in diagnostics]
    return error_log, outcomes, diagnostics, "\n".join(failed) or diagnostics.get(None, "")


def run(store, workspace, evidence, rows, last, *, target=None, unavailable="", checker=False):
    scripts = [(row, script(store, row)) for row in rows]
    names = list(dict.fromkeys(name for _, name in scripts if name))
    reason = unavailable
    result = {}
    frame = uuid4().hex
    if names and not unavailable:
        output_dir = evidence / "replay"
        output_dir.mkdir(exist_ok=True)
        env = dict.fromkeys(("TEMP", "TMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))
        env.update(SELDON_WALK_ACTIVITY=str(output_dir / "activity"), SELDON_WALK_REPLAY_FRAME=frame)
        result = execute(["node", str(RUNNER), *names], workspace, silence_window=60,
                         watch=WalkActivity(env["SELDON_WALK_ACTIVITY"]),
                         env=desktop.environment(env), output_dir=output_dir)
    passed = result.get("exitCode") == 0 and result.get("cleanupVerified")
    output = result.get("stdout", b"").decode(errors="replace")
    assertions = {} if checker else None
    attempted = set() if checker else None
    stderr, outcomes, diagnostics, diagnostic = _observations(result.get("stderr", b""), frame, names,
                                                               assertions, attempted)
    if unavailable:
        outcomes = dict.fromkeys(names, "unavailable")
    error = stderr.decode(errors="replace")
    if result.get("timedOut"):
        reason = "The saved browser checks went quiet before returning a verdict."
    elif result and result.get("exitCode") is None and not result.get("executionStarted"):
        diagnostic = error
    if not passed:
        reason = reason or diagnostic or "The saved browser checks did not pass."
    stall = result.get("walkStall")
    if stall:
        check = stall["check"]
        stories = {story for row, name in scripts if name == check for story in row.get("stories", ())}
        stall = {**stall, "stories": sorted((stories | {stall["story"]}) - {""}),
                 "outcome": "stalled", "verdict": None}
    ref = store.record("lead2_checker_execution" if checker else "lead2_replay", {
        "target": target, "candidate": last["candidate"], "revision": last["revision"],
        "observations": [row["ref"] for row in rows if "ref" in row], "seconds": result.get("seconds", 0),
        "passed": bool(passed), "reason": reason, "output": output, "error": error,
        "cleanupVerified": result.get("cleanupVerified", False),
        "executionStarted": result.get("executionStarted", False),
        "artifacts": sorted(path.relative_to(evidence).as_posix() for path in evidence.glob("*.png")),
        "outcomes": outcomes, "diagnostics": {name: value for name, value in diagnostics.items() if name},
        "checks": {row["ref"]: name for row, name in scripts if "ref" in row},
        **({"assertions": assertions, "attemptedTuples": sorted(attempted)} if checker else {}),
        "evidenceDir": str(evidence), **({"walkStall": stall} if stall else {}),
        **({"processControl": result["processControl"]}
           if result.get("executionStarted") and not result["cleanupVerified"] else {})})
    return ref, reason
