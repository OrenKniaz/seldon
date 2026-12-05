"""C14/C18/C26: capture independent suites and execute them on clean candidates."""

import re
from pathlib import Path
from shutil import copyfile
from time import time
from uuid import uuid4

from seldon.shared import gitwork
from . import checker_events, replay, stalls

EXECUTION = "lead2_checker_output"
HELPER = "checks/kit/checker-assert.cjs"
SOURCE = Path(__file__).with_name("checker-assert.cjs")


def filename(path):
    value = path.strip().replace("\\", "/").removeprefix("./").removeprefix(replay.SUITE)
    return value if re.fullmatch(r"[\w-]+\.cjs", value, re.ASCII) else ""


def stage(workspace):
    replay.stage_kit(workspace)
    helper = Path(workspace) / HELPER
    if helper.is_symlink():
        helper.unlink()
    if not helper.is_file() or helper.read_bytes() != SOURCE.read_bytes():
        copyfile(SOURCE, helper)


def capture(workspace, candidate, name):
    path = Path(workspace) / replay.SUITE / name
    if not name or not path.is_file() or path.resolve() != path.absolute():
        raise ValueError("Save a regular .cjs test file in checks/walk and give its filename.")
    suite = replay.capture(workspace, candidate)
    blob = gitwork.git(workspace, "hash-object", "-w", "--stdin", data=SOURCE.read_bytes())
    return gitwork.import_commits(workspace, suite, [[(HELPER, "100644", blob)]])[0]


def execute(store, attempt, session, suite, base, name, *, earlier=None, expectations=None):
    stamp = {key: session[key] for key in ("candidate", "revision", "target")}
    stamp["expectations"] = expectations or {}
    project = store.root.parent
    candidate = stamp["candidate"]
    file = replay.SUITE + name
    evidence = Path(session["evidence"]) / ("check-" + uuid4().hex)
    overlay = replay.checkout(project, candidate, dict(candidate=base, suite=suite), extra=(HELPER,))
    evidence.mkdir(parents=True)
    if not overlay or file not in gitwork.paths(project, overlay):
        return store.record(EXECUTION, dict(**stamp, attempt=attempt, suite=suite, file=file,
                                            earlier=earlier,
                                            reason="The saved test file is unavailable."))
    gitwork.git(project, "update-ref", "refs/seldon/checker/" + overlay, overlay)
    with store.transaction():
        workspace = gitwork.admit(project, store.cursor().scratch, overlay)
    clean = True
    try:
        stage(workspace)
        started = time()
        output, _ = replay.run(store, workspace, evidence, [{"script": name}], stamp,
                               target=stamp["target"], checker=True)
        receipt = store.read(output)
        clean = not receipt["executionStarted"] or receipt["cleanupVerified"]
        blob = gitwork.git(project, "rev-parse", f"{overlay}:{file}")
        with store.transaction():
            ref = store.record(EXECUTION, dict(**stamp, attempt=attempt, suite=overlay, file=file, output=output,
                                               blob=blob, earlier=earlier))
            checker_events.emit(store, stamp["target"], attempt, "attempted", receipt["attemptedTuples"],
                                at=started, test_file=file, output_ref=ref)
            for assertion, row in receipt["assertions"].items():
                checker_events.emit(store, stamp["target"], attempt, "assertion", row.get("tupleIds", ()),
                                    test_file=file, output_ref=ref, assertion=assertion, outcome=row["outcome"])
        stalls.check_replay_cleanup(output, receipt)
        return ref
    finally:
        if clean:
            with store.transaction():
                gitwork.git(project, "worktree", "remove", "--force", workspace)


def output_receipt(store, execution):
    return store.read(execution["output"]) if execution.get("output") else execution


def assertion_result(output, assertion):
    return output.get("assertions", {}).get(replay.assertion_id(assertion), {}) if output.get("cleanupVerified") else {}


def bundle(store, execution, assertion, description):
    output = output_receipt(store, execution)
    name = execution.get("file", "").removeprefix(replay.SUITE)
    result = output.get("assertions", {}).get(replay.assertion_id(assertion), {})
    return {
        **description, "candidate": execution.get("candidate"), "suite": execution.get("suite"),
        "file": execution.get("file"), "blob": execution.get("blob"),
        "checkoutCommand": (f"git worktree add --detach <disposable-directory> {execution['suite']}"
                            if execution.get("suite") else ""),
        "command": f"node checks/kit/walk.cjs {name}" if name else "",
        "assertion": assertion, "assertionOutput": result, "stdout": output.get("output", ""),
        "stderr": output.get("error", ""), "artifacts": output.get("artifacts", []),
        "evidenceDir": output.get("evidenceDir"),
    }
