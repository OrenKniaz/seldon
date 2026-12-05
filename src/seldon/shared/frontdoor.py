"""C20/C25/C23: relay chat words and derive state; detached controllers own execution."""

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from . import decisions, providers
from seldon.orchestrator import lead
from .decisions import Waiting
from seldon.lead2.common import chat
from .run import Run
from .states import TERMINAL
from .store import Store


RELAY = ("Show the question and options as written, recommendation first, using your own ask-user tool "
         "when you have one; relay the picked label or the user's own words through answer; "
         "never pick for the user.")
ROUND_RELAY = ("Show the proposal, change summary, retained choices and defaults. "
               "Present each group separately with Other, the size override and the round decision. "
               "Use your multi-question tool or numbered chat. "
               "Relay actual group and option IDs with verbatim Other text, or relay the user's own words. "
               "A displayed default or untouched preselection is not a reply. "
               "Use a fresh replyId per user turn and reuse it on transport retry; never pick for the user.")
OTHER = {"label": "Other", "means": "Your own words"}


class Selection(TypedDict):
    groupId: str
    optionId: str
    text: NotRequired[str]


class Refusal(ValueError):
    """A caller can fix this with the named next action."""


def side(run):
    return Path(str(Path(run).resolve()) + ".seldon")


@contextmanager
def opened(run, *, readonly=False):
    project = Path(run).resolve()
    if not (project / ".seldon/state.sqlite3").is_file():
        raise Refusal("Unknown folder; start a run first")
    store = Store(project, readonly=readonly)
    try:
        yield store
    finally:
        store.close()


def running(store):
    try:
        store.claim_controller().close()
        return False
    except ValueError:
        return True


def grouped(waiting):
    return "groups" in waiting.get("ask", {})


def state(run: str, full_spec: bool = False):
    """Show canonical progress and decisions. Request full_spec for the full Fresh Lead spec."""
    with opened(run) as store:
        cursor = store.cursor()
        active = running(store)
        if store.read(cursor.kickoff).get("mode") == chat.MODE:
            reply = read_answer(side(run) / "answer.json") if cursor.decision and active else None
            submitted = bool(reply and reply["request"] == cursor.decision and
                             not acknowledged(store, reply))
            return chat.state(store, cursor, run, active, submitted, full_spec)
        waiting = ({"request": cursor.decision, **store.read(cursor.decision)}
                   if cursor.decision and cursor.state not in TERMINAL else None)
        if waiting and (decisions.retired_owner_question(store, waiting)
                        or waiting["subject"].get("leadRecovery") and "ask" not in waiting):
            waiting = None
        relay = RELAY
        if waiting:
            is_round = grouped(waiting)
            ask = waiting.get("ask")
            waiting = {key: waiting[key] for key in ("request", "gate", "subject")}
            if is_round:
                relay = ROUND_RELAY
                waiting["ask"] = {**ask, "groups": [
                    {**group, "options": group["options"] + (
                        [] if any(o["id"] == "other" for o in group["options"])
                        else [{"id": "other", **OTHER}])}
                    for group in ask["groups"]
                ]}
            elif ask:
                waiting["ask"] = {"question": ask["question"], "options": [
                    {"label": option["label"], "means": option["means"]} for option in ask["options"]
                ] + [OTHER]}
        outcomes = store.records("outcome")
        next_step = ("Use start with a new folder for your next dream." if cursor.state in TERMINAL else
                     f"{relay} Use answer with request {cursor.decision}." if waiting else
                     "Use pause to pause this run." if active else "Use resume to continue this run.")
        status = ("ACCEPTED" if cursor.state in ("ACCEPTED", "SCRIPTED_C") else
                  "STOPPED" if cursor.state == "STOPPED" else
                  "RUNNING" if waiting and active else "WAITING" if waiting else
                  "PAUSED" if cursor.failure else "RUNNING")
        return {"status": status, "reason": cursor.failure, "run": str(Path(run).resolve()), "state": cursor.state,
                "controller": "running" if active else "idle", "waitingFor": waiting,
                "units": {ref: {key: getattr(row, key) for key in ("state", "waiting", "failure")}
                          for ref, row in store.units().items()},
                "outcome": outcomes[-1][2] if outcomes else None, "next": next_step,
                **(lead.progress(store) if lead.enabled(store) else {})}


