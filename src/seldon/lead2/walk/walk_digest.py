"""C20/C26: a local, read-only digest of recorded walk evidence."""

from collections import Counter
from pathlib import Path
from subprocess import SubprocessError

from seldon.lead2.pages.timing import USAGE, time_and_cost
from seldon.shared import gitwork
from seldon.shared.store import encode
from . import checker_events, checker_execution, replay

DIRECTORY = "walk-digests"
DIGEST = "DIGEST.md"
RECORD = "lead2_walk_digest"


def write(store, walk_ref):
    walk = store.read(walk_ref)
    folder = store.root / DIRECTORY / walk_ref
    try:
        folder.mkdir(parents=True, exist_ok=True)
        executions = {ref: (row, checker_execution.output_receipt(store, row))
                      for ref, _, row in store.records(checker_execution.EXECUTION) if row["target"] == walk["target"]}
        coverage, refusals, failures = _findings(store, walk, executions)
        files = []
        lines = [f"# Walk digest · {walk_ref}", "", f"Build `{walk['candidate']}` · revision {walk['revision']}", ""]
        if (store.root / checker_events.EVENTS).is_file():
            lines += [f"[Tuple event log]({checker_events.EVENTS})", ""]
            files.append(checker_events.EVENTS)
        for title, counts in (("Coverage", coverage), ("Refusals by reason", refusals)):
            lines += [f"## {title}", "", *(f"- {name}: {count}" for name, count in sorted(counts.items()))]
            if not counts:
                lines.append("None recorded.")
            lines.append("")
        lines += _timing(store, executions)
        lines += ["## Failures and gaps", ""]
        links = {}
        for scope, reason, ref in failures:
            if ref in executions and ref not in links:
                links[ref] = _evidence(store, folder, ref, *executions[ref], files)
            lines.append(f"- `{scope}` — {' '.join(reason.split())}" + links.get(ref, ""))
        if not failures:
            lines.append("None recorded.")
        (folder / DIGEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
        store.record(RECORD, {"walk": walk_ref, "files": [DIGEST, *files]})
    except OSError as error:
        store.record("lead2_diagnostic_failure", dict(target=walk["target"], artifact=DIGEST, reason=str(error)))


def _findings(store, walk, executions):
    if not walk.get("checker2"):
        results = {key: store.read(ref) for key, ref in walk["results"].items()}
        failures = []
        for ref in dict.fromkeys([*walk["results"].values(), *walk["notes"]]):
            row = store.read(ref)
            if row.get("outcome") == "works":
                continue
            script = replay.saved_script(store, row)
            file = script["name"] if isinstance(script, dict) else script
            check = {"file": replay.SUITE + file, "suite": walk.get("suite")} if file else {}
            if isinstance(script, dict):
                check["content"] = script["content"]
            output = store.read(row["replay"]) if row.get("replay") else row
            executions[ref] = (check, output)
            failures.append((row.get("story") or ref, row["reason"], ref))
        return Counter(row["outcome"] for row in results.values()), {}, failures

    from .checker_projection import status

    checker = status(store, walk["revision"], walk["candidate"], target=walk["target"])
    coverage = Counter(checker["counts"])
    coverage.update(owner_field=len(checker.get("ownerFieldChecks", {})),
                    planner_not_applicable=len(checker.get("notApplicableLinks", {})))
    reports = checker["receipts"]
    latest = {row["tuple"]: row for row in reports if not row.get("rejected")}
    adverse = {"partial", "blocked", "not_applicable", "replay", "defect"}
    coverage.update(row["disposition"] for key, row in latest.items()
                    if key in checker["tuples"] and row["disposition"] in adverse)
    coverage["unreported"] = len(checker["tuples"].keys() - latest.keys())
    coverage["local_links"] = len(checker["tuples"])
    refused = Counter(row["reason"] for row in reports if row.get("rejected"))
    failures = [(row["tuple"], row["detail"] or row["repro"]["reason"], row["outputRef"])
                for row in reports if row.get("rejected") or row["disposition"] in adverse]
    for ref, (check, output) in executions.items():
        if not output.get("passed"):
            failures.append((check["file"], output.get("reason") or "Execution failed.", ref))
        failures.extend((f"{check['file']} · {label}", item.get("diagnostic") or item["outcome"], ref)
                        for label, item in output.get("assertions", {}).items() if item["outcome"] != "passed")
    return coverage, refused, failures


def _timing(store, executions):
    metrics = [row for _, _, row in store.records("lead2_call_metric")]
    steps = [(row["elapsedSeconds"], f"{row['kind']} · {row['attempt']}") for row in metrics]
    steps.extend((out.get("seconds", 0), f"{check.get('file', 'Saved replay')} · {ref}")
                 for ref, (check, out) in executions.items())
    lines = ["## Slowest recorded steps", ""]
    lines.extend(f"- {label} — {seconds:.2f} s" for seconds, label in sorted(steps, reverse=True)[:5])
    lines += ["", "## Provider time and tokens by phase", ""]
    for phase, row in time_and_cost(store)["phases"].items():
        tokens = " / ".join(f"{row[key]:,}" for key in USAGE)
        lines.append(f"- {phase.replace('_', ' ')} — {row['seconds']:.2f} s, {tokens} fresh / cached / output tokens"
                     + (f" ({row['usageMissing']} calls without usage)" if row["usageMissing"] else ""))
    summaries = Counter(row.get("reasoningSummary", "unrecorded") for row in metrics)
    check_seconds = sum(out.get("seconds", 0) for _, out in executions.values())
    lines.append(f"- Saved check execution — {check_seconds:.2f} s, no provider tokens")
    lines += ["", "Reasoning summary settings: " + ", ".join(f"{key} {n}" for key, n in sorted(summaries.items())), ""]
    return lines


def _evidence(store, folder, ref, check, output, files):
    output_name = f"{ref}-output.json"
    (folder / output_name).write_text(encode(output) + "\n", encoding="utf-8")
    files.append(output_name)
    links = f" · [recorded output]({output_name})"
    file, suite = check.get("file"), check.get("suite")
    if file and (suite or "content" in check):
        try:
            body = (check["content"].encode("utf-8") if "content" in check else
                    gitwork.git(store.root.parent, "show", f"{suite}:{file}", binary=True))
        except (RuntimeError, SubprocessError):
            return links + " · saved test unavailable"
        path = f"{ref}-{Path(file).name}"
        (folder / path).write_bytes(body)
        files.append(path)
        links += f" · [saved test]({path})"
    return links
