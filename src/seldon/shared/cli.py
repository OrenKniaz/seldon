"""Command-line entry points for the Seldon front door."""

import argparse
import json
import uuid

from .frontdoor import Refusal, display, drive, models_run, relay_answer, resume_run, server, start_run, state


def cli_answer(run, choice, request):
    waiting = state(run).get("waitingFor")
    if not waiting:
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
    parser = argparse.ArgumentParser(description="Seldon front door")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mcp", help="serve chat tools over stdio")
    commands.add_parser("status", help="show run state").add_argument("run")
    commands.add_parser("resume").add_argument("run")
    commands.add_parser("state", help="show run state and its read-only status page").add_argument("run")
    start = commands.add_parser("start")
    start.add_argument("dream", nargs="?", default="", help="Dream, or optional direction for an existing project")
    start.add_argument("--folder", required=True)
    start.add_argument("--existing", action="store_true",
                       help="Use the existing Git tree. Build captures nonignored changes on its current branch.")
    answer = commands.add_parser("answer")
    answer.add_argument("run")
    answer.add_argument("choice")
    answer.add_argument("--request")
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
    elif args.command == "status":
        print(json.dumps(state(args.run), ensure_ascii=False))
    elif args.command in {"start", "state", "answer", "models", "resume"}:
        try:
            if args.command == "start":
                value = start_run(args.dream, args.folder, existing=args.existing, plan_transport="cli")
            elif args.command == "state":
                value = display(args.run)
            elif args.command == "resume":
                value = resume_run(args.run)
            elif args.command == "answer":
                value = cli_answer(args.run, args.choice, args.request)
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
