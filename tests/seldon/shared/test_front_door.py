"""C20/C25/C23: chat words, request binding and mid-work continuity over the MCP wire."""

import json
from contextlib import asynccontextmanager
from dataclasses import replace

import anyio
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from seldon.shared import decisions, frontdoor
from seldon.shared.frontdoor import server, side
from seldon.shared.store import RunRow, Store

@pytest.mark.fast
def test_recorded_quiet_bench_round_chat_journey(tmp_path, monkeypatch):
    """Independent choices survive a reconnect and a partial answer consumes one delivery.

    A scalar journey cannot catch a picker flattening two groups into one label or replaying
    an old carrier while the same round still waits. The loop's receipt writer is a contract twin.
    """
    run = tmp_path / "bench"
    run.mkdir()
    saved = side(run)
    saved.mkdir()
    store = Store(run)
    kickoff = store.record("kickoff", {"setup": {}, "mode": "lead2", "words": "Plan a quiet bench."})
    store.cursor(RunRow(kickoff=kickoff, state="A", scratch=str(tmp_path),
                        candidate="fixture", waveStart="fixture"))

    # Abridged recorded ALIGN and qb2/b01.log r10; split the recorded tradeoffs for the twin.
    cli = {"label": "CLI-first bench", "means": "Complete the simulation, safety controls and "
           "session workflows through the command line before adding the web page."}
    first = {"label": "Start with Wave 1 only", "means": "Agree to the thinnest saved, visible fixed-filter "
             "run now and decide later whether to build the remaining waves."}
    full = {"label": "Full three-wave bench", "means": "Agree to all three waves and review each working "
            "increment before proceeding to the next."}
    vision = {"alternatives": [first, cli, full], "size": "large",
              "why": "Numerical signal processing, persistent sessions, asynchronous stopping, page and CLI."}
    delta = "Report stopped and limited runs truthfully, including how many samples were processed."
    ask = {"delta": delta, "proposal": "Quiet bench", "retained": [], "groups": [
        {"id": "surface", "question": "Which interface should come first?", "default": "page",
         "options": [{"id": "page", "label": "Local page first", "means": "Open the bench in the browser"},
                     {"id": "cli", **cli}]},
        {"id": "waves", "question": "How much should we agree to now?", "default": "full",
         "options": [{"id": "full", **full}, {"id": "first", **first}]},
        {"id": "size", "question": "Override the proposed large size?", "default": "large",
         "options": [{"id": "large", "label": "Large", "means": vision["why"]},
                     {"id": "medium", "label": "Medium", "means": "Use a smaller split"}]},
        {"id": "round", "question": "Are alignment and expansion done?", "default": "revise",
         "options": [{"id": "revise", "label": "Keep shaping this", "means": "Review the next proposal"},
                     {"id": "done", "label": "This is it", "means": "Accept the displayed defaults"}]}]}

    decisions.request(store, "A", {"lead2_revision": 0}, ask=ask)
    old = store.cursor().decision
    delivered = []

    class LoopContract:
        def __init__(self, project, provider, user):
            self.store = Store(project)
            self.user = user

        def run(self):
            with self.store.transaction():
                ref = self.store.cursor().decision
                request = self.store.read(ref)
                try:
                    reply = self.user({"request": ref, **request})
                except decisions.Waiting:
                    return
                delivered.append(reply)
                if len(delivered) == 1:
                    return  # Interruption before the loop commits the receipt.
                self.store.record("user_words", {**reply, "origin": request["origin"]})
                if "words" in reply:
                    self.store.cursor(replace(self.store.cursor(), decision=None))
                    decisions.request(self.store, "B", {"lead2_revision": 0}, ask=ask)

        def close(self):
            self.store.close()

    monkeypatch.setattr(frontdoor.Run, "reopen", LoopContract)
    monkeypatch.setattr(frontdoor, "spawn", lambda run: (frontdoor.drive(run), frontdoor.state(run))[1])
    for key in ("TEMP", "TMP", "TMPDIR", "SELDON_EVIDENCE_DIR"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("SELDON_OFF", "growAlign")

    @asynccontextmanager
    async def chat():
        low = server()._lowlevel_server
        async with (create_client_server_memory_streams() as (client, service),
                    anyio.create_task_group() as tasks):
            tasks.start_soon(low.run, *service, low.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()

                async def call(tool, error=None, **arguments):
                    result = await session.call_tool(tool, {"run": str(run), **arguments})
                    if error:
                        assert result.is_error and error in str(result.content), result
                        return
                    assert not result.is_error, result
                    return json.loads(result.content[0].text)

                yield call
            tasks.cancel_scope.cancel()

    async def journey():
        async with chat() as call:
            store.cursor(replace(store.cursor(), decision=None))
            decisions.request(store, "A", {"lead2_revision": 0}, ask=ask)
            current = store.cursor().decision
            grouped = (await call("state"))["waitingFor"]["ask"]
            assert grouped["delta"] == delta
            assert [group["default"] for group in grouped["groups"]] == ["page", "full", "large", "revise"]
            assert all(group["options"][-1]["label"] == "Other" for group in grouped["groups"])
            assert (await call("answer", request=old, words="Build this"))["waitingFor"]["request"] == current
            await call("answer", error="with a replyId", request=current, words="This is it")
            # Counterfactual owner reply: the recorded simulator said only "Build this".
            selections = [{"groupId": "surface", "optionId": "cli"},
                          {"groupId": "waves", "optionId": "other",
                           "text": "  Show me Wave 1, then we decide.\n"}]
            batch = {"request": current, "replyId": "chat-message-1", "selections": selections}
            await call("answer", **batch)
        async with chat() as call:
            await call("answer", error="use resume", request=current, replyId="chat-message-2",
                       words="This is it")
            waiting = (await call("resume"))["waitingFor"]
            assert waiting["request"] == current
            await call("resume", error=f"answer request {current}")
            await call("answer", **batch)  # Redelivery is not a new turn.
            assert [{key: row[key] for key in batch} for row in delivered] == [batch, batch]  # Same identity delivered before and after interruption.
            # The loop projects the durable reply into the next pending display.
            _, _, receipt = store.records("user_words")[-1]
            remaining = [group for group in ask["groups"] if group["id"] in ("size", "round")]
            store.cursor(replace(store.cursor(), decision=None))
            decisions.request(store, "A", {"lead2_revision": 0}, ask={
                **ask, "groups": remaining, "retained": receipt["selections"]})
            waiting = (await call("state"))["waitingFor"]
            assert waiting["ask"]["retained"] == selections
            assert [group["id"] for group in waiting["ask"]["groups"]] == ["size", "round"]
            assert (await call("answer", **batch))["waitingFor"]["request"] == waiting["request"]
            # Another counterfactual chat turn, relayed as exact prose.
            words = "  Keep the size as proposed.\nThis is it. "
            next_display = (await call("answer", request=waiting["request"], replyId="chat-message-2",
                                       words=words))["waitingFor"]
            assert delivered[-1]["words"] == words
            assert next_display["gate"] == "B"

    try:
        anyio.run(journey)
    finally:
        store.close()
