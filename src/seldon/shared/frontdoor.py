"""C20/C25/C23: relay chat words and derive state; detached controllers own execution."""

import asyncio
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

from . import decisions, gitwork, providers
from .handoff import Handoff, pin
from .decisions import Waiting
from seldon.lead2.common import chat, inbox
from seldon.lead2.store import SpecStore
from .run import Run
from .states import TERMINAL
from .store import Store, side, state_path
from .version import code_version


WAIT_HINT = ("Whenever Seldon is working with no open question, run seldon wait <run> in the background "
             "using the command in next. Keep one wait per run and call state on exit.")
RELAY = (
         "Before start, think with the owner as long as they like. Don't call or pitch Seldon. "
         "When they ask to start, show the macro dream and call start in that same turn without "
         "another approval. For a lone sentence just pass dream verbatim. Otherwise send handoff once. "
         "Write handoff.dream in their language as free prose, as long as needed. Tell the story of "
         "who uses what on a real day and what exceptional looks like. Keep decisions, what was ruled "
         "out and why, and what remains open. Label your unconfirmed suggestions as ideas. "
         "Put their decisive passages verbatim in quotes, preserving corrections. Attach sources as "
         "path and one line on why each file, folder, example or document matters. For a link include "
         "its public url and a local snapshot as path when available. Only send checked material, never "
         "credentials, private keys, logins or .env files. Use existing=true for their chosen Git project. "
         "Seldon takes over alignment, expansion and planning. Starting approves nothing. "
         "Show the question and options as written, recommendation first, using your own ask-user tool "
         "when you have one. Relay ideas, corrections and requests to show another story through note, "
         "even while working. "
         "Use now only when the owner wants to replan immediately. "
         "Relay a selected option with any attached exact words in its text, or the user's own words through answer; "
         "never pick for the user. Send later passages verbatim through note. Use structured IDs for "
         "explicit picks and Lock, preserve exact words and reuse the same replyId on retry. "
         "Relay a card code verbatim as words with its displayed request. If unsure, ask again. "
         "Use state with full_spec=true for the map, earlier answers or detailed choices.")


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


def _controller_ended(run):
    try:
        record = json.loads((side(run) / "controller.json").read_bytes())
    except FileNotFoundError:
        return None  # Direct controllers have no launcher.
    except json.JSONDecodeError:
        return False  # The launcher may still be publishing its PID.
    if not isinstance(record, dict) or type(pid := record.get("pid")) is not int or pid <= 0:
        return False
    if os.name == "nt":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            return error.winerror == 87  # No such process. Access denied is inconclusive.
        try:
            return _winapi.WaitForSingleObject(handle, 0) == 0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    return False


def _idle(store, progress):
    if chat.manually_paused(store):
        progress["reason"] = "The run was paused by request."
        return
    # The lease is free. Never time out a live worker or age a gap from a completed call's start.
    ended = _controller_ended(store.project)
    calls = progress["calls"]
    unfinished = calls and calls[-1]["elapsedSeconds"] is None
    last = store.read(calls[-1]["attempt"]) if unfinished else {}
    if calls and "bead" in store.read(calls[-1]["attempt"]):
        missing = {row["attempt"] for row in calls if row["elapsedSeconds"] is None}
        last = next((row for ref, row in chat.latest_attempts(store.records("attempt")) if ref in missing), {})
        unfinished = bool(last)
    window = last.get("silenceWindowSeconds")
    silent = window and time.time() - last["startedAt"] >= window
    if not (ended or silent or (ended is None and unfinished)):
        progress.update(betweenTurns=True, reason="No controller is active between steps.")
        return
    step = {"L2-READY": "build", "L2-WALK": "walk", "L2-REVIEW": "review"}.get(progress["state"], "planning")
    revision = (progress["build"]["acceptedRevision"] if "build" in progress
                else SpecStore(store, readonly=True).snapshot().revision)
    cause = "Its process ended." if ended else "Its controller went silent."
    progress["controllerLost"] = True
    progress["reason"] = (f"The {step} stopped. {cause} Say 'resume the run' to continue "
                          f"from revision {revision} at the saved {step} step.")


