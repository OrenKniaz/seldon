"""C9/R15: let the active builder or QA turn mark known work IDs."""

import argparse
import os
import shlex
import sys
from pathlib import Path
from uuid import uuid4

from seldon.shared import rule_hits
from seldon.shared.store import Store

RECORD = "lead2_work_mark"


def attach(store, question, revision, ids):
    cursor = store.cursor()
    question["execution"]["markTool"] = dict(
        project=str(store.root.parent), revision=revision, ids=sorted(ids), turn=uuid4().hex,
        candidate=cursor.candidate, state=cursor.state)


def fields(store, revision):
    return {row["id"]: {"check": row["observable"], "why": row["procedure"]}
            for _, _, row in store.records(RECORD) if row["revision"] == revision and row["status"] == "env"}


def launcher(folder, scope):
    script = folder / "mark.py"
    source = str(Path(__file__).resolve().parents[3])
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {source!r})\n"
        "from seldon.lead2.common.work_marks import main\n"
        f"main({scope!r})\n", encoding="utf-8")
    return [sys.executable, "-B", str(script)]


def prompt(folder, scope):
    argv = launcher(folder, scope)
    command = ("& " + " ".join("'" + part.replace("'", "''") + "'" for part in argv)
               if os.name == "nt" else shlex.join(argv))
    return (f"\n\nOptional ID trace: {command} ID done\n"
            f"For a check that needs unavailable access: {command} ID env "
            '--missing "what is missing" --enable "what the owner can enable" '
            '--observable "what to verify" --check "command to run"')


def main(scope):
    parser = argparse.ArgumentParser(description="Mark a known ID for this Seldon turn")
    parser.add_argument("id", choices=scope["ids"])
    parser.add_argument("status", choices=("done", "env"))
    parser.add_argument("--missing", default="")
    parser.add_argument("--enable", default="")
    parser.add_argument("--observable", default="")
    parser.add_argument("--check", default="")
    args = parser.parse_args()
    if args.status == "env" and not args.missing.strip():
        parser.error("Describe the missing access with --missing.")
    store = Store(Path(scope["project"]))
    try:
        with store.transaction():
            cursor = store.cursor()
            attempt, _, current = store.records("attempt")[-1]
            recorded = store.read(current["question"])["execution"].get("markTool")
            closed = any(row["attempt"] == attempt for kind in ("attempt_end", "provider_failure")
                         for _, _, row in store.records(kind))
            if (scope != recorded or closed or cursor.decision
                    or (cursor.state, cursor.candidate) != (scope["state"], scope["candidate"])):
                parser.error("Use the command supplied to the current worker turn.")
            if args.id in fields(store, scope["revision"]):
                return
            procedure = " ".join(filter(None, (args.missing, args.enable, args.check)))
            ref = store.record(RECORD, dict(id=args.id, status=args.status, attempt=attempt,
                revision=scope["revision"], candidate=scope["candidate"],
                observable=args.observable or args.id, procedure=procedure))
            if args.status == "env":
                rule_hits.hit(store, "environment-prerequisite", args.id, 1, "owner-field-check", ref)
    finally:
        store.close()
