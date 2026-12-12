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
from hashlib import sha256
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from . import decisions, gitwork, providers
from .decisions import Waiting
from seldon.lead2.common import chat
from .run import Run
from .states import TERMINAL
from .store import Store, side, state_path


RELAY = ("Show the question and options as written, recommendation first, using your own ask-user tool "
         "when you have one; relay the picked label or the user's own words through answer; "
         "never pick for the user. For a conversation, relay the passage first. Use structured IDs for "
         "explicit picks and Lock, preserve exact words and reuse the same replyId on retry. "
         "Read the map, earlier answers or all open choices from state without calling answer.")
UPDATED = "Seldon was updated — reconnect the seldon server"


def code_version():
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.suffix in {".py", ".js", ".cjs", ".css", ".html"}:
            digest.update(str(path.relative_to(root)).encode())
            digest.update(sha256(path.read_bytes()).digest())
    return digest.digest()


class Selection(TypedDict):
    groupId: str
    optionId: str
    text: NotRequired[str]


class Refusal(ValueError):
    """A caller can fix this with the named next action."""


@contextmanager
def opened(run, *, readonly=False):
    project = Path(run).resolve()
    if not state_path(project).is_file():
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
        if store.read(cursor.kickoff).get("mode") != chat.MODE:
            raise Refusal("This run requires the earlier version that created it.")
        reply = read_answer(side(run) / "answer.json") if cursor.decision and active else None
        submitted = bool(reply and reply["request"] == cursor.decision and not acknowledged(store, reply))
        if cursor.decision and active:
            from . import owner_cards
            submitted = submitted or bool(owner_cards.pending(store, cursor.decision))
        return chat.state(store, cursor, run, active, submitted, full_spec)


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


def delivery(run, request):
    from . import owner_cards

    with opened(run, readonly=True) as store:
        if (response := owner_cards.deliver(store, request)) is not None:
            return response
    answer = side(run) / "answer.json"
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

def drive(run):
    root = side(run)
    for key in ("TEMP", "TMP", "TMPDIR"):
        os.environ[key] = str(root / "temp")
    os.environ["SELDON_EVIDENCE_DIR"] = str(root / "evidence")
    with opened(run) as store:
        setup = store.read(store.cursor().kickoff)["setup"]
    provider = providers.Provider(root / "calls", setup)

    deadline = time.monotonic() + 2
    while True:
        try:
            loop = Run.reopen(Path(run), provider, lambda request: delivery(run, request))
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
    from seldon.lead2.pages.status_page import links

    value.update(links(Path(run)))
    return value


def start_run(dream: str, folder: str, *, existing=False, setup=None, cards=False, plan_transport=None):
    """Start a dream in a new folder or an explicitly selected Git working tree."""
    project = Path(folder).resolve()
    candidate = None
    if existing:
        if state_path(project).is_file():
            raise Refusal("This folder already has a Seldon run. Use state or resume.")
        try:
            if project.is_dir() and Path(gitwork.git(project, "rev-parse", "--show-toplevel")).resolve() == project:
                candidate = gitwork.git(project, "rev-parse", "--verify", "HEAD^{commit}")
        except RuntimeError:
            pass
        if not candidate:
            raise Refusal("Choose the root of an existing Git working tree with a commit.")
    elif project.exists():
        raise Refusal("Folder exists. Choose a new folder, or explicitly select this Git project as existing.")
    elif not dream.strip():
        raise Refusal("Provide the owner's dream for the new folder.")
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
    loop = Run(project, root / "workers", dream, facts, None, None, existing_candidate=candidate)
    configure = setup is None or facts.get("providerCatalog") is not None
    try:
        if configure:
            from . import model_settings
            model_settings.offer(loop.store, facts.get("providerCatalog"), refresh=True)
    finally:
        loop.close()
    return display(project, None if configure else spawn(project))


def reserve(run, request, words, reply_id, selections):
    from . import owner_cards
    from .owner_card_text import clean

    with opened(run) as store:
        receipt, reserved = owner_cards.submit(store, request, words, reply_id, selections,
                                               read_answer(side(run) / "answer.json"), Refusal)
        receipt = clean(receipt, store)
        launch = reserved and not running(store)
    if launch:
        spawn(run)
    return receipt