def state(run: str, full_spec: bool = False):
    """Show canonical progress and decisions. Request full_spec for the full Fresh Lead spec."""
    with opened(run) as store:
        cursor = store.cursor()
        active = running(store)
        if store.read(cursor.kickoff).get("mode") != chat.MODE:
            raise Refusal("This run requires the earlier version that created it.")
        progress = chat.state(store, cursor, run, active, full_spec)
        if progress["status"] == "PAUSED" and not progress["reason"]:
            _idle(store, progress)
        if open_request(progress):
            progress["whenWorking"] = WAIT_HINT
        return progress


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
        with opened(run, readonly=True) as store:
            while child.poll() is None and time.monotonic() < deadline and not running(store):
                time.sleep(.02)
        if child.poll() not in (None, 0):
            raise Refusal("Controller failed; inspect " + str(side(run) / "controller.log"))
    return state(run)


def _pause(run):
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


def pause(run: str):
    """Pause the controller. Use state for decisions and history."""
    from seldon.lead2.pages.status_page import current_links

    _pause(run)
    progress = state(run)
    progress.update(current_links(Path(progress["run"])))
    fields = ("status", "controller", "next", "statusPage", "statusError")
    return {key: progress[key] for key in fields if key in progress}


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
    if "providerCatalog" not in setup:
        # A provider may have been installed in response to the sign-in card.
        missing = {key: value for key, value in providers.setup_facts().items()
                   if key.endswith("Command") and value and not setup.get(key)}
        setup = {**setup, **missing}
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
        # This detached process may keep drawing after run() releases the controller lease.
        from seldon.lead2.planning import preview_job

        preview_job.draw(loop.store, provider)
    finally:
        loop.close()


def compact_progress(value):
    for key in ("builderRevision", "acceptedRevision"):
        if revision := value.get("build", {}).get(key):
            value[key] = revision
    for key in ("calls", "approvedSpec", "build", "releaseNotes", "discoveredWork"):
        value.pop(key, None)
    return value


def display(run, value=None):
    value = compact_progress(state(run)) if value is None else value
    from seldon.lead2.pages.status_page import links

    value.update(links(Path(run)))
    return value


def start_run(dream: str, folder: str, *, existing=False, handoff=None, setup=None, cards=False,
              plan_transport=None):
    """Start a dream in a new folder or an explicitly selected Git working tree."""
    project = Path(folder).resolve()
    if handoff:
        if not handoff.dream.strip():
            raise Refusal("Give the macro dream to start.")
        dream = "\n".join(q for q in [dream, *handoff.quotes] if q.strip())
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
    elif not handoff and not dream.strip():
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
    opening = pin(handoff, root) if handoff else None
    loop = Run(project, root / "workers", dream, facts, None, None, existing_candidate=candidate,
               handoff=opening)
    ready = True
    try:
        if setup is None or facts.get("providerCatalog") is not None:
            from . import model_settings
            ready = model_settings.start(loop.store, facts.get("providerCatalog"))
    finally:
        loop.close()
    result = display(project, spawn(project) if ready else None)
    if opening and opening["notices"]:
        result["sourceNotices"] = opening["notices"]
    return result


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
            "alignment" in store.read(request)["subject"] or store.read(request)["gate"] == "Mockups")
        repeated = owner_cards.loop_offer(store, request)
    if aligned or repeated:
        receipt = reserve(run, request, words, replyId, selections)
        return {**state(run), "receipt": receipt}
    value = state(run)
    if request == current and request in value.get("processing", ()):
        prior = read_answer(side(run) / "answer.json")
        if prior and prior["request"] == request and prior.get("replyId") != replyId:
            raise Refusal(f"Request {request} already has a pending reply; use resume")
        return value
    if request in value.get("processing", ()) or any(row["request"] == request for row in value["pendingRequests"]):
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
    progress = state(run) if value["controller"] == "running" else spawn(run)
    return {**progress, "receipt": {"status": "submitted", "request": request, "replyId": replyId,
                                    "message": owner_cards.queued_message(waiting["gate"] if waiting else "C")}}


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

    _pause(run)
    value = available(run)
    waiting = value["waitingFor"]
    if waiting and not (alignment.legacy_offer(waiting) or chat.legacy_b(waiting)
                        or waiting["ask"].get("storyState") == "drawing"):
        response = read_answer(side(run) / "answer.json")
        with opened(run) as store:
            if not owner_cards.pending(store, waiting["request"]) and (
                    not response or response["request"] != waiting["request"]
                    or (grouped(waiting) and (
                        "replyId" not in response or acknowledged(store, response)))):
                raise Refusal("Use answer request " + waiting["request"])
    return compact_progress(spawn(run))