def spawn(run):
    run = str(Path(run).resolve())
    # A hidden console, not DETACHED_PROCESS: a console-less venv launcher makes Windows open a visible
    # console for the real interpreter and every console child (T-177).
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
             if os.name == "nt" else 0)
    with (side(run) / "controller.log").open("ab") as log:
        options = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
        command = [sys.executable, "-m", "seldon.shared.frontdoor", "drive", run]
        try:
            child = subprocess.Popen(command, **{**options, "creationflags": flags | 0x01000000}
                                     if os.name == "nt" else {**options, "start_new_session": True})
        except OSError as error:
            if os.name != "nt" or error.winerror != 5:
                raise
            child = subprocess.Popen(command, **options)
        (side(run) / "controller.json").write_text(json.dumps({"pid": child.pid}), encoding="utf-8")
        deadline = time.monotonic() + 2
        while child.poll() is None and time.monotonic() < deadline:
            if state(run)["controller"] == "running":
                break
            time.sleep(.02)
        if child.poll() not in (None, 0):
            raise Refusal("Controller failed; inspect " + str(side(run) / "controller.log"))
    return state(run)


def pause(run: str):
    """End the controller and wait for the existing lease to become available."""
    with opened(run) as store:
        if running(store):
            pid = json.loads((side(run) / "controller.json").read_text("utf-8"))["pid"]
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 10
        while running(store):
            if time.monotonic() >= deadline:
                raise Refusal("Controller still owns the run; wait for it to exit, then use pause")
            time.sleep(.02)
        if store.read(store.cursor().kickoff).get("mode") == chat.MODE:
            chat.set_paused(store, True)
    return state(run)


def read_answer(path):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None


def acknowledged(store, response):
    """growLoop acknowledges a delivery in user_words when it durably folds that reply."""
    return chat.reply_receipt(store, response["request"], response["replyId"]) is not None


def save_answer(path, response):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(response), encoding="utf-8")
    temporary.replace(path)


def drive(run):
    from . import owner_cards

    cards = owner_cards.enabled()
    root = side(run)
    for key in ("TEMP", "TMP", "TMPDIR"):
        os.environ[key] = str(root / "temp")
    os.environ["SELDON_EVIDENCE_DIR"] = str(root / "evidence")
    with opened(run) as store:
        setup = store.read(store.cursor().kickoff)["setup"]
    provider = providers.Provider(root / "calls", setup)

    def user(request):
        if cards:
            with opened(run, readonly=True) as store:
                if (response := owner_cards.deliver(store, request)) is not None:
                    return response
        answer = root / "answer.json"
        response = read_answer(answer)
        if response and response["request"] == request["request"]:
            if grouped(request):
                # Return the stable envelope after interruption, until its fold commits.
                if "replyId" in response:
                    with opened(run) as store:
                        if not acknowledged(store, response):
                            return response
            else:
                return response["words"]
        elif response and "replyId" not in response:
            answer.unlink(missing_ok=True)
        raise Waiting()

    deadline = time.monotonic() + 2
    while True:
        try:
            loop = Run.reopen(Path(run), provider, user)
            break
        except ValueError as error:
            if not str(error).startswith("Another controller") or time.monotonic() >= deadline:
                raise
            time.sleep(.02)
    try:
        loop.run()
    finally:
        loop.close()


def display(run, value=None):
    value = state(run) if value is None else value
    if value.get("mode") == chat.MODE:
        from seldon.lead2.pages.status_page import links
        value.update(links(Path(run)))
    return value


