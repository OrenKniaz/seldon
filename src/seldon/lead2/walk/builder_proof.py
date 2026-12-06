"""C14/C26: replay the builder's declared suite without borrowing independence."""

from pathlib import Path
from uuid import uuid4

from seldon.shared import desktop, gitwork
from seldon.shared.processes import execute
from . import stalls

RECORD = "lead2_builder_proof"
LABEL = "builder test, not independent"


def replay(store, delivery, last):
    candidate = last["candidate"]
    for ref, _, row in reversed(store.records(RECORD)):
        if row["delivery"] == delivery:
            stalls.check_replay_cleanup(ref, row)
            return dict(id=ref, **row)
    project = store.root.parent
    argv = last.get("builder_test", [])
    evidence = Path(store.cursor().scratch) / "builder-proof" / uuid4().hex
    output = {}
    if argv:
        evidence.mkdir(parents=True)
        workspace = gitwork.admit(project, store.cursor().scratch, candidate)
        try:
            temporary = dict.fromkeys(("TMP", "TEMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))
            output = execute(argv, workspace, timeout=None, silence_window=180,
                             env=desktop.environment(temporary), output_dir=evidence)
        finally:
            if not output or not output.get("executionStarted") or output.get("cleanupVerified"):
                gitwork.git(project, "worktree", "remove", "--force", workspace)
    started, clean = output.get("executionStarted", False), output.get("cleanupVerified", False)
    exit_code = output.get("exitCode")
    status = ("proven" if exit_code == 0 else "failed") if clean and exit_code is not None else "unexercised"
    row = dict(delivery=delivery, candidate=candidate, revision=last["revision"], argv=argv,
               label=LABEL, status=status, exitCode=exit_code, executionStarted=started,
               cleanupVerified=clean, evidenceDir=str(evidence) if argv else None,
               **({"processControl": output["processControl"]} if started and not clean else {}))
    if "item" in last:
        row["item"] = last["item"]
    ref = store.record(RECORD, row)
    stalls.check_replay_cleanup(ref, row)
    return dict(id=ref, **row)