def save_note(path, words, now=False):
    from seldon.lead2.planning import preview_job

    if not words.strip():
        raise Refusal("Give the idea or correction in the owner's words.")
    with opened(path) as store, store.transaction():
        cursor = store.cursor()
        if cursor.state in TERMINAL or store.read(cursor.kickoff).get("mode") != chat.MODE:
            raise Refusal("Open an ongoing run to add a note.")
        entry = dict(words=words, now=now)
        if cursor.decision and (item := store.read(cursor.decision))["gate"] == "scope":
            entry.update(request=cursor.decision, refine=item["subject"]["lead2_revision"])
        ref = store.record("owner_note", entry)
        message = "Saved. " + inbox.timing(cursor)
        preview = cursor.decision and preview_job.target(store.read(cursor.decision))
        refresh = (preview and not cursor.failure and not chat.manually_paused(store)
                   and preview_job.saved(store).get(preview, {}).get("state") in {"ready", "drawing"}
                   and not running(store))
    saved = dict(note=ref, now=now, saved=True, request=cursor.decision, words=words, message=message)
    progress = spawn(path) if refresh else state(path)
    if not progress["waitingFor"] and progress["status"] == "RUNNING":
        saved["next"] = progress["next"]
        saved["message"] += " " + progress["next"]
    return saved


def models_run(run: str, choices=None):
    from . import model_settings

    with opened(run) as store:
        config = store.read(store.cursor().kickoff)["setup"]
        value = model_settings.view(store, config.get("providerCatalog"))
        if choices is not None:
            request = store.cursor().decision
            if request and store.read(request)["gate"] == model_settings.GATE:
                return relay_answer(run, request, json.dumps(choices), uuid.uuid4().hex)
            with store.transaction():
                model_settings.change(store, choices, value)
                value = model_settings.view(store, value["catalog"])
                value["appliesFrom"] = "The next call for each changed role. Calls in progress keep their model."
        return value


def open_request(progress):
    offer = progress["waitingFor"] or next(iter(progress["pendingRequests"]), None)
    return offer["request"] if offer else None


def progress_text(progress):
    return " ".join(filter(None, [progress["reason"], progress["next"]]))


def _fresh_call(name, arguments, paths, facts):
    app = server((lambda: facts) if facts is not None else None, paths=paths)
    return asyncio.run(app.call_tool(name, arguments)), paths