def relay_answer(run, request, words=None, replyId=None, selections=None):
    """Submit a reply through the persisted front door used by chat and CLI."""
    from . import owner_cards

    with opened(run, readonly=True) as store:
        current = store.cursor().decision
        aligned = (current == request or owner_cards.submission(store, request, replyId)) and (
            "alignment" in store.read(request)["subject"])
    if aligned:
        receipt = reserve(run, request, words, replyId, selections)
        return {**state(run), "receipt": receipt}
    value = state(run)
    if any(row["request"] == request for row in value["pendingRequests"]):
        with opened(run) as store:
            receipt, submitted = owner_cards.submit(store, request, words, replyId, selections, None, Refusal)
        value = state(run)
        if submitted and value["controller"] != "running":
            value = spawn(run)
        return {**value, "backgroundReply": receipt}
    if replyId:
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
    if request != current:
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
        response = chat.answer(request, words, replyId, selections, Refusal)
        with opened(run) as store, store.transaction():
            current = store.cursor().decision or (chat.accepted_release(store) if release else None)
            if current != request:
                return state(run)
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
    from seldon.lead2.planning import alignment

    pause(run)
    value = available(run)
    waiting = value["waitingFor"]
    if waiting and not (alignment.legacy_offer(waiting) or chat.legacy_b(waiting)):
        response = read_answer(side(run) / "answer.json")
        with opened(run) as store:
            if not owner_cards.pending(store, waiting["request"]) and (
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

    version = code_version()

    def result(value, text):
        return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=value)

    def guarded(fn):
        @wraps(fn)
        def relay(*args, **kwargs):
            try:
                current = code_version()
            except OSError:
                current = None
            if current != version:
                return CallToolResult(content=[TextContent(type="text", text=UPDATED)], isError=True)
            try:
                value = fn(*args, **kwargs)
                if isinstance(value, dict):
                    if receipt := value.get("receipt"):
                        return result(value, owner_card_views.acknowledgement(receipt))
                    waiting = value.get("waitingFor") or {}
                    if "turn" in waiting.get("ask", {}) or waiting.get("ask", {}).get("modelSetup"):
                        with opened(value["run"], readonly=True) as store:
                            card = owner_card_views.offer(store, value["run"], waiting["request"], waiting)
                        return result(value, owner_card_views.describe(card))
                return value
            except Refusal as error:
                raise ToolError(str(error)) from error
        return relay

    def tool(fn):
        meta = owner_card_views.BOTH if fn.__name__ == "answer" else owner_card_views.MODEL
        return (app.tool(meta=meta) if views else app.tool())(guarded(fn))

    def show_state(run: str, full_spec: bool = False):
        """Read the current run, its pending decision and its status page."""
        result = state(run, full_spec)
        waiting = result["waitingFor"]
        if waiting and "alignStage" in waiting["subject"]:
            with opened(run, readonly=True) as store:
                offers = [(ref, row) for ref, _, row in store.records("decision_request")]
                result["thread"] = clean(card_run.thread(store, offers), store)
                if entry := owner_cards.submission(store, waiting["request"]):
                    result["receipt"] = clean(owner_cards.receipt(store, entry), store)
        if result.get("mode") == chat.MODE:
            result.update(links(Path(result["run"])))
        return result

    if views:
        @app.tool(name="card_layout", meta=owner_card_views.BOTH)
        @guarded
        def card_layout(run: str, layout: Literal["one", "four"]) -> CallToolResult:
            """Save the owner's card layout preference. Leave run decisions untouched."""
            with opened(views.path(run), readonly=True):
                saved = {"layout": card_run.layout(layout)}
            return result(saved, json.dumps(saved))

        @app.tool(name="state", meta=owner_card_views.PRESENTER, annotations=ToolAnnotations(readOnlyHint=True))
        @guarded
        def card_state(run: str, full_spec: bool = False, request: str | None = None,
                       replyId: str | None = None) -> CallToolResult:
            """Read the run, current owner offer and any receipt for a displayed request."""
            value = views.state(run, request, replyId)
            offer = value.get("card")
            if request is None and not run.startswith("run-"):
                progress = state(run, full_spec)
                progress.pop("run", None)
                if "card" in value:
                    progress.pop("waitingFor", None)
                with opened(run, readonly=True) as store:
                    safe = clean(progress, store)
                value["progress"] = safe
                summary = safe.get("next") or value["state"]
            else:
                summary = value["state"]
            if value.get("receipt"):
                summary = owner_card_views.acknowledgement(value["receipt"])
            elif offer:
                summary = owner_card_views.describe(offer)
            return result(value, summary)
    else:
        app.tool(name="state")(guarded(show_state))

    tool(pause)

    @tool
    def start(folder: str, dream: str = "", existing: bool = False):
        """Start in a new folder. Set existing only when the owner chooses an existing Git project.
        Build captures the working tree, including any nonignored changes, on the current branch.
        """
        return start_run(dream, folder, existing=existing, setup=setup, cards=bool(views))

    @tool
    def answer(run: str, request: str, words: str | None = None,
               replyId: str | None = None, selections: list[Selection] | None = None):
        """Relay exact words or group/option picks; grouped replies require a stable replyId."""
        if views:
            response = reserve(views.path(run), request, words, replyId, selections)
            return result(response, owner_card_views.acknowledgement(response))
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
