"""C14/C26: replay the builder's declared suite without borrowing independence."""

import json
import re
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from seldon.shared import desktop, gitwork, rule_hits
from seldon.shared.processes import execute
from . import stalls

RECORD = "lead2_builder_proof"
LABEL = "builder test, not independent"
READ_CASE = ("Read SELDON_CROSSING_FILE as bytes. Print only their SHA-256 hex digest on the first "
             "stdout line, then parse and exercise the input and expected result from those same bytes.")


def replay(store, delivery, last):
    candidate = last["candidate"]
    for ref, _, row in reversed(store.records(RECORD)):
        if (row["delivery"] == delivery and row.get("item") == last.get("item")
                and row.get("crossing") == last.get("crossing")
                and ("crossing" not in row or "readSha256" in row)
                and row["candidate"] == candidate and row["revision"] == last["revision"]):
            stalls.check_replay_cleanup(ref, row)
            return dict(id=ref, **row)
    project = store.project
    argv = last.get("builder_test", [])
    evidence = Path(store.cursor().scratch) / "builder-proof" / uuid4().hex
    output, workspace = {}, None
    if argv:
        evidence.mkdir(parents=True)
        workspace = gitwork.admit(project, store.cursor().scratch, candidate)
        temporary = dict.fromkeys(("TMP", "TEMP", "TMPDIR", "SELDON_EVIDENCE_DIR"), str(evidence))
        if last.get("checking") and last.get("runtime"):
            temporary["SELDON_RUNTIME_DIR"] = last["runtime"]
            if last["prepared"]:
                temporary["SELDON_PREPARED_DIR"] = last["prepared"]
        if "crossing" in last:
            example = evidence / "crossing.json"
            # A fresh file-only nonce prevents an echo of the WORK brief or an earlier replay.
            data = json.dumps(dict(last["crossing"], nonce=uuid4().hex)).encode()
            example.write_bytes(data)
            temporary["SELDON_CROSSING_FILE"] = str(example)
        output = execute(argv, workspace, timeout=rule_hits.REPLAY_SECONDS, silence_window=180,
                         env=desktop.environment(temporary), output_dir=evidence)
    started, clean = output.get("executionStarted", False), output.get("cleanupVerified", False)
    exit_code = output.get("exitCode")
    status = ("proven" if exit_code == 0 else "failed") if clean and exit_code is not None else "unexercised"
    row = dict(delivery=delivery, candidate=candidate, revision=last["revision"], argv=argv,
               label=LABEL, status=status, exitCode=exit_code, executionStarted=started,
               cleanupVerified=clean, evidenceDir=str(evidence) if argv else None,
               **({"processControl": output["processControl"]} if started and not clean else {}))
    if "item" in last:
        row["item"] = last["item"]
    if status == "unexercised":
        row["reason"] = rule_hits.replay_reason(output) or (
            "The saved command did not start. Check the executable and rerun it." if argv else
            "No suite command was saved. Supply a command that runs the checks on a fresh checkout.")
    if "crossing" in last:
        expected = sha256(data).hexdigest() if argv else None
        line = output.get("stdout", b"").partition(b"\n")[0].strip().lower()
        read = line.decode() if re.fullmatch(rb"[0-9a-f]{64}", line) else None
        row.update(crossing=last["crossing"], inputSha256=expected, readSha256=read)
        if not read or read != expected:
            detail = row.get("reason") or f"Expected input SHA-256 {expected}, got {read or 'no digest'}."
            row.update(status="unexercised", reason=f"{detail} {READ_CASE}")
    if "item" in last and argv and row["status"] != "proven":
        got = f"exit {exit_code}" if exit_code is not None else "no exit code"
        detail = f"Replay {json.dumps(argv, ensure_ascii=False)} expected exit 0, got {got}."
        tail = (output["stderr"] or output["stdout"]).decode(errors="replace").splitlines()[-6:]
        row["reason"] = "\n".join(filter(None, [detail, row.get("reason"), *tail]))
    ref = rule_hits.replay_result(store, RECORD, row, output, last.get("item", delivery))
    stalls.dispose(store, workspace, ref, row)
    stalls.check_replay_cleanup(ref, row)
    return dict(id=ref, **row)