def server(setup=None, *, paths=None):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult, TextContent, ToolAnnotations

    from . import card_run, owner_card_views, owner_cards
    from .owner_card_text import clean

    cards_enabled = owner_cards.enabled()
    app = MCPServer("seldon", instructions=(
        RELAY + " " + WAIT_HINT +
        " Show statusPage, statusHome and the On your phone link (onYourPhone) when returned."
        " Show state and its next sentence; all decisions happen in this chat." +
        (" Show state to open the living run card. In four-card layout open state as a new tool result "
         "when the owner moves to Dream and look, Plan, Build or Release." if cards_enabled else "")))
    from seldon.lead2.pages.status_page import current_links, registered_links
    views = owner_card_views.Views(app, opened, Refusal) if cards_enabled else None
    if views and paths is not None:
        views.paths = paths

    version = code_version()

    def link_text(value, text):
        if value.get("statusRestarted"):
            text += "\n\nStatus server restarted."
            if living := value.get("living"):
                living["now"] += " · Status server restarted"
            if card := value.get("card"):
                card.setdefault("notices", []).insert(0, "Status server restarted.")
        if value.get("statusMoved"):
            if card := value.get("card"):
                card.setdefault("notices", []).insert(0, "The status page moved. Use the new link.")
            text += "\n\nStatus page moved · " + value["statusPage"]
        if phone := value.get("onYourPhone"):
            text += f"\n\nOn your phone · {phone}"
        elif error := value.get("phoneError"):
            text += f"\n\n{error}"
        return text

    def result(value, text):
        if paths is not None and (living := value.get("living")):
            living["now"] += " · Seldon restarted after an update"
            text += "\n\nSeldon restarted after an update."
        if value.get("sourceNotices") and "turn" not in (value.get("waitingFor") or {}).get("ask", {}):
            text = "\n".join([*value["sourceNotices"], text])
        if value.get("card") or value.get("waitingFor"):
            value["whenWorking"] = WAIT_HINT
            text += f"\n\n{WAIT_HINT}"
        return CallToolResult(content=[TextContent(type="text", text=link_text(value, text))],
                              structuredContent=value)

    def guarded(fn):
        name = "state" if fn.__name__ in {"card_state", "show_state"} else fn.__name__

        async def dispatch(kwargs):
            current = code_version()
            if current != version:
                # Keep stdio and the card handles here. Only the new interpreter executes the call.
                from concurrent.futures import ProcessPoolExecutor
                from multiprocessing import get_context

                facts = setup() if setup and name == "start" else None
                with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as worker:
                    reply, handles = await asyncio.wrap_future(worker.submit(
                        _fresh_call, name, kwargs, views.paths.copy() if views else {}, facts
                    ))
                if views:
                    views.paths.update(handles)
                return reply
            return fn(**kwargs)

        @wraps(fn)
        async def relay(**kwargs):
            try:
                value = await dispatch(kwargs)
                data = value if isinstance(value, dict) else value.structured_content
                if data is not None and name != "start" and "statusPage" not in data:
                    run = kwargs["run"]
                    path = Path(views.path(run) if views else run)
                    # Pause supplies its own link. Answer never waits for a page launch.
                    page = current_links(path) if name == "state" else registered_links(path)
                    if name == "state" or page.get("statusMoved"):
                        data.update(page)
                        ask = (data.get("waitingFor") or {}).get("ask", {})
                        if ask.get("preview") == "walk" and "statusPage" in page:
                            ask["preview"] = page["statusPage"] + "walk"
                        if isinstance(value, CallToolResult):
                            value.content[0].text = link_text(data, value.content[0].text)
                if isinstance(value, dict):
                    if not kwargs.get("full_spec") and (name == "state" or
                            name in ("start", "answer") and value["status"] == "RUNNING" and not open_request(value)):
                        compact_progress(value)
                    waiting = value.get("waitingFor") or {}
                    if name == "start" and not waiting and value.get("sourceNotices"):
                        return result(value, progress_text(value))
                    if views and name == "start" and waiting:
                        current = views.state(value["run"], None, None, detail=False)
                        if card := current.get("card"):
                            return result({**value, **current}, owner_card_views.describe(card))
                    if "turn" in waiting.get("ask", {}) or waiting.get("ask", {}).get("modelSetup"):
                        with opened(value["run"], readonly=True) as store:
                            card = owner_card_views.offer(store, value["run"], waiting["request"], waiting)
                        return result(value, owner_card_views.describe(card, full=kwargs.get("full_spec")))
                    if name == "state" and waiting.get("gate") in owner_card_views.PLAN_GATES:
                        # Keep the first JSON block for state readers. Chat relays the second block.
                        with opened(value["run"], readonly=True) as store:
                            if waiting["gate"] == "B" and not chat.legacy_b(waiting):
                                card = owner_card_views.offer(store, value["run"], waiting["request"], waiting)
                                tree = owner_card_views.describe(card, full=kwargs.get("full_spec"))
                            else:
                                tree = owner_card_views.plan_outline(store, waiting["subject"])
                        if tree:
                            return CallToolResult(structuredContent=value, content=[
                                TextContent(type="text", text=json.dumps(value, ensure_ascii=False)),
                                TextContent(type="text", text=tree)])
                    # Plain file submissions keep their JSON wire format.
                    receipt = value.get("receipt") or value.get("backgroundReply")
                    if receipt and "id" in receipt:
                        summary = owner_card_views.acknowledgement(receipt)
                        return result(value, summary if waiting else summary + " " + progress_text(value))
                return value
            except Refusal as error:
                raise ToolError(str(error)) from error
            except ToolError:
                raise
            except Exception as error:
                message = (f"Seldon could not complete {name} ({type(error).__name__}). "
                           "Call state to check what was saved before retrying. "
                           "If this persists, report the tool and error type.")
                return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)
        return relay

    def tool(fn):
        meta = owner_card_views.BOTH if fn.__name__ == "answer" else owner_card_views.MODEL
        return (app.tool(meta=meta) if views else app.tool())(guarded(fn))

    def compact_result(card, state):
        waiting = {"request": card["request"], "gate": card["gate"], "ask": card}
        return result({"state": state, "waitingFor": waiting}, owner_card_views.describe(card))

    def show_state(run: str, full_spec: bool = False):
        """Read progress and decisions. Use full_spec=true for history and spec. While working, run seldon wait in the background."""
        result = state(run, full_spec)
        waiting = result["waitingFor"]
        if waiting and "alignStage" in waiting["subject"]:
            with opened(run, readonly=True) as store:
                if not full_spec:
                    card = owner_card_views.compact(owner_card_views.offer(store, run, waiting["request"], waiting))
                    return compact_result(card, result["state"])
                offers = [(ref, row) for ref, _, row in store.records("decision_request")]
                result["thread"] = clean(card_run.thread(store, offers), store)
                if entry := owner_cards.submission(store, waiting["request"]):
                    result["receipt"] = clean(owner_cards.receipt(store, entry), store)
        return result

    if views:
        @app.tool(name="card_layout", meta=owner_card_views.BOTH)
        @guarded
        def card_layout(run: str, layout: Literal["one", "four"]) -> CallToolResult:
            """For "four cards" use layout="four", for "one card" use layout="one". Save the preference
            without answering a decision, then call state to show the new layout.
            """
            with opened(views.path(run), readonly=True):
                saved = {"layout": card_run.layout(layout)}
            return result(saved, json.dumps(saved))

        @app.tool(name="state", meta=owner_card_views.PRESENTER, annotations=ToolAnnotations(readOnlyHint=True))
        @guarded
        def card_state(run: str, full_spec: bool = False, request: str | None = None,
                       replyId: str | None = None) -> CallToolResult:
            """Read the current card or receipt immediately. Use full_spec=true for detail, map and history.
            While working, run seldon wait in the background and call state on exit.
            """
            include_spec = full_spec and not run.startswith("run-")
            progress = state(views.path(run), include_spec) if request is None else None
            if progress:
                request = open_request(progress)
            if progress and not full_spec and progress["status"] == "RUNNING" and not request:
                value = {key: progress[key] for key in ("state", "status", "reason", "next")}
                if revision := progress.get("build", {}).get("builderRevision"):
                    value["builderRevision"] = revision
                    progress["reason"] += f" Builder revision {revision}."
            else:
                value = views.state(run, request, replyId, detail=full_spec)
                if progress and progress["status"] == "PAUSED" and not request:
                    value.update(status="PAUSED", reason=progress["reason"], next=progress["next"])
                    if progress.get("controllerLost"):
                        value["living"].update(now=progress["reason"], needsOwner=True)
            offer = value.get("card")
            summary = value["state"]
            if progress and progress["status"] == "RUNNING":
                value["next"] = progress["next"]
            if progress and include_spec:
                progress.pop("run", None)
                if "card" in value:
                    progress.pop("waitingFor", None)
                with opened(run, readonly=True) as store:
                    value["progress"] = progress = clean(progress, store)
                if "next" in value:
                    progress["next"] = value["next"]
            if value.get("receipt"):
                summary = owner_card_views.acknowledgement(value["receipt"])
                if progress and value["receipt"]["status"] == "submitted":
                    summary += " " + progress["next"]
            elif progress and not offer:
                summary = progress_text(progress)
            elif offer:
                summary = owner_card_views.describe(offer, full=full_spec)
            return result(value, summary)
    else:
        app.tool(name="state")(guarded(show_state))

    tool(pause)

    @tool
    def note(run: str, words: str, now: bool = False):
        """Save the owner's exact words without answering a card. Set now to replan at the next safe point."""
        saved = save_note(views.path(run) if views else run, words, now)
        return result(saved, saved["message"])

    @tool
    def start(folder: str, dream: str = "", existing: bool = False, handoff: Handoff | None = None):
        """On the owner's start request, send handoff (chat dream, exact quotes, sources) or a bare dream.
        Choose a new folder or set existing for the owner's Git project. No additional approval.
        Build captures the working tree, including any nonignored changes, on the current branch.
        Returns immediately with the current step. While working, run seldon wait in the background.
        """
        return start_run(dream, folder, existing=existing, handoff=handoff, setup=setup, cards=bool(views))

    @tool
    def answer(run: str, request: str, words: str | None = None,
               replyId: str | None = None, selections: list[Selection] | None = None):
        """Relay chat codes like "1A" and any + note as exact words for the displayed request.
        Relay other exact answers or group/option picks. Grouped replies require a stable replyId.
        Returns the receipt immediately with a new card only if ready. While working, run seldon wait
        in the background and call state on exit.
        """
        if views:
            path = views.path(run)
            try:
                response = reserve(path, request, words, replyId, selections)
            except Refusal as error:
                return CallToolResult(isError=True, structuredContent={"status": "refused", "message": str(error)},
                                      content=[TextContent(type="text", text=str(error))])
            summary = owner_card_views.acknowledgement(response)
            if response["status"] == "submitted":
                progress = state(path)
                ready = open_request(progress)
                if ready and ready != request:
                    current = views.state(run, ready, None, detail=False)
                    if card := current.get("card"):
                        return result({**response, **current}, summary + "\n\n" + owner_card_views.describe(card))
                if progress["status"] == "RUNNING":
                    response["next"] = progress["next"]
                summary += " " + progress_text(progress)
            return result(response, summary)
        return relay_answer(run, request, words, replyId, selections)

    @tool
    def resume(run: str):
        """Continue an idle run with any saved owner reply. Use state with full_spec=true for history."""
        return resume_run(run, cards=bool(views))

    if setup is None:
        @tool
        def models(run: str, choices: dict | None = None):
            """For "change models" call without choices to show provider setup. Pass the owner's
            chosen settings in choices to apply them to the next calls.
            """
            return models_run(views.path(run) if views else run, choices)

    @tool
    def stop(run: str):
        """Stop the controller and record the user's stop through the existing lifecycle."""
        _pause(run)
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
