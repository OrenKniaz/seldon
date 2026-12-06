"""C14/C26: capture an ordinary replay command and execute it on clean candidates."""

from pathlib import Path
from uuid import uuid4

from seldon.shared import desktop, gitwork
from seldon.shared.processes import execute
from . import stalls

RECORD = "lead2_hunt_replay"


def save(store, work, claim):
    workspace = Path(work["workspace"]).resolve()
    product = set(gitwork.paths(workspace, work["candidate"]))
    files = []
    for name in dict.fromkeys(claim["files"]):
        name = name.strip().replace("\\", "/").removeprefix("./")
        try:
            name = gitwork.safe_path(name)
        except ValueError:
            return None
        if any(part.casefold().startswith(".env") for part in Path(name).parts):
            return None
        if name in product:
            continue
        path = workspace / name
        if (not path.resolve().is_relative_to(workspace) or path.resolve() != path.absolute()
                or not path.is_file()):
            return None
        path = path.relative_to(workspace).as_posix()
        blob = gitwork.git(workspace, "hash-object", "-w", "--stdin", data=(workspace / path).read_bytes())
        mode = "100755" if (workspace / path).stat().st_mode & 0o111 else "100644"
        files.append((path, mode, blob))
    return dict(executable=claim["executable"], arguments=claim["arguments"], files=files)


def run(store, work, finding, command):
    for ref, _, row in reversed(store.records(RECORD)):
        if (row["target"], row["finding"]) == (work["target"], finding):
            stalls.check_replay_cleanup(ref, row)
            return dict(ref=ref, **row)
    stamp = {key: work[key] for key in ("target", "candidate", "revision")}
    project = store.root.parent
    evidence = Path(work["evidence"]) / uuid4().hex
    result = {}
    if command and command["executable"]:
        candidate = stamp["candidate"]
        files = command["files"]
        if not set(gitwork.paths(project, candidate)).intersection(path for path, _, _ in files):
            suite = gitwork.import_commits(project, candidate, [files])[0] if files else candidate
            gitwork.git(project, "update-ref", "refs/seldon/hunt/" + suite, suite)
            workspace = gitwork.admit(project, store.cursor().scratch, suite)
            evidence.mkdir(parents=True)
            try:
                env = dict.fromkeys(("TMP", "TEMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))
                result = execute([command["executable"], *command["arguments"]], workspace, timeout=None,
                                 silence_window=180, env=desktop.environment(env), output_dir=evidence)
            finally:
                if not result.get("executionStarted") or result.get("cleanupVerified"):
                    gitwork.git(project, "worktree", "remove", "--force", workspace)
    clean = result.get("cleanupVerified", False)
    started = result.get("executionStarted", False)
    code = result.get("exitCode")
    verdict = {0: "passed", 1: "failed"}.get(code, "unexercised") if clean and not result.get("timedOut") else "unexercised"
    row = dict(**stamp, finding=finding, outcome=verdict, exitCode=code,
               executionStarted=started, cleanupVerified=clean, seconds=result.get("seconds", 0),
               evidenceDir=str(evidence), stdout=result.get("stdout", b"").decode(errors="replace"),
               stderr=result.get("stderr", b"").decode(errors="replace"),
               **({"processControl": result["processControl"]} if started and not clean else {}))
    ref = store.record(RECORD, row)
    stalls.check_replay_cleanup(ref, row)
    return dict(ref=ref, **row)
