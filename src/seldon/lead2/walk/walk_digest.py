"""C20/C26: a local, read-only digest of recorded walk evidence."""

from collections import Counter
from pathlib import Path
from subprocess import SubprocessError

from seldon.lead2.pages.timing import USAGE, time_and_cost
from seldon.shared import gitwork, rule_hits
from seldon.shared.store import encode
from . import checker_execution, hunt_replay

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
        statuses, failures = _findings(store, walk)
        for ref, _, row in store.records(hunt_replay.RECORD):
            if row["target"] == walk["target"]:
                executions[ref] = ({"file": f"Hunt replay {row['finding']}"}, row)
                statuses[row["outcome"]] += 1
                if row["outcome"] != "passed":
                    failures.append((row["finding"], store.read(row["finding"])["reason"], ref))
        files = []
        lines = [f"# Walk digest · {walk_ref}", "", f"Build `{walk['candidate']}` · revision {walk['revision']}", ""]
        lines += ["## Check status", "", *(f"- {name}: {count}" for name, count in sorted(statuses.items())), ""]
        lines += _timing(store, executions)
        lines += ["## Failures and gaps", ""]
        links = {}
        for scope, reason, ref in failures:
            if ref in executions and ref not in links:
                links[ref] = _evidence(store, folder, ref, *executions[ref], files)
            lines.append(f"- `{scope}` — {' '.join(reason.split())}" + links.get(ref, ""))
        if not failures:
            lines.append("None recorded.")
        lines.extend(rule_hits.section(store, heading="##"))
        (folder / DIGEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
        store.record(RECORD, {"walk": walk_ref, "files": [DIGEST, *files]})
    except OSError as error:
        store.record("lead2_diagnostic_failure", dict(target=walk["target"], artifact=DIGEST, reason=str(error)))


def _findings(store, walk):
    proof = store.read(walk["leanQA"])
    rows = proof["required"]
    return (Counter(row["status"] for row in rows.values()),
            [(key, row["diagnostic"] or row["reason"], row["receipt"])
             for key, row in rows.items() if row["status"] != "proven"])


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