def start_run(dream: str, folder: str, *, setup=None, cards=False, mode=None, plan_transport=None):
    """Start a new run from the user's dream in a new product folder."""
    project = Path(folder).resolve()
    if project.exists():
        raise Refusal("Folder exists; choose a new folder")
    root = side(project)
    for name in ("calls", "evidence", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    person = {"scriptedUser": False, "userOrigin": "user's words relayed by the provider chat"}
    facts = {**providers.setup_facts(), **person} if setup is None else {**person, **setup()}
    facts["evidenceDirectory"] = str(root / "evidence")
    if plan_transport:
        facts["planTransport"] = plan_transport
    if cards:
        facts.update(ownerCards=True, ownerCardsStartedAt=time.time())
    loop = Run(project, root / "workers", dream, facts, None, None, mode=mode)
    configure = loop._kickoff_mode == chat.MODE and (setup is None or facts.get("providerCatalog") is not None)
    try:
        if configure:
            from . import model_settings
            model_settings.offer(loop.store, facts.get("providerCatalog"), refresh=True)
    finally:
        loop.close()
    return display(project, None if configure else spawn(project))

def relay_answer(run, request, words=None, replyId=None, selections=None):
    """Submit a reply through the persisted front door used by chat and CLI."""
    value = state(run)
    if value.get("mode") == chat.MODE and replyId:
        with opened(run) as store:
            if receipt := chat.reply_receipt(store, request, replyId):
                recorded = store.read(receipt)
                approval = next((row for _, _, row in store.records("approval")
                                 if row.get("userWords") == receipt), {})
                return {**value, "replyReceipt": receipt,
                        "replyDisposition": "rejected" if recorded.get("rejected")
                        else approval.get("effect", recorded.get("effect", "recorded"))}
    waiting = value["waitingFor"]
    release = value.get("releaseApproval")
    current = release or (waiting or {}).get("request")
    if value.get("mode") == chat.MODE and request != current:
        return value
    if release:
        if not words or selections:
            raise Refusal("Relay the new request in the owner's words.")
    elif value["state"] in TERMINAL:
        raise Refusal("Run is " + value["state"] + "; use start with a new folder")
    elif not waiting:
        raise Refusal("No request is waiting; use resume")
    elif request != current:
        raise Refusal("Use answer request " + current)
    target = side(run) / "answer.json"
    if release or grouped(waiting):
        if value.get("mode") == chat.MODE:
            response = chat.answer(request, words, replyId, selections, Refusal)
        elif not replyId or (words is None) == (not selections):
            raise Refusal(f"Use answer request {request} with a replyId and either words or selections")
        else:
            response = {"request": request, "replyId": replyId,
                        **({"words": words} if words is not None else {"selections": selections})}
        with opened(run) as store, store.transaction():
            current = store.cursor().decision or (chat.accepted_release(store) if release else None)
            if current != request:
                if value.get("mode") == chat.MODE:
                    return state(run)
                raise Refusal(f"Use answer request {current}" if current
                              else "No request is waiting; use state")
            if acknowledged(store, response):
                return state(run)
            prior = read_answer(target)
            if (prior and prior["request"] == request and prior != response
                    and "replyId" in prior and not acknowledged(store, prior)):
                raise Refusal(f"Request {request} already has a pending reply; use resume")
            save_answer(target, response)
        value = state(run)
    else:
        if words is None or replyId is not None or selections is not None:
            raise Refusal(f"Use answer request {request} with the picked label or your own words")
        save_answer(target, {"request": request, "words": words})
    return state(run) if value["controller"] == "running" else spawn(run)


def available(run):
    value = state(run)
    if value["state"] in TERMINAL:
        raise Refusal("Run is " + value["state"] + "; use start with a new folder")
    if value["controller"] == "running":
        raise Refusal("Controller is running; use pause first")
    return value

def resume_run(run: str, cards=False):
    """Continue an idle run; a displayed request needs answer with the user's words."""
    from . import owner_cards

    pause(run)
    value = available(run)
    waiting = value["waitingFor"]
    if waiting:
        response = read_answer(side(run) / "answer.json")
        with opened(run) as store:
            if not (cards and owner_cards.pending(store, waiting["request"])) and (
                    not response or response["request"] != waiting["request"]
                    or (grouped(waiting) and (
                        "replyId" not in response or acknowledged(store, response)))):
                raise Refusal("Use answer request " + waiting["request"])
    return spawn(run)

def models_run(run: str, choices=None):
    from . import model_settings

    with opened(run) as store:
        config = store.read(store.cursor().kickoff)["setup"]
        value = model_settings.view(store, config.get("providerCatalog"), refresh=True)
        if choices is not None:
            request = store.cursor().decision
            if request and store.read(request)["gate"] == model_settings.GATE:
                return relay_answer(run, request, json.dumps(choices), uuid.uuid4().hex)
            with store.transaction():
                value["choices"] = model_settings.change(store, choices, value)
        return value


def server(setup=None):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult, TextContent, ToolAnnotations

    from . import card_run, owner_card_views, owner_cards
    from .owner_card_text import clean

    cards_enabled = owner_cards.enabled()
    app = MCPServer("seldon", instructions=(
        "Relay the user's dream through start. " + RELAY +
        " Show the statusPage and statusHome links when returned."
        " Show state and its next sentence; all decisions happen in this chat." +
        (" Show state to open the living run card. In four-card layout open state as a new tool result "
         "when the owner moves to Dream and look, Plan, Build or Release." if cards_enabled else "")))
    from seldon.lead2.pages.status_page import links
    views = owner_card_views.Views(app, opened, Refusal) if cards_enabled else None

    def tool(fn):
        @wraps(fn)
        def relay(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Refusal as error:
                raise ToolError(str(error)) from error
        meta = owner_card_views.BOTH if fn.__name__ == "answer" else owner_card_views.MODEL
        return (app.tool(meta=meta) if views else app.tool())(relay)

    def show_state(run: str, full_spec: bool = False):
        """Read the current run, its pending decision and its status page."""
        try:
            result = state(run, full_spec)
        except Refusal as error:
            raise ToolError(str(error)) from error
        if result.get("mode") == chat.MODE:
            result.update(links(Path(result["run"])))
        return result

    if views:
        @app.tool(name="card_layout", meta=owner_card_views.BOTH)
        def card_layout(run: str, layout: Literal["one", "four"]) -> CallToolResult:
            """Save the owner's card layout preference. Leave run decisions untouched."""
            try:
                with opened(views.path(run), readonly=True):
                    result = {"layout": card_run.layout(layout)}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(result))],
                                      structuredContent=result)
            except Refusal as error:
                raise ToolError(str(error)) from error

        @app.tool(name="state", meta=owner_card_views.PRESENTER, annotations=ToolAnnotations(readOnlyHint=True))
        def card_state(run: str, full_spec: bool = False, request: str | None = None,
                       replyId: str | None = None) -> CallToolResult:
            """Read the run, current owner offer and any receipt for a displayed request."""
            try:
                value = views.state(run, request, replyId)
                if request is None and not run.startswith("run-"):
                    progress = state(run, full_spec)
                    progress.pop("run", None)
                    if "card" in value:
                        progress.pop("waitingFor", None)
                    with opened(run, readonly=True) as store:
                        safe = clean(progress, store)
                    summary = json.dumps(safe, ensure_ascii=False, indent=2)
                else:
                    summary = value["state"]
            except Refusal as error:
                raise ToolError(str(error)) from error
            if offer := value.get("card"):
                summary += "\n\n" + owner_card_views.describe(offer)
            return CallToolResult(content=[TextContent(type="text", text=summary)], structuredContent=value)
    else:
        app.tool(name="state")(show_state)

    tool(pause)

    @tool
    def start(dream: str, folder: str):
        """Start a new run from the user's dream in a new product folder."""
        return start_run(dream, folder, setup=setup, cards=bool(views))

    @tool
    def answer(run: str, request: str, words: str | None = None,
               replyId: str | None = None, selections: list[Selection] | None = None):
        """Relay exact words or group/option picks; grouped replies require a stable replyId."""
        if views:
            run = views.path(run)
            with opened(run) as store:
                response, reserved = owner_cards.submit(
                    store, request, words, replyId, selections,
                    read_answer(side(run) / "answer.json"), Refusal)
                active = running(store) if reserved else False
            if reserved and not active:
                spawn(run)
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(response))],
                                  structuredContent=response)
        return relay_answer(run, request, words, replyId, selections)

    @tool
    def resume(run: str):
        """Continue an idle run with any saved owner reply."""
        return resume_run(run, cards=bool(views))

    if setup is None:
        @tool
        def models(run: str, choices: dict | None = None):
            """Open provider setup or apply the owner's changes to the next calls."""
            return models_run(views.path(run) if views else run, choices)

    @tool
    def stop(run: str):
        """Stop the controller and record the user's stop through the existing lifecycle."""
        pause(run)
        available(run)
        with opened(run) as store, store.claim_controller():
            decisions.stop(store, "Stopped by the user in chat")
        return state(run)

    return app


def main():
    from .cli import main as run_cli

    run_cli()


if __name__ == "__main__":
    main()
