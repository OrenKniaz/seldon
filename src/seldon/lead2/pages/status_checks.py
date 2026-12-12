"""C9/C20/C26: join recorded checks to stories, frames and candidate files."""

import re
from subprocess import SubprocessError
from urllib.parse import quote, unquote

from seldon.shared import gitwork
from seldon.lead2.walk.check_results import required_checks, same_walk
from seldon.lead2.walk.checker_execution import EXECUTION, assertion_result, output_receipt
from seldon.lead2.walk.observations import evidence_rows
from seldon.lead2.walk.owner_guide import owner_text

HTTP = re.compile(r'"([A-Z]+) (/[^ ]*) HTTP/[0-9.]+" (\d{3})\b')


def requests(output):
    # Standard HTTP access-log request/status fields. An exact tracked path can
    # identify a served file. An API route alone cannot identify its implementation.
    return list(dict.fromkeys(HTTP.findall(output.get("error", ""))))


def served_files(paths, observed):
    return sorted({path for method, url, status in observed
                   if method == "GET" and status == "200"
                   and (path := unquote(url.partition("?")[0]).removeprefix("/")) in paths
                   and not any(part.startswith(".") for part in path.split("/"))})


def project(store, run, history, notes, delivery):
    checks = notes.get("requiredPromises", {}) if notes else required_checks(store, run)
    stamp = run["candidate"], run["revision"]
    frames = [row for row in evidence_rows(store, run)
              if row.get("artifact") and (row["candidate"], row["revision"]) == stamp]
    mapped = {row["promise"]: row for row in delivery["code_map"]}
    paths = candidate_paths(store, run["candidate"]) if checks else set()
    chain = {walk["ref"]: walk for walk in history}
    executions = {ref: row for ref, _, row in store.records(EXECUTION)}
    repairs = {}
    target = store.read(run["target"])
    while target.get("prior") in chain:
        walked = chain[target["prior"]]
        items = target.get("items", {})
        repaired = items.keys() | {promise for ref in items.values() for promise in store.read(ref).get("promises", ())}
        for promise, row in required_checks(store, walked).items():
            if row["status"] == "failed" and promise in repaired:
                repairs.setdefault(promise, (walked, row))
        target = store.read(walked["target"])

    result = {}
    for promise, row in checks.items():
        entry = mapped.get(promise, {})
        ref = row["receipt"]
        execution = executions.get(ref)
        observed = requests(output_receipt(store, execution)) if execution else []
        modules = [{"path": path, "source": "Builder code map"} for path in entry.get("modules", ())]
        steps = row["scenarios"].values()
        modules.extend({"path": path, "source": "Walker · " + step["receipt"]}
                       for step in steps for path in step.get("modules", ()))
        if not modules:
            modules = [{"path": path, "source": "Served file recorded by this check",
                        "url": f"walk-check/{ref}/file/{quote(path)}"}
                       for path in served_files(paths, observed)]
        repair = None
        if row["status"] == "passed" and promise in repairs:
            earlier_walk, earlier = repairs[promise]
            original = executions.get(earlier["receipt"], {})
            attempts = [key for key, value in executions.items()
                        if same_walk(value, earlier_walk) and value["file"] == original.get("file")
                        and value.get("blob") == original.get("blob")
                        and assertion_result(output_receipt(store, value), "result").get("outcome") == "failed"]
            repair = {"candidate": earlier_walk["candidate"], "check": earlier["receipt"],
                      "attempts": attempts, "reason": earlier["reason"]}
        result[promise] = {**row, "reason": owner_text(row["reason"], store.cursor().scratch),
                           "modules": list({m["path"]: m for m in modules}.values()),
                           "tests": sorted({path for step in steps for path in step.get("tests", ())}),
                           "requests": observed, "repair": repair,
                           "frames": [{"artifact": frame["artifact"], "candidate": frame["candidate"],
                                       "ref": frame["ref"], "stories": frame["stories"]}
                                      for frame in frames if promise in frame.get("promises", ())]}
    return result


def story_status(ref, story, checks, rows):
    steps = [step for promise in story["promises"]
             for step in checks.get(promise, {}).get("scenarios", {}).values() if step.get("story") == ref]
    walked = any(step["receipt"] for step in steps) or any(
        row.get("story") and row.get("outcome") in ("works", "broken") for row in rows)
    if any(step["status"] == "failing witness" for step in steps) or any(
            row.get("wrong_or_lost_result") or row.get("outcome") == "broken" for row in rows):
        return "Issue found", walked
    if not walked:
        return "Unexercised", False
    if any(step["status"] != "proven" for step in steps) or (
            steps and set(story["promises"]) != {step["promise"] for step in steps}):
        return "Partially walked", True
    return "Walked", True


def candidate_paths(store, candidate):
    try:
        return set(gitwork.paths(store.project, candidate))
    except (OSError, RuntimeError, SubprocessError):
        return set()
