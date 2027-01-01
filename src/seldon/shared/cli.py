"""Command-line entry points for the Seldon front door."""

import argparse
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

from .frontdoor import (Refusal, display, drive, models_run, opened, relay_answer, resume_run, running, save_note,
                        server, start_run, state)
from .handoff import Handoff
from .states import TERMINAL


def wait(run, timeout):
    """An idle controller between turns is not a pause."""
    from seldon.lead2.pages.status_page import links

    deadline = None if timeout is None else time.monotonic() + timeout
    previous = None
    processing = set()
    with opened(run, readonly=True) as store:
        if store.cursor() is None:
            raise Refusal("No run in this store")
        while True:
            version = store.db.execute("PRAGMA data_version").fetchone()
            # Process exit releases the OS lease without necessarily committing anything.
            if version != previous or not running(store):
                previous = version
                progress = state(run)
                if progress["state"] in TERMINAL:
                    code, message = 1, "finished " + progress["status"]
                    break
                request = progress["waitingFor"] or next(iter(progress["pendingRequests"]), None)
                if request:
                    title = request["ask"].get("delta", "")
                    message = f"needs-owner {request['request']} {request['gate']} {title}"
                    code = 0
                    break
                queued = set(progress.get("processing", ()))
                if processing - queued:
                    code, message = 0, "reply processed " + " ".join(sorted(processing - queued))
                    break
                processing = queued
                if progress["status"] == "PAUSED" and not progress.get("betweenTurns"):
                    if store.db.execute("PRAGMA data_version").fetchone() != version:
                        continue  # Read the final commit before reporting a pause.
                    reason = "Reply queued. Use resume without resending." if processing else progress["reason"]
                    code, message = 0, "needs-owner paused " + reason
                    break
            remaining = 1 if deadline is None else deadline - time.monotonic()
            if remaining <= 0:
                code, message = 3, "timeout still running"
                break
            time.sleep(min(1, remaining))
    page = links(Path(run).resolve())
    if sys.platform == "win32":
        sys.stdout.reconfigure(errors="replace")
    print(" ".join(message.split())[:160], page.get("statusPage") or page["statusError"])
    return code


def cli_answer(run, choice, request):
    waiting = state(run).get("waitingFor")
    if request and request != (waiting or {}).get("request"):
        from . import owner_cards

        with opened(run, readonly=True) as store:
            if owner_cards.loop_offer(store, request):
                waiting = owner_cards.read_offer(store, request) | {"request": request}
    if not waiting:
        if not request:
            return save_note(run, choice)
        raise Refusal("No request is waiting; use state")
    current = waiting["request"]
    request = request or current
    if request != current:
        raise Refusal(f"Request {request} has changed. Read state before answering.")
    groups = waiting["ask"].get("groups", ())
    words, selections = choice, None
    if groups:
        picks = []
        for token in choice.split():
            group, sep, option = token.partition("=")
            if not sep:
                group, option = "", token
            matches = [item["id"] for item in groups if (not group or item["id"] == group)
                       and any(row["id"] == option and option != "other" for row in item["options"])]
            if len(matches) != 1:
                break
            picks.append({"groupId": matches[0], "optionId": option})
        else:
            if picks:
                words, selections = None, picks
    return relay_answer(run, request, words, uuid.uuid4().hex if groups else None, selections)


def main():
    parser = argparse.ArgumentParser(
        description="Seldon front door",
        epilog="Walk kit ready. Bundled Playwright and Node use your installed Edge or Chrome headlessly.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mcp", help="serve chat tools over stdio")
    commands.add_parser("status", help="show run state").add_argument("run")
    commands.add_parser("spec-preview", help="print approved Markdown pages without writing").add_argument("run")
    commands.add_parser("resume").add_argument("run")
    commands.add_parser("state", help="show run state and its read-only status page").add_argument("run")
    watch = commands.add_parser(
        "wait", help="wait for the owner or completion",
        description="Run in the background. On exit call state and show the owner the card or status. "
                    "Exit 0 needs owner, 1 finished, 2 error, 3 timeout.",
    )
    watch.add_argument("run", help="run folder")
    watch.add_argument("--timeout", type=int, metavar="N", help="seconds, default unlimited, 0 checks once")
    start = commands.add_parser("start")
    start.add_argument("dream", nargs="?", default="", help="Dream, or optional direction for an existing project")
    start.add_argument("--folder", required=True)
    start.add_argument("--handoff", type=Path, help=(
        'Instead of a bare dream, give a UTF-8 JSON file with dream (chat summary), quotes (exact owner '
        'passages) and optional sources [{"path":"local copy","why":"one line","url":"public link if any"}]. '
        'Use a path relative to this file, an absolute path or just a URL. Exclude secrets.'))
    start.add_argument("--existing", action="store_true",
                       help="Use the existing Git tree. Build captures nonignored changes on its current branch.")
    answer = commands.add_parser("answer")
    answer.add_argument("run")
    answer.add_argument("choice")
    answer.add_argument("--request")
    note = commands.add_parser("note", help="save a note without answering a decision")
    note.add_argument("run")
    note.add_argument("words")
    note.add_argument("--now", action="store_true")
    models = commands.add_parser("models", help="view or change the role setup")
    models.add_argument("run")
    models.add_argument("--set", type=json.loads, dest="choices")
    commands.add_parser("drive").add_argument("run")
    check = commands.add_parser("check-answer", help="check a planner draft without changing it")
    check.add_argument("file")
    check.add_argument("--question", default="question.json")
    args = parser.parse_args()
    if args.command == "mcp":
        server().run()
    elif args.command == "wait":
        if args.timeout is not None and args.timeout < 0:
            parser.exit(2, "error --timeout must be nonnegative\n")
        try:
            raise SystemExit(wait(args.run, args.timeout))
        except (ValueError, OSError, sqlite3.Error) as error:
            parser.exit(2, f"error {' '.join(str(error).split())}\n")
    elif args.command == "spec-preview":
        from seldon.lead2.store import SpecStore
        from seldon.lead2.store.handbook import preview

        try:
            with opened(args.run, readonly=True) as store:
                print(json.dumps(preview(SpecStore(store, readonly=True)), indent=2))
        except ValueError as error:
            parser.exit(1, f"{error}\n")
    elif args.command == "status":
        print(json.dumps(state(args.run, full_spec=True), ensure_ascii=False))
    elif args.command in {"start", "state", "answer", "models", "resume", "note"}:
        try:
            if args.command == "start":
                handoff = None
                if args.handoff:
                    try:
                        handoff = Handoff.model_validate_json(args.handoff.read_bytes())
                    except OSError as error:
                        parser.error(str(error))
                    for source in handoff.sources:
                        if source.path and source.path.strip():
                            source.path = str(args.handoff.absolute().parent / source.path)
                value = start_run(args.dream, args.folder, existing=args.existing, handoff=handoff,
                                  plan_transport="cli")
            elif args.command == "state":
                value = display(args.run)
            elif args.command == "resume":
                value = resume_run(args.run)
            elif args.command == "answer":
                value = cli_answer(args.run, args.choice, args.request)
            elif args.command == "note":
                value = save_note(args.run, args.words, args.now)
            else:
                value = models_run(args.run, args.choices)
            print(json.dumps(value, ensure_ascii=False, indent=2))
        except ValueError as error:
            parser.exit(1, f"{error}\n")
    elif args.command == "check-answer":
        from seldon.lead2.planning.planner_check import main as check_answer

        raise SystemExit(check_answer(args.file, args.question))
    else:
        drive(args.run)


if __name__ == "__main__":
    main()
