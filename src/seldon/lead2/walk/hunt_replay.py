"""C14/C26: capture an ordinary replay command and execute it on clean candidates."""

from pathlib import Path
from subprocess import TimeoutExpired
from uuid import uuid4

from seldon.shared import desktop, gitwork, rule_hits
from seldon.shared.processes import execute
from . import stalls

RECORD = "lead2_hunt_replay"


def view_commit(project, candidate, delivery):
    # The suite manifest includes runtime dependencies. The trace names the tests themselves.
    tests = {path for row in delivery.get("code_map", ()) for path in row.get("tests", ())}
    removed = [(path, "000000", "") for path in gitwork.paths(project, candidate) if path in tests]
    return gitwork.import_commits(project, candidate, [removed])[0] if removed else candidate


def save(work, view, claim):
    workspace = Path(work["workspace"]).resolve()
    base = set(gitwork.tree_entries(workspace, view()))
    files, unavailable = [], []
    for name in dict.fromkeys(path.strip().replace("\\", "/").removeprefix("./") for path in claim["files"]):
        try:
            name = gitwork.safe_path(name)
            path = workspace / name
            if (any(part.casefold().startswith(".env") for part in path.relative_to(workspace).parts)
                    or path.resolve() != path or not path.is_file()):
                raise ValueError(f"Cannot capture declared file {name!r}")
            mode = "100755" if path.stat().st_mode & 0o111 else "100644"
            blob = gitwork.git(workspace, "hash-object", "-w", "--stdin", data=path.read_bytes())
        except (ValueError, OSError, RuntimeError, TimeoutExpired) as error:
            unavailable.append(str(error))
            continue
        if f"{mode} blob {blob}\t{name}".encode() not in base:
            files.append((name, mode, blob))
    return dict(executable=claim["executable"], arguments=claim["arguments"], files=files, unavailable=unavailable)


def run(store, work, view, finding, command):
    for ref, _, row in reversed(store.records(RECORD)):
        if (row["target"], row["finding"]) == (work["target"], finding):
            stalls.check_replay_cleanup(ref, row)
            return dict(ref=ref, **row)
    stamp = {key: work[key] for key in ("target", "candidate", "revision")}
    project = store.root.parent
    evidence = Path(work["evidence"]) / uuid4().hex
    command = command or {}
    result, diagnostics, workspace = {}, list(command.get("unavailable", ())), None
    timed_out = False
    try:
        if executable := command.get("executable"):
            base, files = view(), command.get("files")
            suite = gitwork.import_commits(project, base, [files])[0] if files else base
            gitwork.git(project, "update-ref", "refs/seldon/hunt/" + suite, suite)
            evidence.mkdir(parents=True)
            workspace = gitwork.admit(project, store.cursor().scratch, suite)
            env = dict.fromkeys(("TMP", "TEMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))
            result = execute([executable, *command.get("arguments", ())], workspace, timeout=rule_hits.REPLAY_SECONDS,
                             silence_window=180, env=desktop.environment(env), output_dir=evidence)
        else:
            diagnostics.append("No replay executable was saved.")
    except (OSError, RuntimeError, TimeoutExpired) as error:
        timed_out = isinstance(error, TimeoutExpired)
        diagnostics.append(f"Replay setup failed: {error}")
    clean = result.get("cleanupVerified", False)
    started = result.get("executionStarted", False)
    code = result.get("exitCode")
    verdict = {0: "passed", 1: "failed"}.get(code, "unexercised") if clean and not result.get("timedOut") else "unexercised"
    if verdict == "unexercised":
        observed = "no exit code" if code is None else f"exit code {code}"
        diagnostics.insert(0, rule_hits.replay_reason(result) or
                           f"Expected a check verdict, got {observed}. Inspect the setup and rerun the check.")
    row = dict(**stamp, finding=finding, outcome=verdict, exitCode=code,
               executionStarted=started, cleanupVerified=clean, seconds=result.get("seconds", 0),
               evidenceDir=str(evidence), stdout=result.get("stdout", b"").decode(errors="replace"),
               stderr="\n".join([*diagnostics, result.get("stderr", b"").decode(errors="replace")]),
               **({"processControl": result["processControl"]} if started and not clean else {}))
    with store.transaction():
        ref = rule_hits.replay_result(store, RECORD, row, result, finding, setup_timed_out=timed_out)
        if command.get("unavailable"):
            rule_hits.hit(store, "hunt-fixture-unavailable", finding, len(command["unavailable"]),
                          f"replay-{verdict}", ref)
    stalls.dispose(store, workspace, ref, row)
    stalls.check_replay_cleanup(ref, row)
    return dict(ref=ref, **row)
