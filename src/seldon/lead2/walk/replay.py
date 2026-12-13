"""C14/C26: keep the walker's suite in Git and run it on the candidate."""

import json
import re
from pathlib import Path
from uuid import uuid4

from seldon.shared import desktop, rule_hits
from seldon.shared.processes import execute
from seldon.shared.walk_activity import WalkActivity

RUNNER = Path(desktop.__file__).with_name("kit") / "walk.cjs"


def saved_script(store, row):
    value = row.get("script")
    return store.read(value)["script"] if isinstance(value, str) and value.startswith("r") and value[1:].isdigit() else value


def script(store, row):
    value = saved_script(store, row)
    return value["name"] if isinstance(value, dict) else value


def _observations(stderr, frame, names):
    """Separate runner frames from the diagnostic log without interpreting its prose."""
    outcomes, diagnostics = {}, {}

    def take(match):
        try:
            row = json.loads(match[1])
        except ValueError:
            return match[0]
        if not isinstance(row, dict) or not isinstance(row.get("diagnostic"), str):
            return match[0]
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


def run(store, workspace, evidence, rows, last, *, target=None, unavailable=""):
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
        result = execute([desktop.NODE, str(RUNNER), *names], workspace, timeout=rule_hits.REPLAY_SECONDS, silence_window=60,
                         watch=WalkActivity(env["SELDON_WALK_ACTIVITY"]),
                         env=desktop.environment(env), output_dir=output_dir)
    passed = result.get("exitCode") == 0 and result.get("cleanupVerified")
    output = result.get("stdout", b"").decode(errors="replace")
    stderr, outcomes, diagnostics, diagnostic = _observations(result.get("stderr", b""), frame, names)
    if unavailable:
        outcomes = dict.fromkeys(names, "unavailable")
    error = stderr.decode(errors="replace")
    if not passed:
        reason = reason or rule_hits.replay_reason(result) or diagnostic or error or "The saved checks did not pass."
    stall = result.get("walkStall")
    if stall:
        check = stall["check"]
        stories = {story for row, name in scripts if name == check for story in row.get("stories", ())}
        stall = {**stall, "stories": sorted((stories | {stall["story"]}) - {""}),
                 "outcome": "stalled", "verdict": None}
    row = {
        "target": target, "candidate": last["candidate"], "revision": last["revision"],
        "observations": [row["ref"] for row in rows if "ref" in row], "seconds": result.get("seconds", 0),
        "passed": bool(passed), "reason": reason, "output": output, "error": error,
        "cleanupVerified": result.get("cleanupVerified", False),
        "executionStarted": result.get("executionStarted", False),
        "artifacts": sorted(path.relative_to(evidence).as_posix() for path in evidence.glob("*.png")),
        "outcomes": outcomes, "diagnostics": {name: value for name, value in diagnostics.items() if name},
        "checks": {row["ref"]: name for row, name in scripts if "ref" in row},
        "evidenceDir": str(evidence), **({"walkStall": stall} if stall else {}),
        **({"processControl": result["processControl"]}
           if result.get("executionStarted") and not result["cleanupVerified"] else {})}
    ref = rule_hits.replay_result(store, "lead2_replay", row, result, (stall or {}).get("check") or target)
    return ref, reason
