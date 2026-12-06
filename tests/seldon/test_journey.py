"""C9/C14/C15: thin acceptance through actual worker processes, Git and final reviews."""

import json
import sys
import time
from pathlib import Path

import pytest

from seldon.shared import gitwork
from seldon.shared.providers import ProviderFailure
from seldon.shared.run import Run


def card_map():
    return {
        "roles": [{"id": "staff", "label": "Staff"}, {"id": "lead", "label": "Shift lead"}],
        "moments": [{"id": "normal", "label": "A normal shift"}],
        "tiles": [{"id": "check", "role": "staff", "moment": "normal", "label": "Check the live count"},
                  {"id": "handoff", "role": "lead", "moment": "normal", "label": "Hand over the count"}],
        "links": [{"id": "shared", "source": "check", "target": "handoff", "label": "Both see the same count"}],
        "gaps": [{"id": "offline", "role": "staff", "moment": "failure", "label": "What if Wi-Fi drops?",
                  "options": [{"id": "keep", "label": "Keep the last count",
                               "price": {"text": "Adds a replay check", "estimated": True}}]}],
        "outOfScope": [{"id": "pay", "label": "Payments"}],
    }


@pytest.mark.fast
def test_fresh_lead_foreground_stall_journey(tmp_path, monkeypatch):
    """Polls, child logs and provider events cannot keep one check alive through repeated stalls."""
    from shared.walk_stall_journey import stall_journey

    stall_journey(tmp_path, monkeypatch)


@pytest.mark.fast
@pytest.mark.parametrize(("runner", "scenario"), [
    ("builder", "healthy"), ("builder", "silent"), ("builder", "chatty"), ("builder", "failed"),
    ("hunt", "healthy"), ("walk", "healthy"),
])
def test_fresh_lead_replay_process_journey(tmp_path, monkeypatch, runner, scenario):
    """Saved commands return their observed exit or a durable reason why proof stopped."""
    from shared.walk_stall_journey import replay_journey

    replay_journey(tmp_path, monkeypatch, runner, scenario)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["good", "fault", "sequence-missing", "sequence-policy", "sequence-error",
                                  "receipt-pass-limit", "receipt-fail-limit",
                                  "unreachable", "related", "repair-other",
                                  "unrelated", "checker-limit", "checker-repeat", "repair-limit", "hunt-limit",
                                  "hunt-repeat", "hunt-overlap", "longpath", "fresh-after-stalls", "held-repair",
                                  "repair-reask", "claim-tagged", "claim-untagged"])
def test_fresh_lead_lean_qa_reaches_c_with_candidate_evidence(tmp_path, monkeypatch, case):
    """Default proof, command replay, and recurring-finding owner decisions through C."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("accepted", [False, True], ids=["offered", "reopened"])
def test_fresh_lead_day_two_keeps_prior_behavior_on_the_changed_build(tmp_path, monkeypatch, accepted):
    """An approval covers one displayed edit; the fresh walk catches a same-story regression."""
    import asyncio
    import os
    import subprocess
    from contextlib import closing

    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.decisions import Waiting
    from seldon.shared.providers import ResumeUnavailable

    change = "Show an export button beside the current count."
    retained_result = "Always shows a count of 15"
    changed_result = "An export button is visible"
    product = tmp_path / "product"
    side = frontdoor.side(product)
    side.mkdir()
    monkeypatch.delenv("SELDON_ON", raising=False)
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    server = frontdoor.server()
    builds = []

    def public(name, **args):
        result = asyncio.run(server.call_tool(name, {"run": str(product), **args}))
        assert not result.is_error, result
        return result.structured_content or json.loads(result.content[0].text)

    def send(request, reply_id, option=None, words=None):
        return public("answer", request=request, replyId=reply_id, words=words, selections=[
            {"groupId": "round", "optionId": option}
        ] if option else None)

    def answer(question):
        kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
        if kind == "LEAD2-ALIGN":
            return dict(reason="Keep one count visible", aligned=True, product_name="Count board", size="small",
                        size_reason="One board", idea_sentence=[1],
                        person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                        story=[dict(ref="board", story="See the current count", title="Current board")],
                        link=[dict(source=ref, targets=["board"]) for ref in ("brief", "staff", "manager")],
                        **({"map": card_map()} if accepted else {}))
        if kind == "LEAD2-SPEC":
            if "Release change" in facts:
                assert facts["Release change"] == change
                return dict(reason="Add export beside the existing count",
                            promise=[dict(ref="export", action="Open the board", result=changed_result,
                                          not_met_if="There is no Export button")],
                            walk=[dict(ref="view-export", scenario="Open the board to export",
                                       interruption="Reopen the board")],
                            link=[dict(source="s1", targets=["export"]),
                                  dict(source="export", targets=["view-export"])])
            return dict(reason="Make the count visible",
                        promise=[dict(ref="count", action="Open the board", result=retained_result,
                                      not_met_if="The display changes from 15")],
                        walk=[dict(ref="see-count", scenario="Read the populated board",
                                   interruption="Reopen the board")],
                        link=[dict(source="s1", targets=["count"]), dict(source="count", targets=["see-count"])],
                        build_order=[dict(outcome="Show the board", stories=["s1"])])
        if kind == "REVIEW":
            return dict(reason="Count board review", findings="One visible board.")
        if kind == "LEAD2-REQUIRED-PROOF":
            return dict(required=list(facts["Promises"]))
        if kind == "LEAD2-LEAN-CHECK":
            workspace = Path(execution["walk"])
            suite = workspace / "checks/walk"
            suite.mkdir(parents=True, exist_ok=True)
            answer = {}
            for ref, row in facts["Required promises"].items():
                expected = "<h1>15</h1>" if row["result"] == retained_result else "<button>Export</button>"
                (suite / row["file"]).write_text(
                    "const fs = require('node:fs'); const check = require('../kit/checker-assert.cjs');\n"
                    "module.exports = async () => {\n"
                    "  await check('setup', () => { if (!fs.existsSync('board.html')) throw Error('Missing board'); });\n"
                    f"  await check('result', () => require('node:assert/strict').ok("
                    f"fs.readFileSync('board.html','utf8').includes({json.dumps(expected)})));\n}};", encoding="utf-8")
                answer[ref] = dict(reason="Check the visible board.", severity="Major")
            return answer
        if kind == "LEAD2-HUNT":
            return dict(note="Visited the board.", probes=[], questions=[])
        if kind == "WORK":
            workspace = Path(execution["cwd"])
            builds.append(gitwork.git(workspace, "rev-parse", "HEAD"))
            if len(builds) == 2:
                assert (workspace / "board.html").read_text() == "<h1>15</h1>"
                assert facts["Owner's change"] == change
                if accepted:
                    assert execution["session"] is None and retained_result in question["prompt"]
            if len(builds) == 3:
                batch, = facts["Repair records"].values()
                finding, = batch["findings"].values()
                assert finding["reproduction"]["assertionOutput"]["outcome"] == "failed"
                assert finding["candidate"] == builds[-1] and finding["promises"]
            (workspace / "board.html").write_text(
                ("<h1>14</h1>" if len(builds) == 2 else "<h1>15</h1>")
                + ("<button>Export</button>" if len(builds) > 1 else ""), encoding="utf-8")
            return dict(outcome="done", note="Board ready", acknowledged=True)
        raise AssertionError(kind)

    class Provider:
        def invoke(self, question, _started):
            if question["kind"] == "WORK":
                if accepted and len(builds) == 1 and question["execution"]["session"]:
                    raise ResumeUnavailable("The previous writer's session expired", False, True)
                return json.dumps(answer(question)), f"writer-{len(builds)}" if accepted else None
            return json.dumps(answer(question)), None

    provider = Provider()

    def initial(item):
        if item["gate"] == "C":
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]
            if not group["id"].startswith(("tile:", "gap:"))
        ])

    def queued(item):
        answer = frontdoor.read_answer(side / "answer.json")
        if answer and answer["request"] == item["request"]:
            return answer
        raise Waiting()

    def drive():
        with closing(Run.reopen(product, provider, queued)) as run:
            row = run.run()
            assert not row.failure, run.store.records("lead2_fault")
            return row

    setup = {"ownerCards": True} if accepted else {}
    with closing(Run(product, tmp_path / "workers", "Keep a count visible.", setup, provider, initial)) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        initial_pins = SpecStore(run.store).pins()
    state = frontdoor.state(str(product))
    first = state["waitingFor"]
    assert all(row["status"] == "passed" for row in state["releaseNotes"]["requiredPromises"].values())
    address = first["request"]
    if not accepted:
        send(address, "ask-change", option="change")
        assert drive().state == "C"
        waiting = frontdoor.state(str(product))["waitingFor"]
        assert waiting["ask"]["groups"][0]["question"] == "What would you like to change in this app?"
        address = waiting["request"]
    if accepted:
        send(address, "accepted-v1", option="approve")
        assert drive().state == "ACCEPTED"
        fresh = subprocess.check_output([sys.executable, "-c", """
from contextlib import closing
import json
from pathlib import Path
import sys
from seldon.shared.frontdoor import state
from seldon.shared.run import Run
with closing(Run.reopen(Path(sys.argv[1]), None, None)) as run:
    assert run.run().state == "ACCEPTED"
print(json.dumps(state(sys.argv[1])))
""", str(product)], env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        address = json.loads(fresh)["releaseApproval"]
        assert drive().state == "ACCEPTED"
        send(address, "keep-trial", words=change)
        assert drive().state == "L2-SPEC"
        discarded = frontdoor.state(str(product))["waitingFor"]["request"]
        send(discarded, "keep-v1", option="keep")
        assert drive().state == "ACCEPTED"
        assert frontdoor.state(str(product))["releaseApproval"] == address

    send(address, "same-owner-reply", words=change)
    assert drive().state == "L2-SPEC"
    offer = frontdoor.state(str(product))["waitingFor"]
    if accepted:
        assert send(address, "same-owner-reply", words=change)["replyReceipt"]
        assert send(discarded, "stale-choice", option="approve")["waitingFor"] == offer
        assert drive().state == "L2-SPEC"
    assert len(builds) == 1 and retained_result in offer["ask"]["proposal"]
    assert changed_result in offer["ask"]["proposal"]
    with closing(Run.reopen(product, None, None)) as run:
        spec = SpecStore(run.store)
        assert spec.snapshot().revision == first["subject"]["lead2_revision"]
        assert run.store.cursor().candidate == first["subject"]["candidate"]
        assert len(spec.proposals()) == (2 if accepted else 1)
    send(offer["request"], "approve-change", option="approve")
    assert drive().state == "C"
    final = frontdoor.state(str(product))
    assert final["waitingFor"]["subject"]["candidate"] != first["subject"]["candidate"]
    assert len(builds) == 3 and builds[1] == first["subject"]["candidate"]
    with closing(Run.reopen(product, None, None)) as run:
        assert not run.store.records("lead2_replay")
        assert SpecStore(run.store).pins() == initial_pins
    assert final["releaseNotes"]["recommendAccept"]
    assert {row["label"] for row in final["releaseNotes"]["requiredPromises"].values()} == {
        retained_result, changed_result}
    assert {row["status"] for row in final["releaseNotes"]["requiredPromises"].values()} == {"passed"}


@pytest.mark.fast
@pytest.mark.parametrize("provider_name", ["codex", "claude"])
def test_provider_works_without_disturbing_desktop(tmp_path, monkeypatch, provider_name):
    """A scripted builder commits through the real provider launch without opening an editor.

    An inherited failing editor catches a missing override; prompt and browser checks protect
    desktop use, which the existing scripted provider journeys do not exercise.
    """
    from seldon.shared import providers

    product = tmp_path / "product"
    product.mkdir()
    gitwork.git(product, "init", "--quiet")
    (product / "item.txt").write_text("work", encoding="utf-8")
    hook = product / ".git/hooks/prepare-commit-msg"
    hook.write_text('#!/bin/sh\nprintf "Scripted work\\n" > "$1"\n', encoding="utf-8")
    hook.chmod(0o755)
    gitwork.git(product, "add", "item.txt")
    monkeypatch.setenv("GIT_EDITOR", "nonexistent-desktop-editor")
    monkeypatch.setenv("BROWSER", "nonexistent-desktop-browser %s")
    native = tmp_path / "native.py"
    native.write_text(
        "import json, subprocess, sys, webbrowser\n"
        "prompt = sys.stdin.read()\n"
        "assert 'The person is using this computer' in prompt\n"
        "assert 'never open files or pages in desktop apps' in prompt\n"
        "assert 'checks/kit/browser.cjs' in prompt and 'save screenshots as evidence' in prompt\n"
        "assert webbrowser.open('https://example.invalid/')\n"
        "subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@local', "
        "'commit'], check=True, timeout=15, capture_output=True)\n"
        + ("print(json.dumps({'type':'result','subtype':'success','result':'done'}))\n"
           if provider_name == "claude" else
           "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'done'}}))\n"
           "print(json.dumps({'type':'turn.completed'}))\n"), encoding="utf-8")
    setup = {"providers": providers.roles(provider_name), provider_name + "Command": [sys.executable, str(native)]}
    calls = tmp_path / "calls"
    question = {"kind": "WORK", "prompt": "Build", "facts": {"Milestone brief": "Build"},
                "schema": {"type": "object"}, "examples": [{"answer": {}}],
                "execution": {"cwd": str(product)}}
    answer, _ = providers.Provider(calls, setup, timeout=30).invoke(question, lambda _: None)
    assert answer == "done"
    assert gitwork.git(product, "log", "-1", "--format=%s") == "Scripted work"


@pytest.mark.fast
def test_fresh_lead_publishes_codex_usage_once_per_call(tmp_path, monkeypatch):
    """Two native resumes report thread lifetime usage through chat and status exactly once."""
    from run_report import call_observations

    from seldon.lead2.build import build_brief
    from seldon.lead2.common import chat
    from seldon.lead2.pages.status_read import status
    from seldon.shared import inference, providers

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    script = tmp_path / "codex.py"
    script.write_text("""\
import json, os, sys, uuid
from pathlib import Path

resuming = sys.argv[2] == 'resume'
thread = sys.argv[3] if resuming else str(uuid.uuid4())
log = Path(os.environ['CODEX_HOME']) / 'sessions' / f'rollout-{thread}.jsonl'
log.parent.mkdir(exist_ok=True)
turn = len(log.read_bytes().splitlines()) if resuming else 0
input_tokens, cached, output = [(120, 80, 9), (220, 150, 15), (280, 195, 22)][turn]
usage = dict(input_tokens=input_tokens, cached_input_tokens=cached, output_tokens=output)
with log.open('a', encoding='utf-8') as file:
    event = dict(payload=dict(type='token_count', info=dict(total_token_usage=usage)))
    file.write(json.dumps(event, separators=(',', ':')) + '\\n')
print(json.dumps(dict(type='thread.started', thread_id=thread)))
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text='{"outcome":"done"}'))))
print(json.dumps(dict(type='turn.completed', usage=usage)))
""", encoding="utf-8")
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(script)]}
    provider = providers.Provider(tmp_path / "calls", setup)
    run = Run(tmp_path / "product", tmp_path / "workers", "Build a small tool.", setup, provider, None)
    try:
        session = None
        threads = []
        for resume in (False, True, True, False):
            question = build_brief.question("WORK", build_brief.WORK, "Build the tool.")
            question["execution"].update(cwd=str(run.project), session=session if resume else None)
            _, answer = inference.call(run.store, provider, question, normalise=build_brief.normalise)
            assert answer["outcome"] == "done"
            session = run.store.records("call_session")[-1][2]["session"]
            threads.append(session)
        assert threads[0] == threads[1] == threads[2] != threads[3]

        fields = ("fresh_input_tokens", "cached_input_tokens", "output_tokens")
        calls = chat.state(run.store, run.store.cursor(), run.project, False)["calls"]
        phase = status(run.store)["timeCost"]["phases"]["build"]
        assert (phase["rounds"], phase["usageMissing"]) == (4, 0)
        assert ([tuple(call["usage"][key] for key in fields) for call in calls],
                tuple(phase[key] for key in fields)) == ([(40, 80, 9), (30, 70, 6), (15, 45, 7), (40, 80, 9)],
                                                         (125, 275, 31))

        records = run.store.records()
        waves, _ = call_observations(records)
        assert waves[1]["freshTokens"] == 156
        resumed = Path(run.store.records("call_started")[1][2]["folder"])
        (resumed / "result.json").unlink()
        waves, _ = call_observations(records, slot=tmp_path)
        assert waves[1]["freshTokens"] is None and waves[1]["usageUnknownCalls"] == 1
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_native_liveness_journey(tmp_path, monkeypatch):
    """A silent writer is recovered once while an active writer can outlive the quiet window."""
    from seldon.shared import inference, providers
    from seldon.lead2.build import build_brief
    from seldon.lead2.common import chat

    home = tmp_path / "native"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    provider_script = home / "provider.py"
    provider_script.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "if 'model_reasoning_summary=\"detailed\"' in sys.argv:\n"
        " print('Unknown field: model_reasoning_summary', file=sys.stderr)\n"
        " raise SystemExit(2)\n"
        "thread = 'cee7ba47-baef-4134-85b4-cd2358eb1de0'\n"
        "def send(**event): print(json.dumps(event), flush=True)\n"
        "send(type='thread.started', thread_id=thread)\n"
        "log = Path(os.environ['CODEX_HOME']) / 'sessions' / ('rollout-' + thread + '.jsonl')\n"
        "log.parent.mkdir(exist_ok=True)\n"
        "def usage(fresh):\n"
        " total = {'input_tokens': fresh + 18, 'cached_input_tokens': 20, 'output_tokens': 2}\n"
        " log.write_text(json.dumps({'payload': {'type':'token_count', "
        "'info':{'total_token_usage':total}}}, separators=(',', ':')) + '\\n')\n"
        "if 'resume' not in sys.argv:\n"
        " usage(12)\n"
        " for _ in range(12):\n"
        "  print('plain output', file=sys.stderr, flush=True)\n"
        "  time.sleep(.22)\n"
        "else:\n"
        " assert sys.argv[sys.argv.index('resume') + 1] == thread\n"
        " assert 'Continue from the existing files' in sys.stdin.read()\n"
        " for _ in range(7):\n"
        "  send(type='item.completed', item={'type':'reasoning'})\n"
        "  time.sleep(.22)\n"
        " usage(19)\n"
        " send(type='item.completed', item={'type':'agent_message','text':json.dumps(dict(outcome='done'))})\n"
        " send(type='turn.completed')\n", encoding="utf-8")
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(provider_script)],
             "lead2SilenceSeconds": {"build": .9}}
    provider = providers.Provider(tmp_path / "calls", setup, timeout=.1)
    run = Run(tmp_path / "product", tmp_path / "workers", "Build a small tool.", setup, provider, None)
    try:
        question = build_brief.question("WORK", build_brief.WORK, "Build the tool.")
        question["execution"]["cwd"] = str(run.project)
        _, answer = inference.call(run.store, provider, question, normalise=build_brief.normalise)
        assert answer["outcome"] == "done"
        first, second = chat.state(run.store, run.store.cursor(), run.project, False)["calls"]
        assert first["frozen"] and not second["frozen"]
        assert [first["freshPlusOutputTokens"], second["freshPlusOutputTokens"]] == [12, 7]
        folders = [Path(row["folder"]) for _, _, row in run.store.records("call_started")]
        initial, resumed = [json.loads((folder / "result.json").read_bytes()) for folder in folders]
        assert initial["reasoningSummaryFallback"]["exitCode"] == 2
        assert b"model_reasoning_summary" in (folders[0] / "summary-rejected-stderr.bin").read_bytes()
        assert resumed["reasoningSummary"] == "unsupported" and "reasoningSummaryFallback" not in resumed
        assert b'"reasoning"' in (folders[1] / "stdout.bin").read_bytes()
        hits = [row for _, _, row in run.store.records("rule_hit")]
        assert {row["ruleId"]: (row["itemId"], row["next"]) for row in hits} == {
            "provider-summary-unsupported": (first["attempt"], "retry-without-summary-setting"),
            "provider-silence": (first["attempt"], "resume-provider-thread"),
        }
        assert len(hits) == 2
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("first", ["bad-schema", "normalise", "auth", "quota", "denied"])
def test_fresh_lead_copilot_recovers_on_the_same_session(tmp_path, monkeypatch, first):
    """A native-shaped Copilot process resumes the same question without losing the run.

    The Codex journeys miss Copilot's structured status and JSONL schema contract. A valid
    tool preamble must not be mistaken for a valid final answer.
    """
    from seldon.lead2.build import build_brief
    from seldon.shared import inference, providers

    native = tmp_path / "copilot.py"
    native.write_text(
        """
import json, sys
from pathlib import Path
first = sys.argv[1]
def flag(name):
    return sys.argv[sys.argv.index(name) + 1]
def send(kind, **data):
    print(json.dumps({"type": kind, "data": data}), flush=True)
resuming = "--resume" in sys.argv
thread = flag("--resume" if resuming else "--session-id")
stdin = sys.stdin.read()
assert "x" * 35000 in stdin and "Required JSON schema" in stdin
assert Path(flag("-C")) == Path.cwd()
record = Path("copilot-session")
if resuming:
    assert record.read_text() == thread
    send("session.resume", sessionId=thread)
else:
    assert not record.exists()
    record.write_text(thread)
    send("session.start", sessionId=thread)
    if first == "quota":
        send("session.error", statusCode=429, message="Account capacity exhausted")
        sys.exit(1)
    if first == "auth":
        send("session.error", statusCode=401, message="Not logged in")
        print("Private path must not appear in chat", file=sys.stderr)
        sys.exit(1)
    if first == "denied":
        send("session.error", statusCode=403, message="Account policy denies access; no usage limit applies")
        print("Private path must not appear in chat", file=sys.stderr)
        sys.exit(1)
send("assistant.message", content='{"outcome": "done"}', toolRequests=[{"name": "read"}])
if first == "bad-schema":
    if not resuming:
        send("assistant.message", content='{"outcome": 23}')
        sys.exit(0)
    assert "answer.outcome: expected string" in stdin
send("assistant.usage", inputTokens=12, outputTokens=4, cacheReadTokens=3)
final = '{"outcome": "done"}'
if first == "normalise":
    assert not resuming
    final = chr(96) * 3 + "json\\n" + final + "\\n" + chr(96) * 3
send("assistant.message", content=final)
print(json.dumps({"type": "result", "sessionId": thread, "exitCode": 0, "usage": {"premiumRequests": 1}}))
""",
        encoding="utf-8",
    )
    setup = {"providers": providers.roles("copilot"), "copilotCommand": [sys.executable, str(native), first]}
    if first == "normalise":
        command = setup.pop("copilotCommand")
        monkeypatch.setattr(providers.copilot, "executable", lambda node: command)
    project = tmp_path / "product"
    provider = providers.Provider(tmp_path / "calls", setup)
    from seldon.shared.schema import obj

    fields = {"outcome": {"type": "string"}}
    if first == "normalise":
        fields["note"] = {"type": "string"}
    question = build_brief.question("WORK", obj(**fields), "Build the tool.", seed="x" * 35000)
    question["execution"]["cwd"] = str(project)
    run = Run(project, tmp_path / "workers", "Build the tool.", setup, provider, None)
    try:
        if first in {"auth", "quota", "denied"}:
            with pytest.raises(providers.ProviderFailure) as paused:
                inference.call(run.store, provider, question)
            assert not paused.value.transient and paused.value.cleanup_verified
            assert paused.value.quota == (first == "quota")
            assert paused.value.pause_reason == {
                "auth": "Copilot sign-in required. Not logged in",
                "quota": "Copilot paused. Account capacity exhausted",
                "denied": "Copilot denied the request: Account policy denies access; no usage limit applies",
            }[first]
            run.close()
            run = Run.reopen(project, provider, None)
        _, answer = inference.call(run.store, provider, question,
                                   normalise=build_brief.normalise if first == "normalise" else None)
        assert answer == ({"outcome": "done", "note": ""} if first == "normalise" else {"outcome": "done"})
        [success] = [row for _, _, row in run.store.records("lead2_call_metric") if row.get("usage")]
        assert success["usage"] == {"fresh_input_tokens": 9, "cached_input_tokens": 3, "output_tokens": 4}
        folder = Path(run.store.records("call_started")[-1][2]["folder"])
        assert json.loads((folder / "result.json").read_bytes())["nativeUsage"] == {"premiumRequests": 1}
        replies = [row for _, _, row in run.store.records("provider_reply")]
        if first == "bad-schema":
            first_reply, corrected = replies
            assert first_reply["schemaErrors"] and corrected["schemaCorrection"]
            assert not corrected["schemaErrors"]
        if first == "normalise":
            [reply] = replies
            assert not reply["schemaCorrection"]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_cli_model_choice_applies_to_next_provider(tmp_path, monkeypatch, capsys):
    """The real CLI confirms the setup, routes mixed native calls and starts a new provider session on change."""
    from seldon.lead2.build import build_brief
    from seldon.lead2.pages import status_page
    from seldon.shared import frontdoor, inference, model_settings, provider_catalog, providers
    from seldon.shared.schema import TEXT, obj

    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "status"))
    native = tmp_path / "native.py"
    native.write_text("""
import json, os, sys
profile = sys.argv[1]
assert "--resume" not in sys.argv
def send(**value):
    print(json.dumps(value), flush=True)
if "--version" in sys.argv:
    print("Fake provider 1")
    sys.exit()
if "login" in sys.argv:
    sys.exit(0)
if "auth" in sys.argv:
    send(loggedIn=False)
    sys.exit()
if "app-server" in sys.argv:
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        if request["method"] == "account/read":
            result = {"account": {"type": "chatgpt"}}
        elif request["method"] == "model/list":
            result = {"data": [{"model": "gpt-6.1-sol", "supportedReasoningEfforts":
                                [{"reasoningEffort": "medium"}]}]}
        else:
            result = {}
        send(jsonrpc="2.0", id=request["id"], result=result)
    sys.exit()
if os.getenv("TEST_SELDON_QUOTA") and profile == "copilot":
    send(type="session.error", data={"statusCode": 429, "message": "Account capacity exhausted"})
    sys.exit(1)
elif profile == "copilot":
    send(type="session.start", data={"sessionId": sys.argv[sys.argv.index("--session-id") + 1]})
    send(type="assistant.message", data={"content": '{"label":"copilot"}'})
else:
    send(type="thread.started", thread_id="codex-thread")
    send(type="turn.started")
    send(type="item.completed", item={"type":"agent_message","text":'{"label":"codex"}'})
    send(type="turn.completed")
""", encoding="utf-8")
    catalog = {
        "codex": dict(installed=True, signedIn=True, verified=True, version="fake",
                      models={"gpt-6.1-sol": ["medium"]}, hint=""),
        "copilot": dict(installed=True, signedIn=True, verified=True, version="fake",
                        models={"gpt-6.1-terra": ["medium"]}, hint=""),
        "claude": dict(installed=True, signedIn=False, verified=False, version="fake",
                       models={}, hint="Run claude auth login to sign in."),
    }
    setup = dict(providers=providers.roles(), providerCatalog=catalog,
                 codexCommand=[sys.executable, str(native), "codex"],
                 copilotCommand=[sys.executable, str(native), "copilot"])
    observed = provider_catalog.discover({**setup, "copilotCommand": None,
                                          "claudeCommand": [sys.executable, str(native), "claude"]})
    assert observed["codex"]["models"] == {"gpt-6.1-sol": ["medium"]}
    assert not observed["copilot"]["installed"]
    assert observed["claude"]["installed"] and not observed["claude"]["signedIn"]
    assert observed["claude"]["hint"] and not observed["claude"]["models"]
    monkeypatch.setattr(providers, "setup_facts", lambda: setup.copy())
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    monkeypatch.setattr(status_page, "links", lambda _: {"statusPage": "http://127.0.0.1:12345/read-only/"})
    project = tmp_path / "product"

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["seldon", *args])
        frontdoor.main()
        return json.loads(capsys.readouterr().out)

    initial = cli("start", "Share a small local roster.", "--folder", str(project))
    assert initial["statusPage"].endswith("/read-only/")
    assert initial["waitingFor"]["gate"] == model_settings.GATE
    picked = {"provider": "codex", "model": "gpt-6.1-sol", "effort": "medium"}
    copilot = {"provider": "copilot", "model": "gpt-6.1-terra", "effort": "medium"}
    cli("models", str(project), "--set", json.dumps(dict(planner=picked, builder=copilot, checker=copilot)))
    side = frontdoor.side(project)
    provider = providers.Provider(side / "calls", setup)
    run = Run.reopen(project, provider, lambda _: frontdoor.read_answer(side / "answer.json"))
    try:
        assert run.step() == "ALIGN"
        assert not run.store.records("attempt") and len(run.store.records("provider_setup")) == 1
        question = build_brief.question("WORK", obj(label=TEXT), "Return your provider label.")
        question["execution"]["cwd"] = str(project)
        planner = {**question, "kind": "LEAD2-STEER"}
        assert inference.call(run.store, provider, planner)[1]["label"] == "codex"
        source, actual = inference.call(run.store, provider, question)
        assert actual["label"] == "copilot"
        attempt = run.store.read(source)["attempt"]
        question["execution"]["session"] = next(row["session"] for _, _, row in run.store.records("call_session")
                                                 if row["attempt"] == attempt)
        cli("models", str(project), "--set", json.dumps(dict(builder=picked)))
        assert inference.call(run.store, provider, question)[1]["label"] == "codex"
        assert [row["provider"]["provider"] for _, _, row in run.store.records("attempt")] == [
            "codex", "copilot", "codex"]
        cli("models", str(project), "--set", json.dumps(dict(planner=copilot)))
        monkeypatch.setenv("TEST_SELDON_QUOTA", "1")
        run.run()
        paused = frontdoor.state(project)["waitingFor"]
        assert paused["gate"] == model_settings.GATE
        assert "planner reached its usage limit" in paused["ask"]["delta"]
        assert [row["id"] for row in paused["ask"]["groups"][0]["options"]] == [
            "recommended", "wait", "other"]
    finally:
        run.close()
    next_run = cli("start", "Start a second roster.", "--folder", str(tmp_path / "next"))
    assert next_run["waitingFor"]["ask"]["modelSetup"]["selected"]["builder"] == picked


@pytest.mark.fast
@pytest.mark.parametrize(("loose_answer", "review_reply", "build_reply"), [
    (False, "button", None), (False, "other", None), (True, None, None),
    (True, "repeat", "ready"), (True, "repeat", "blocked"), (True, "repeat", "capture-feedback"),
    (True, "repeat", "direction-continue"), (True, "repeat", "direction-other"),
    (True, "repeat", "direction-scope"), (True, "repeat", "steer-empty"), (True, "repeat", "no-id"),
    (True, "repeat", "field-only"),
    (True, "repeat", "repeat-empty"),
    (True, "repeat", "stale-direction"), (True, "repeat", "steer-subset"),
    *((True, "repeat", f"exit-{arm}") for arm in (
        "provide", "field", "drop", "other", "progress", "prerequisite", "limit",
    )),
    (True, "limit", "exit-progress"),
    *((True, "repeat", f"status-{arm}") for arm in (
        "env", "env-enabled", "env-field", "env-pass", "env-other", "bounce", "blocked", "cannot", "renamed", "progress",
        "env-split", "focused", "changing", "repeat", "same-approach", "reask",
    )),
    *((True, "repeat", f"envrow-{arm}") for arm in (
        "same-plan", "alone", "unlinked", "field", "repeat", "enabled", "relabel",
    )),
])
def test_fresh_lead_reviewed_spec_journey(tmp_path, monkeypatch, loose_answer, review_reply, build_reply):
    """A stale reply cannot approve a new vision or undo a review repair before B.

    The graph-only journey bypasses kickoff, the provider, displayed options and bind-on-reopen.
    It cannot catch early approval, lost option context, or a trace gap stalling B.
    A review button applies its own edit before B, while Other spends one planner call.
    The fault twin rephrases the same blocker with a fresh ID. The planner's equivalence verdict
    moves it to the B offer instead of sending another review call, even after reopening.
    """
    import asyncio

    from seldon.shared import decisions, frontdoor
    from seldon.lead2.store import SpecStore
    from seldon.lead2.common.views import render_person
    from seldon.shared.providers import render_question

    dream = "Let volunteers share the coat check. Keep receipts usable when the tablet restarts."
    other = ("A volunteer can also hand off to the next shift while a coat is still out. "
             "I'll check the physical label printer later.")
    calls = []
    delivery = "Complete product" if loose_answer and not build_reply else "Check in and recover a coat"
    card_case = not loose_answer and review_reply == "button"
    later_delivery = "Recover claims on a replacement tablet"
    final_delivery = "Look up a lost claim"
    build_order = [delivery, later_delivery, final_delivery] if build_reply else [delivery]
    demos = ["delivery-1", "delivery-2"] if build_reply else ["delivery-1"]
    draft = {"build_order": [dict(outcome="Check in and recover a coat", stories=[])]}
    access = [{"need": "Desk tablet", "supplier": "Volunteer lead", "deferred": False},
              {"id": "field-venue-printer", "need": "Check the label printer at the venue.",
               "supplier": "the venue printer", "stand_in": "Print to a local PDF.", "deferred": True}]
    qualification = "Approve, only if the CSV includes each correction reason."
    review_question = "Where can people claim their coat?"
    counter = "Offer a printed claim lookup beside the existing desk."

    def add(name, kind, **body):
        return {"op": "add", "name": name, "node": {"kind": kind, **body}}

    def link(source, target):
        return {"op": "link", "source": source, "target": target}

    def flat(edits):
        fields = {"person": [], "story": [], "promise": [], "design": [], "interface": [],
                  "check": [], "walk": [], "retire": [], "link": [], "unlink": []}
        links = {}
        for edit in edits:
            if edit["op"] in ("link", "unlink"):
                links.setdefault((edit["op"], edit["source"]), []).append(edit["target"])
            elif edit["op"] == "retire":
                fields["retire"].append(edit["id"])
            else:
                node = edit["node"].copy()
                fields[node.pop("kind")].append({"ref": edit.get("name") or edit["id"], **node})
        for (op, source), targets in links.items():
            fields[op].append(dict(source=source, targets=targets))
        return fields

    def material_question(question, label):
        return dict(question=question, default=label, recommended_means="Show the same record",
                    alternative="Use a separate list", alternative_means="Keep a local log",
                    her_words_quote="", bet_why="The owner has not made this choice.",
                    would_bet_she_picks_default=False,
                    wrong_costly_why="A separate list changes what the shift can see.", wrong_costly=True)

    def fill(story):
        return [
            add("receipt", "promise", action="Claim a coat after restart",
                result="The receipt still finds it", not_met_if="A restart loses the receipt"),
            add("storage", "design",
                decision="Claim storage module: save the claim before showing the receipt",
                reason="Durability", words=other),
            add("claims", "interface", contract="Claim identity persists across shifts and restarts."),
            add("restart", "check", action="Claim restart test: restart after allocating a claim",
                expected="Claim is retrievable"),
            add("handoff", "walk", scenario="Two volunteers see an outstanding claim",
                interruption="The first shift signs out before return"),
            link(story, "$receipt"), link("$receipt", "$storage"), link("$storage", "$claims"),
            link("$claims", "$restart"),
        ]

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-REQUIRED-PROOF":
            return json.dumps(dict(required=list(facts["Promises"])))
        calls.append(kind)
        pending = [q["schema"]]
        while pending:
            field = pending.pop()
            assert not {"anyOf", "oneOf", "allOf", "$ref"} & field.keys()
            pending.extend(field.get("properties", {}).values())
            if "items" in field:
                pending.append(field["items"])
        proposal = facts["Current proposal"]
        prompt, _ = render_question(q)
        assert facts["Owner's words"] == dream and prompt.startswith(dream)
        words = SpecStore(run.store).snapshot().graph.nodes
        assert all(ref not in prompt for ref in words)
        story = next((line.split("]")[0][1:] for line in proposal.splitlines()
                      if '"kind":"story"' in line and "Two shifts share" in line), None)
        if kind == "LEAD2-ALIGN":
            count = calls.count(kind)
            edits, role_refs, sources = [], ["desk"], ["brief"]
            if count == 1:
                edits = [add("desk", "person", role="Volunteer"),
                         add("shift", "person", role="Incoming shift")]
                edits.append(add("handoff", "story", story="Two shifts share and recover outstanding claims"))
                story = "handoff"
                if loose_answer:
                    role_refs.append(story)  # A redundant self-link is discarded before the batch is applied.
            else:
                owner_reply = "Share a live list" if count == 2 else other
                assert facts["Owner's chosen size"] == ("medium" if loose_answer else "small")
                assert owner_reply in facts["Earlier replies"]
                if card_case and count == 2:
                    assert {"groupId": "gap:offline", "optionId": "other",
                            "text": "Keep the last count while Wi-Fi is down."} in facts["Owner map selections by ID"]
                assert any(row["alternative"] == "Use a separate list"
                           for row in facts["Previous questions and options"])
                sources += [block.splitlines()[0] for block in facts["Earlier replies"].split("\n\n")]
                role_refs = []
            questions = [
                material_question("Which list do volunteers use?", "Share a live list"),
                material_question("What if the first shift leaves early?", "Keep the claim open"),
                material_question("How should an interrupted claim look?", "Show the outstanding claim"),
            ]
            questions[2].update(wrong_costly=False, wrong_costly_why="Only the display changes.")
            edits.extend(link(ref, story) for ref in role_refs + sources)
            rows = flat(edits)
            if count == 3 and not loose_answer:
                stack = material_question("Where should claims be stored?", "Keep claims in a local database")
                stack.update(wrong_costly=False, wrong_costly_why="Both choices work on the tablet.")
            answer = dict(reason="A volunteer checks in a coat, hands off the claim, then retrieves it.",
                          **{kind: rows[kind] for kind in ("person", "story", "retire", "link", "unlink")},
                          questions=[questions[count - 1], stack] if count == 3 and not loose_answer
                          else [questions[count - 1]],
                          aligned=count != 2, product_name="Coat desk", size="micro", size_reason="One coat desk")
            if count == 1 and loose_answer:
                return json.dumps({**answer, "build_order": draft["build_order"]})
        elif kind == "LEAD2-STACK":
            revising = calls.count(kind) == 2
            if revising:
                assert "Use PostgreSQL" in facts["Earlier replies"]
            choice = "Use PostgreSQL for claims" if revising else "Keep claims in a local database"
            answer = dict(reason="Keep claims available offline",
                          stack=[dict(ref="database", decision=choice,
                                      reason="Reopen claims without internet", words=dream)],
                          questions=[dict(question="Which database should we use?", recommended="SQLite",
                                          recommended_means="Store on the desk tablet", alternative="Use PostgreSQL",
                                          alternative_means="Use the existing shop server")]
                          if loose_answer and not revising else [])
        elif kind == "LEAD2-SPEC":
            assert '"owner_choice":false' in proposal and "Show the outstanding claim" in proposal
            assert "Use a separate list" not in proposal
            if condition := facts.get("B condition"):
                assert condition == qualification
                assert "build_order" not in q["schema"]["properties"]["answer"]["properties"]
                export = next(line.split("]")[0][1:] for line in proposal.splitlines()
                              if "An export lists each outstanding claim" in line)
                patch = dict(ref=export,
                             result="An export lists each outstanding claim and correction reason",
                             not_met_if="The CSV omits any correction reason.")
                return json.dumps({"answer": dict(reason="Preserve the correction reason",
                                                   amendments=[patch], retire=[story], build_order=[])})
            if resolving := facts.get("Resolve only this review reply"):
                assert resolving == counter and counter in facts["Earlier replies"]
                edits = [add("counter", "design", decision=counter,
                             reason="Owner chose paper", words=counter)]
            else:
                assert ("Use PostgreSQL for claims" if loose_answer else "Keep claims in a local database") in proposal
                edits = fill(story) + [link("$receipt", "$handoff")]
                role = next(line.split("]")[0][1:] for line in proposal.splitlines() if "Volunteer" in line)
                if loose_answer:
                    edits.extend([add("setup", "story", story="A replacement tablet can recover an open claim"),
                              link("brief", "setup"), link(role, "setup"), link("setup", "$receipt"),
                              add("queue", "story", story="An incoming volunteer sees the pickup queue"),
                              link("brief", "queue"), link(role, "queue"),
                              add("handover", "story",
                                  story="An incoming volunteer can find the handover note"),
                              link("brief", "handover"), link(role, "handover"),
                              add("lost", "story", story="A volunteer can look for a lost claim"),
                              link("brief", "lost"), link(role, "lost")])
            order = [{**draft["build_order"][0], "stories": [story, *(
                row["ref"] for row in flat(edits)["story"] if row["ref"] != story)]}]
            if loose_answer and not build_reply:
                order[0]["stories"].append("unknown-story")
            if build_reply:
                for ref, title in (("setup", later_delivery), ("lost", final_delivery)):
                    order[0]["stories"].remove(ref)
                    order.append(dict(outcome=title, stories=[ref]))
            answer = dict(reason="Specify the complete handoff", **flat(edits), build_order=order,
                          mock_content="<h1>Pickup queue</h1><p>3 coats waiting</p>",
                          mockups=[dict(id="queue", label="Queue first", means="Show handoffs at the top",
                                        css="h1 { color: black; }"),
                                   dict(id="lookup", label="Lookup first", means="Lead with receipt lookup",
                                        css="h1 { color: navy; }"),
                                   dict(id="board", label="Board", means="Use a board",
                                        css="h1 { color: maroon; }")],
                          access=access if calls.count(kind) == 1 else [])
            if not resolving:
                for line in proposal.splitlines():
                    if '"owner_choice":false' in line and line.startswith("["):
                        ref, body = line[1:].split("] ", 1)
                        locked = json.loads(body)
                        answer["design"].append({"ref": ref, **{key: locked[key]
                            for key in ("decision", "reason", "words")}})
                        break
                for row in answer["story"]:
                    row.update(core_job=True, core_job_why="An open claim would be lost.",
                               nice=False, nice_why="A volunteer needs this during the shift.")
            if "She asked you to choose the look" in facts:
                answer = {key: [] for key, value in answer.items() if isinstance(value, list)}
                answer.update(reason="Pick the look", pick=dict(id="lookup", reason="Lookup is the desk's busiest job."))
        else:
            assert kind == "REVIEW"
            assert [row["outcome"] for row in facts["Proposed build order"]] == build_order
            assert facts["Proposed access needs"] == access
            assert other in facts["Earlier replies"] and "A restart loses the receipt" in proposal
            if calls.count(kind) > 1:
                gaps = facts["Missing proof links"]
                if calls.count(kind) == 3 and review_reply != "repeat":
                    assert facts["Focus on this unresolved issue"] == "Confirm the queue link after handover."
                    return json.dumps({"answer": dict(reason="Verify queue coverage", findings="Queue is linked.",
                                                       unresolved_issue="")})
                earlier_finding = ("Link the pickup queue to the export." if calls.count(kind) == 2
                                   else "The export still needs a pickup queue reference.")
                assert facts["Focus on this unresolved issue"] == earlier_finding
                assert any("pickup queue" in gap for gap in gaps)
                assert "An export lists each outstanding claim" in proposal
                queue = next(line.split("]")[0][1:] for line in proposal.splitlines()
                             if "pickup queue" in line)
                export = next(line.split("]")[0][1:] for line in proposal.splitlines()
                              if "An export lists each outstanding claim" in line)
                if review_reply == "limit":
                    assert "Earlier attempts" in facts
                    return json.dumps({"answer": dict(reason="Review is limited", findings="Queue review stopped.",
                        retry=[dict(id="pickup-export", different=False, reason="Queue review needs real receipts.",
                                    owner_need="Provide anonymized receipts.", environment_bound=False)])})
                return json.dumps({"answer": dict(reason="Link the queue", findings="One story gap remains.",
                    unresolved_issue=("The export still needs a pickup queue reference." if review_reply == "repeat"
                                      else "Confirm the queue link after handover."),
                    finding_id="handover-link", same_as_previous=review_reply == "repeat",
                    link=[] if review_reply == "repeat" else [dict(source=queue, targets=[export])])})
            walk = next(line.split("]")[0][1:] for line in proposal.splitlines() if '"kind":"walk"' in line)
            edits = [{"op": "amend", "id": walk, "node": {
                "kind": "walk", "scenario": "Two volunteers recover a claim and return the coat",
                "interruption": "Restart the tablet before the second shift scans the receipt",
            }}]
            promise = next(line for line in proposal.splitlines() if '"kind":"promise"' in line)
            ref, body = promise.split("] ", 1)
            node = json.loads(body)
            design = next(line.split("]")[0][1:] for line in proposal.splitlines()
                          if "Claim storage module" in line)
            if loose_answer:
                node["result"] = "The next shift finds the same outstanding coat after restart"
                edits.append({"op": "amend", "id": ref[1:], "node": node})
                edits.extend([add("export", "promise", action="Export outstanding claims",
                                  result="An export lists each outstanding claim",
                                  not_met_if="A claim is absent"),
                              link(story, "export"), link(design, walk)])
            else:
                node["result"] = "The receipt still finds it after a restart"
                edits.append({"op": "amend", "id": ref[1:], "node": node})
                for format_, label in (("print", "export"), ("screen", "screen"), ("CSV", "csv")):
                    edits.extend([add(label, "promise", action=f"Open the claims {format_} output",
                                      result=f"Claims {format_} — pickup time and claim ID, {format_} rows",
                                      not_met_if="An outstanding claim is omitted"), link(story, label)])
                edits.append({**link(ref[1:], design), "op": "unlink"})
            edits.append(link(ref[1:], walk))
            role = next(line.split("]")[0][1:] for line in proposal.splitlines() if "Incoming shift" in line)
            edits.append(link(role, story))
            if loose_answer:
                default = next(line.split("]")[0][1:] for line in proposal.splitlines()
                               if "Show the outstanding claim" in line and '"kind":"design"' in line)
                edits.append({"op": "retire", "id": default})
            answer = dict(reason="Exercise the original restart constraint", build_order=[], questions=[],
                          findings="The walk misses a tablet restart while the claim is still out.",
                          unresolved_issue="Link the pickup queue to the export." if loose_answer else "",
                          finding_id="pickup-export" if loose_answer else "",
                          replaces=[{"source": ref[1:], "targets": ["export"] if loose_answer
                                     else ["export", "screen", "csv"]}],
                          **flat(edits))
            if review_reply in {"button", "other"}:
                answer["questions"] = [dict(id="claim-desk", question=review_question,
                                            recommended_id="original", alternative_id="either", recommended="Local",
                                            recommended_means="Keep claims at their original desk.",
                                            alternative="Local",
                                            alternative_means="Let both desks claim coats.")]
                options = (("original", "at the original desk"), ("either", "at either desk"))
                answer["option_promise"] = [
                    dict(option_id=option, ref=ref[1:], title="", action=node["action"],
                         result=f"The receipt still finds it {place} after a restart", not_met_if=node["not_met_if"])
                    for option, place in options
                ]
        fields = q["schema"]["properties"]["answer"]["properties"]
        if "map" in fields:
            answer["map"] = card_map()
            answer["map"]["outOfScope"].append({"id": "private", "label": "C:/private/venue.txt"})
        if "delivery_prices" in fields:
            answer["delivery_prices"] = [
                {"story": story, "price": {"text": "One local restart check", "estimated": True}}]
        return json.dumps({"answer": answer})

    class Planner:
        previous = None

        def invoke(self, question, _):
            if question["execution"]["session"]:
                assert question["execution"]["session"] == "coat-planner"
                assert "unknown-claim" in question["prompt"] and "declared IDs" in question["prompt"]
                return json.dumps({"answer": {
                    "changes": [{"field": "link", "id": f"link:{len(self.previous['link'])}", "value": None}],
                    "correction_note": "Removed a duplicate role link with a mistyped ID.",
                }}), "coat-planner"
            raw = provider(question)
            if loose_answer and calls == ["LEAD2-ALIGN"]:
                self.previous = json.loads(raw)
                self.previous["link"].append({"source": "desk", "targets": ["unknown-claim"]})
                return json.dumps(self.previous), "coat-planner"
            return raw, "coat-planner"

    product = tmp_path / "product"
    with monkeypatch.context() as scoped:
        from seldon.lead2.pages import status_page

        scoped.setattr(frontdoor, "spawn", frontdoor.state)
        scoped.setattr(status_page, "links", lambda _: {})
        if card_case:
            scoped.setenv("SELDON_ON", "cards")
        started = asyncio.run(frontdoor.server(lambda: {
            "scriptedUser": True, "userOrigin": "scripted journey",
        }).call_tool("start", {"dream": dream, "folder": str(product)}))
        assert not started.is_error, started
    run = Run.reopen(product, Planner(), None)
    run.user = lambda _: (_ for _ in ()).throw(decisions.Waiting())
    initial_commit = run.store.cursor().candidate
    try:
        def reply(name, *selected, words=None):
            displayed = frontdoor.state(product)["waitingFor"]
            envelope = {"request": displayed["request"], "replyId": name,
                        "selections": [dict(groupId=key, optionId=option, **extra)
                                       for key, option, extra in selected]}
            if words is not None:
                # Use the chat tool to prove that grouped ingress preserves both selection and exact words.
                side = frontdoor.side(product)
                side.mkdir(exist_ok=True)
                if card_case and name == "list":
                    sent = card_tool("answer", run=str(product), **envelope, words=words)
                    assert sent["status"] == "submitted"
                    run.user = lambda request: owner_cards.deliver(run.store, request)
                    return displayed
                result = asyncio.run(frontdoor.server().call_tool(
                    "answer", {"run": str(product), **envelope, "words": words},
                ))
                assert not result.is_error, result
                if name == "list":
                    returned = json.loads(result.content[0].text)
                    assert returned["waitingFor"] is None and "round 2" in returned["reason"]
                run.user = lambda _: frontdoor.read_answer(side / "answer.json")
            else:
                run.user = lambda _: envelope
            return displayed

        assert run.step() == "A"
        spec = SpecStore(run.store)
        assert not spec.pins()  # Planner recommended alignment in the first round.
        if card_case:
            from seldon.lead2.pages.status_read import status as read_pane
            from seldon.shared import owner_cards

            with monkeypatch.context() as scoped:
                scoped.setenv("SELDON_ON", "cards")
                scoped.setenv("SELDON_HOME", str(tmp_path / "settings"))
                app = frontdoor.server()

                def card_tool(name, **kwargs):
                    result = asyncio.run(app.call_tool(name, kwargs))
                    assert not result.is_error
                    return result.structured_content

                before = card_tool("state", run=str(product))
                offer = before["card"]
                assert offer["kind"] == "map" and offer["map"]["gaps"][0]["id"] == "offline"
                pane_map = read_pane(run.store)["dreamMap"]
                assert pane_map["svg"] == offer["map"]["grid"]
                assert pane_map["outOfScope"] == offer["map"]["outOfScope"] == [
                    {"id": "pay", "label": "Payments"}, {"id": "private", "label": "[local reference]"}]
                before_layout = run.store.records()
                assert card_tool("card_layout", run=offer["run"], layout="four") == {"layout": "four"}
                assert card_tool("state", run=offer["run"])["living"]["layout"] == "four"
                assert run.store.records() == before_layout
                result = card_tool("answer", run=offer["run"], request=offer["request"], replyId="confirmed-tile",
                                   selections=[{"groupId": "tile:check", "optionId": "right"}])
                assert result["status"] == "submitted"
                run.user = lambda request: owner_cards.deliver(run.store, request)
                assert run.step() == "A"
                renewed = card_tool("state", run=offer["run"])["card"]
                assert renewed["request"] != offer["request"]
                assert renewed["retained"][0]["optionId"] == "right"
        gap = (("gap:offline", "other", {"text": "Keep the last count while Wi-Fi is down."}),) if card_case else ()
        first = reply("list", ("q1", "o1", {}), ("size", "medium" if loose_answer else "small", {}), *gap,
                      words="Share a live list")
        assert first["ask"]["groups"][0]["options"][-1]["label"] == "Other"
        assert [o["label"] for o in first["ask"]["groups"][0]["options"]] == [
            "Share a live list", "Use a separate list", "Other"]
        assert first["ask"]["delta"].startswith("A volunteer checks in a coat")
        assert sum(g["id"] == "size" for g in first["ask"]["groups"]) == 1
        assert "build_order" not in run.store.read(run.store.cursor().vision)["answer"]
        if loose_answer:
            assert run.store.records("lead2_correction")[-1][2]["note"] == (
                "Removed a duplicate role link with a mistyped ID.")
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        second = reply("handoff", ("round", "other", {"text": other}))
        assert all(g["id"] != "size" for g in second["ask"]["groups"])
        stale_user = run.user
        assert run.step() == "ALIGN"  # The simultaneous request for a change must be folded first.
        assert other in render_person(spec)
        assert run.step() == "A"
        run.close()

        run = Run.reopen(product, provider, stale_user)
        spec = SpecStore(run.store)
        with pytest.raises(decisions.Waiting):
            run.step()
        assert not spec.pins()
        a = reply("vision lock", ("round", "approve", {}))
        assert [g["id"] for g in a["ask"]["groups"] if not g["id"].startswith(("tile:", "gap:"))] == ["round"]
        assert a["subject"]["size"] == ("medium" if loose_answer else "small")
        assert run.step() == ("L2-STACK" if loose_answer else "L2-SPEC")
        run.close()
        run = Run.reopen(product, provider, stale_user)
        spec = SpecStore(run.store)
        if loose_answer:
            assert run.step() == "L2-STACK"
            with pytest.raises(decisions.Waiting):
                run.step()
            stack = reply("change stack", ("q1", "o2", {}), ("round", "approve", {}))
            assert stack["ask"]["groups"][0]["options"][0]["label"] == "SQLite"
            assert run.step() == "L2-STACK" and run.step() == "L2-STACK"
            stack = reply("stack", ("round", "approve", {}))
            assert stack["gate"] == "Stack" and "Reopen claims without internet" in stack["ask"]["proposal"]
            assert run.step() == "L2-SPEC"
        assert run.step() == "L2-SPEC"
        mockup = reply("visual", ("mockup", "choose", {}))
        assert mockup["gate"] == "Mockups"
        assert run.step() == "L2-SPEC"  # She asked Seldon to choose: the planner picks and says why.
        assert run.step() == "L2-REVIEW"
        approved = run.store.records("lead2_approved_mock")[-1][2]
        assert approved["label"] == "Lookup first" and approved["reason"] == "Lookup is the desk's busiest job."
        assert "Lookup first" in render_person(spec, detailed=True)
        if loose_answer:
            current = frontdoor.state(product, full_spec=True)
            assert current["waitingFor"] is None
            assert "A replacement tablet can recover an open claim" in current["spec"]
        pinned = spec.snapshot(spec.pins()["A"])
        assert pinned.parent == a["subject"]["lead2_revision"]
        assert any(n.get("owner_choice") is False and "Show the outstanding claim" in n["decision"]
                   for n in pinned.graph.nodes.values())
        assert run.step() == "L2-REVIEW"
        if not loose_answer:
            if review_reply == "button":
                choice = reply("where", ("claim-desk", "either", {}))
                assert [(o["id"], o["label"]) for o in choice["ask"]["groups"][0]["options"][:2]] == [
                    ("original", "Local"), ("either", "Local")]
                assert "at either desk" in choice["ask"]["groups"][0]["options"][1]["means"]
                assert run.step() == "B"
                assert "The receipt still finds it at either desk" in render_person(spec)
                assert "at the original desk" not in render_person(spec)
            else:
                reply("where", ("claim-desk", "other", {"text": counter}))
                assert run.step() == "L2-REVIEW"
                assert run.step() == "B"
                assert counter in render_person(spec, detailed=True)
        else:
            if review_reply in {"repeat", "limit"}:
                run.close()
                run = Run.reopen(product, provider, stale_user)
                spec = SpecStore(run.store)
            else:
                assert run.step() == "L2-REVIEW"
            if review_reply == "repeat":
                assert run.step() == "L2-REVIEW"
                assert run.step() == "L2-REVIEW"
                repeated_offer = reply("record review limit", ("round", "report", {}))
                assert repeated_offer["gate"] == "Repeated work"
                assert "Attempt 3" in repeated_offer["ask"]["proposal"]
            assert run.step() == "B"
        assert run.step() == "B"
        offered = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
        assert f"1. {delivery}" in offered and "1. 1." not in offered
        assert "### Demonstrations\nNone selected." in offered
        assert "Desk tablet — Volunteer lead" in offered
        assert "field-venue-printer: Check the label printer at the venue. — Field check after delivery" in offered
        assert "Requires the venue printer. Local check: Print to a local PDF." in offered
        if review_reply == "repeat":
            assert frontdoor.state(product)["waitingFor"]["ask"]["delta"] == (
                "The export still needs a pickup queue reference.")
        assert "field-1: Desk tablet — Volunteer lead" in offered
        if not loose_answer:
            assert "Keep claims in a local database" in offered.split("### Assumptions")[1]
            for result in ("CSV rows", "print rows", "screen rows"):
                assert f"pickup time and claim ID, {result}" in offered
        assert "### Trace gaps" in offered
        assert ("Story has no promise linked yet" if loose_answer else "Promise has no design yet") in offered
        if loose_answer:
            original_graph = spec.snapshot().graph
            original = reply("condition", ("round", "approve", {}), words=qualification)
            assert run.step() == "L2-SPEC" and "B" not in spec.pins()
            assert run.step() == "B" and run.step() == "B"
            revised = frontdoor.state(product)["waitingFor"]
            assert revised["request"] != original["request"]
            summary = revised["ask"]["proposal"]
            assert "### Changes since the last offer" in summary and qualification in summary
            assert "The CSV omits any correction reason" in summary
            assert "Desk tablet — Volunteer lead" in summary
            assert "field-venue-printer: Check the label printer at the venue." in summary
            assert "Story has no promise linked yet: A volunteer can look for a lost claim" in summary
            updated = spec.snapshot().graph
            changed = [ref for ref, node in original_graph.nodes.items() if node != updated.nodes[ref]]
            assert len(changed) == 1
            assert "An export lists each outstanding claim" in updated.nodes[changed[0]]["result"]
            assert original_graph.links == updated.links
        b = reply("demo", *((ref, "show", {}) for ref in demos))
        groups = {g["id"]: g for g in b["ask"]["groups"]}
        assert groups["delivery-1"]["default"] == "skip"
        assert ("delivery-2" in groups) == bool(build_reply)
        assert "1. Check in" not in groups["delivery-1"]["question"]
        assert "Restart the tablet before the second shift scans the receipt" not in b["ask"]["proposal"]
        assert "### Local proof" in b["ask"]["proposal"] and "Claim restart test" in b["ask"]["proposal"]
        full = frontdoor.state(product, full_spec=True)
        assert "Restart the tablet before the second shift scans the receipt" in full["spec"]
        assert "Claim storage module" in full["spec"] and "Claim restart test" in full["spec"]
        assert [row["outcome"] for row in full["buildOrder"]] == build_order
        expected_result = "omits any correction reason" if loose_answer else "The receipt still finds it"
        assert expected_result in b["ask"]["proposal"]
        assert delivery in b["ask"]["proposal"]
        assert run.step() == "B"
        assert "B" not in spec.pins()
        story = next(key for key in groups if key.startswith("priority-"))
        assert groups[story]["default"] == "must"
        if card_case:
            from seldon.shared import owner_cards

            waiting = frontdoor.state(product)["waitingFor"]
            with monkeypatch.context() as scoped:
                scoped.setattr("seldon.lead2.pages.status_page.links", lambda _: {})
                scoped.delenv("SELDON_ON", raising=False)
                plain = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
                assert json.loads(plain.content[0].text) == frontdoor.state(product)
            monkeypatch.setenv("SELDON_ON", "cards")
            app = frontdoor.server()

            def call(name, **kwargs):
                result = asyncio.run(app.call_tool(name, kwargs))
                assert not result.is_error
                return result.structured_content

            shown = call("state", run=str(product))["card"]
            assert shown["request"] == waiting["request"] and shown["subject"]["plan"] == waiting["subject"]["plan"]
            assert shown["proposal"] == waiting["ask"]["proposal"]
            assert shown["prices"][0]["estimated"] and shown["prices"][0]["text"] == "One local restart check"
            assert [[o["id"] for o in g["options"]] for g in shown["groups"]] == [
                [o["id"] for o in g["options"]] for g in waiting["ask"]["groups"]]
            args = dict(run=shown["run"], request=shown["request"], replyId="spec lock", selections=[
                {"groupId": "round", "optionId": "approve"}, {"groupId": story, "optionId": "should"}])
            submitted = call("answer", **args)
            assert submitted["status"] == "submitted"
            assert call("answer", **args) == submitted
            competing = call("answer", run=str(product), request=shown["request"],
                             replyId="competing chat answer", words="Hold the plan.")
            assert competing["id"] == submitted["id"] and competing["status"] == "occupied"
            run.user = lambda request: owner_cards.deliver(run.store, request)
        else:
            waiting = reply("spec lock", ("round", "approve", {}), (story, "should", {}))
        assert expected_result in waiting["ask"]["proposal"]
        assert waiting["ask"]["retained"][0]["label"] == "Show me this working"
        assert "### Demonstrations\n- Delivery 1" in waiting["ask"]["proposal"]
        assert run.step() == "L2-READY"
        if card_case:
            recorded = call("answer", **args)
            assert recorded["id"] == submitted["id"] and recorded["disposition"] == "approve"
            assert call("state", run=shown["run"], request=shown["request"])["receipt"] == recorded
            before_stale = run.store.records()
            assert call("answer", **{**args, "replyId": "late click"})["status"] == "stale"
            assert run.store.records() == before_stale
            assert len([row for _, _, row in run.store.records("user_words")
                        if row["request"] == shown["request"]]) == 1
        cursor = run.store.cursor()
        run.close()
        assert cursor.state == "L2-READY"
        receipt = run.store.read(cursor.B)
        assert receipt["demonstrations"] == demos
        assert receipt["scripted"] is True and receipt["request"] == waiting["request"]
        assert spec.pins()["B"] > b["subject"]["lead2_revision"] > spec.pins()["A"]
        assert spec.snapshot(spec.pins()["B"]).graph.nodes[story.removeprefix("priority-")]["priority"] == "should"
        assert any(n.get("owner_choice") is False and "Show the outstanding claim" in n["decision"]
                   for n in spec.snapshot(spec.pins()["B"]).graph.nodes.values())
        assert run.store.read(receipt["userWords"])["selections"] == [
            {"groupId": "round", "optionId": "approve"}, {"groupId": story, "optionId": "should"}]
        status = frontdoor.state(product)
        assert status["status"] == "PAUSED"
        assert status["build"]["stage"] == "building"
        assert status["controller"] == "idle"
        assert status["approvedSpec"]["revision"] == spec.pins()["B"]
        assert status["approvedSpec"]["buildOrder"] == full["buildOrder"]
        assert status["approvedSpec"]["accessNeeds"] == access
        from seldon.lead2.pages.status_read import status as read_pane

        pane = read_pane(run.store)
        latest = pane["frames"][-1]
        assert pane["frames"][-2]["activity"] == "Plan approved at B"
        assert latest["activity"] == "Ready to build" and latest["chunk"] == delivery
        # The revised export still appears in the approved trace after the conditional B loop.
        assert any(expected_result in row["feature"]["text"] for row in pane["trace"][latest["revision"]])
        assert gitwork.git(product, "rev-parse", "HEAD") == initial_commit
        expected_calls = ["REVIEW", "REVIEW"] if loose_answer else ["REVIEW"]
        if loose_answer:
            expected_calls += ([] if review_reply == "limit" else ["REVIEW"]) + ["LEAD2-SPEC"]
        if review_reply == "other":
            expected_calls.append("LEAD2-SPEC")
        if loose_answer and not build_reply:
            assert any("unknown-story" in reason for _, _, row in run.store.records("lead2_correction")
                       for reason in row["remaining"])
        assert not any("editable design ID" in reason for _, _, row in run.store.records("lead2_correction")
                       for reason in row["remaining"])
        assert calls == ["LEAD2-ALIGN"] * 3 + ["LEAD2-STACK"] * (2 if loose_answer else 0) + [
            "LEAD2-SPEC", "LEAD2-SPEC", *expected_calls]  # The second picks the look for her.
        if build_reply and build_reply.startswith("envrow-"):
            _environment_item_identity_journey(product, build_reply.removeprefix("envrow-"), monkeypatch)
        elif build_reply and build_reply.startswith("status-"):
            _build_item_status_journey(product, build_reply.removeprefix("status-"), monkeypatch)
        elif build_reply and build_reply.startswith("exit-"):
            _build_exit_journey(product, build_reply.removeprefix("exit-"))
            if review_reply == "limit":
                c = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
                assert "Queue review needs real receipts." in c
        elif build_reply == "repeat-empty":
            _hold_unchanged_coat_delivery(product)
        elif build_reply and build_reply not in {"ready", "blocked", "capture-feedback", "field-only"}:
            _recover_blocked_coat_delivery(product, monkeypatch, build_reply)
        elif build_reply == "field-only":
            calls = []

            class FieldProvider:
                def invoke(self, question, _):
                    calls.append(question["kind"])
                    if len(calls) == 1:
                        return json.dumps(dict(outcome="partial", acknowledged=True, remaining=[],
                                               note="Local process recovery passed. The printer is off-site.",
                                               field_checks=[dict(id="field-venue-printer",
                                                   check="Try the real printer", why="Off-site")])), "worker"
                    assert question["facts"]["Local work"] == {}
                    return json.dumps(dict(disposition="walk")), "planner"

            run.close()
            reopened = Run.reopen(product, FieldProvider(), None)
            try:
                assert reopened.step() == "L2-READY"
                assert reopened.step() == "L2-WALK"
                assert calls == ["WORK", "LEAD2-STEER"]
                (_, _, target), = reopened.store.records("lead2_walk_target")
                assert target["fieldOnly"] and reopened.store.read(target["delivery"])["outcome"] == "partial"
                assert reopened.store.read(target["delivery"])["field_checks"][0]["id"] == "field-venue-printer"
            finally:
                reopened.close()
        elif build_reply:
            _walk_selected_coat_delivery(product, tmp_path, monkeypatch, later_delivery, build_reply)
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("unknown", [False, True], ids=["amend-and-add", "absent-agreed-ref"])
def test_spec_correction_addresses_journey(tmp_path, monkeypatch, unknown):
    """A SPEC retry can repair a named draft row while preserving the A agreement.

    The older ALIGN retry removes a positional link. It never sends a draft-local
    story ref or distinguishes it from an agreed story omitted from the draft.
    """
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    agreed = {"done": "Mark a chore complete", "undo": "Undo a completion before the next turn"}
    amended = "Recover the same rotation after restarting midway through a turn"
    added = "Export completed chores for the week"
    draft_stories = {
        "s1": "", "s3": "See the next person", "s4": "Skip an absent person",
        "s5": "Find the household history", "s6": "Recover the rotation after restart",
    }
    correction_facts = {}
    absent = None
    correction_retries = []

    def story(ref, behavior):
        return dict(ref=ref, story=behavior, title="", core_job=True, core_job_why="Part of the rotation",
                    nice=False, nice_why="")

    def delivery(refs):
        return dict(outcome="Run the household rotation", stories=refs)

    class Planner:
        def invoke(self, question, _):
            nonlocal absent
            kind = question["kind"]
            if question["execution"]["session"]:
                assert kind == "LEAD2-SPEC"
                correction_facts.update(question["facts"])
                assert "Earlier attempts" in question["facts"]
                changes = [
                    dict(field="retire", id="retire:1", value=None),
                    dict(field="story", id="s6", value=story("s6", amended)),
                    (dict(field="story", id="s2", value=story("s2", absent)) if unknown
                     else dict(field="story", id="", value=story("s7", added))),
                    dict(field="build_order", id="build_order:1", value=delivery(["s2", *draft_stories, "s7"])),
                ]
                answer = dict(changes=changes, correction_note="")
            elif kind == "LEAD2-ALIGN":
                answer = dict(reason="Share chore turns", aligned=True, product_name="Chore rotation",
                              size="small", size_reason="One household", idea_sentence=[1],
                              story=[dict(ref=ref, story=body, title="") for ref, body in agreed.items()],
                              link=[dict(source="brief", targets=["done", "undo"])])
            elif kind == "LEAD2-SPEC":
                if unknown and "Earlier attempts" in question["facts"]:
                    correction_retries.append(question["facts"]["Earlier attempts"])
                # The persisted A graph assigns call-local handles in ID order.
                rows = question["facts"]["Current proposal"].splitlines()
                current = {line[1:3]: json.loads(line.split("] ", 1)[1])["story"]
                           for line in rows if line.startswith(("[s1] ", "[s2] "))}
                draft_stories["s1"], absent = current["s1"], current["s2"]
                answer = dict(reason="Plan the rotation", retire=["s2"],
                              story=[story(ref, behavior) for ref, behavior in draft_stories.items()],
                              build_order=[delivery(list(draft_stories))])
            elif kind == "LEAD2-REQUIRED-PROOF":
                return json.dumps(dict(required=list(question["facts"]["Promises"]))), "independent-checker"
            else:
                assert kind == "REVIEW"
                answer = dict(reason="Review the rotation", findings="The agreed stories remain in the plan.")
            return json.dumps({"answer": answer}), "rotation-planner"

    def user(request):
        return dict(request=request["request"], replyId=request["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in request["ask"]["groups"]
        ])

    product = tmp_path / "product"
    run = Run(product, tmp_path / "workers", "Share a chore rotation and allow undo.", {"scriptedUser": True},
              Planner(), user)
    try:
        assert run.step() == "A"
        assert run.step() == "L2-SPEC"
        spec = SpecStore(run.store)
        approved = spec.snapshot(spec.pins()["A"])

        if unknown:
            assert run.step() == "L2-SPEC"
            first, rejected = [row for _, _, row in run.store.records("consumption_failure")][:2]
            assert first["field"] == "retire"
            assert rejected["field"] == "story" and "s2" in rejected["reason"]
            from seldon.shared.decisions import Waiting
            for _ in range(2):
                try:
                    run.step()
                except Waiting:
                    break
            offer = frontdoor.state(product)["waitingFor"]
            assert offer["gate"] == "Repeated work"
            assert "draft:retire" in offer["ask"]["proposal"] and "draft:story" in offer["ask"]["proposal"]
            assert set(offer["subject"]["loop_issues"]) == {"draft:retire"}
            (hit,) = [row for _, _, row in run.store.records("rule_hit")
                      if row["ruleId"] == "planning-correction-attempts"]
            assert (hit["itemId"], hit["count"], hit["request"]) == ("draft:retire", 3, offer["request"])
            assert "Attempt 2" in offer["ask"]["proposal"] and correction_retries
            assert spec.snapshot().revision == approved.revision
            assert run.store.cursor().B is None
        else:
            assert run.step() == "L2-REVIEW"
            rejected, = [row for _, _, row in run.store.records("consumption_failure")]
            assert rejected["field"] == "retire"
            assert run.step() == "B"
            assert run.step() == "B"
            assert run.step() == "L2-READY"
            graph = spec.snapshot(spec.pins()["B"]).graph
            assert all(graph.nodes[ref] == node for ref, node in approved.graph.nodes.items()
                       if node["kind"] == "story")
            assert {node["story"] for node in graph.nodes.values() if node["kind"] == "story"} == {
                absent, amended, added, *(body for ref, body in draft_stories.items() if ref != "s6"),
            }
            plan_ref = run.store.read(run.store.cursor().B)["subject"]["plan"]
            order, = run.store.read(plan_ref)["build_order"]
            assert set(order["stories"]) == {ref for ref, node in graph.nodes.items() if node["kind"] == "story"}

        addresses = correction_facts["Rejected draft addresses"]
        assert addresses["story"] == list(draft_stories)
        assert addresses["build_order"] == ["build_order:1"]
        assert all(body not in json.dumps(addresses) for body in (*draft_stories.values(), absent))
    finally:
        run.close()


def _recover_blocked_coat_delivery(product, monkeypatch, arm):
    """A blocked return stays open until the same builder acts on owner direction."""
    import asyncio
    from contextlib import closing

    from mcp.server.mcpserver.exceptions import ToolError

    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    work_id = "" if arm == "no-id" else "work-claim"
    check = "Recover the coat from its receipt."
    blocked = dict(outcome="blocked", acknowledged=True, remaining=[dict(id=work_id, check=check)],
                   note="The local receipt lookup fails.")
    other_work = {"work-tablet": "Recover the tablet's count after restart."}
    if arm in {"steer-subset", "stale-direction"}:
        blocked["remaining"].extend(dict(id=key, check=text) for key, text in other_work.items())
    local = {row["id"]: row["check"] for row in blocked["remaining"] if row["id"]}
    guidance = "Use the receipt index to find the matching coat."
    lan = "Use the shared receipt index over the LAN."
    changed_result = "The shift export includes each outstanding claim and its storage rail"
    builds, steering, walked = [], [], []
    expected_work = None
    approved_revision = None

    def held(store, ref, revision):
        cursor = store.cursor()
        assert (cursor.state, cursor.B, cursor.candidate, cursor.leadReturn) == (
            "L2-READY", original.B, original.candidate, ref,
        )
        assert SpecStore(store).snapshot().revision == revision
        returns = store.records("lead2_return")
        assert all(row["outcome"] == "blocked" and not row.get("handoff") for _, _, row in returns)
        assert store.read(ref)["remaining"] == blocked["remaining"]
        assert not (store.records("lead2_demo_point") or store.records("lead2_walk_target")
                    or store.records("lead2_fault") or walked)

    class Provider:
        def invoke(self, question, _):
            kind, facts, execution = question["kind"], question["facts"], question["execution"]
            if kind == "LEAD2-STEER":
                steering.append(question)
                assert facts["Local work"] == local
                if arm == "steer-subset":
                    return json.dumps(dict(disposition="continue", open_work_ids=["work-tablet"])), "coat-steerer"
                owner_question = {} if arm in {"steer-empty", "no-id"} else dict(
                    field_id="", question="How should we handle receipt recovery?",
                    recommended="Local", recommended_means="Use the receipt index on this tablet.",
                    alternative="Local", alternative_means=lan,
                )
                assert "What remains locally, and what decision, if any, do you need?" in question["prompt"]
                ids = ["work-retired"] if arm == "stale-direction" else []
                return json.dumps(dict(disposition="ask", open_work_ids=ids, owner_question=owner_question)), (
                    "coat-steerer")
            if kind == "WORK":
                workspace = Path(execution["cwd"])
                claim = workspace / "claim.txt"
                builds.append(question)
                if len(builds) == 1:
                    claim.write_text("Receipt missing", encoding="utf-8")
                    return json.dumps(blocked), "coat-builder"
                assert len(builds) == 2 and execution["session"] == "coat-builder"
                if arm == "steer-subset":
                    assert facts["Local work to finish"] == "work-tablet: Recover the tablet's count after restart."
                    claim.write_text("Coat recovered", encoding="utf-8")
                    return json.dumps(dict(outcome="done", acknowledged=True)), "coat-builder"
                assert gitwork.git(workspace, "rev-parse", "HEAD") == original.candidate
                assert facts["Delivery references"] == builds[0]["facts"]["Delivery references"]
                assert facts["Chosen demo references"] == builds[0]["facts"]["Chosen demo references"]
                assert execution["revision"] == (approved_revision or revision)
                with frontdoor.opened(product) as store:
                    held(store, original.leadReturn, approved_revision or revision)
                if approved_revision:
                    assert changed_result in "\n".join(facts["Accepted changes since your last acknowledgement"])
                    return json.dumps({**blocked, "acknowledged": False}), "coat-builder"
                if work_id:
                    assert facts["Local work to finish"] == "\n".join(
                        f"{key}: {text}\n{expected_work}" for key, text in local.items()
                    )
                else:
                    assert facts["Owner's build direction"] == expected_work
                assert "Accepted changes since your last acknowledgement" not in facts
                claim.write_text("Coat recovered", encoding="utf-8")
                return json.dumps(dict(outcome="done", acknowledged=True)), "coat-builder"
            if kind == "LEAD2-HUNT":
                assert (Path(execution["walk"]) / "claim.txt").read_text(encoding="utf-8") == "Coat recovered"
                walked.append(execution["candidate"])
            return _coat_qa(question), "independent-checker"

    provider = Provider()

    def drive(path):
        with closing(Run.reopen(path, provider, lambda _: frontdoor.read_answer(
                frontdoor.side(path) / "answer.json"))) as run:
            run.run()
        return frontdoor.state(path)

    def tool(name, **args):
        return asyncio.run(frontdoor.server().call_tool(name, {"run": str(product), **args}))

    def answer(shown, option, text=None):
        group = shown["ask"]["groups"][0]
        selection = dict(groupId=group["id"], optionId=option, **({"text": text} if text else {}))
        result = tool("answer", request=shown["request"], replyId=f"answer-{shown['request']}",
                      selections=[selection])
        assert not result.is_error, result
        return json.loads(result.content[0].text)

    def recovery_request(status, ref, rev):
        assert status["status"] == "WAITING", status
        shown = status["waitingFor"]
        assert shown["gate"] == "Build question"
        assert shown["subject"] == dict(lead2_revision=rev, source=ref, field_question=[], work_ids=[])
        assert [o["label"] for o in shown["ask"]["groups"][0]["options"]] == [
            "Continue as is", "Pause this build", "Other",
        ]
        return shown

    monkeypatch.setattr(frontdoor, "spawn", drive)
    status = drive(product)
    if arm == "steer-subset":
        assert status["state"] == "C" and len(builds) == 2 and len(steering) == 1
        return
    with frontdoor.opened(product) as store:
        original = store.cursor()
        spec = SpecStore(store)
        revision = spec.snapshot().revision
        assert len(builds) == len(steering) == 1
        held(store, original.leadReturn, revision)
        if arm == "direction-scope":
            ref, promise = next((ref, row) for ref, row in spec.snapshot().graph.nodes.items()
                                if row.get("action") == "Export outstanding claims")
            proposal = spec.apply(dict(
                revision=revision, mode="scope-proposal", reason="Add the storage rail to the shift export",
                edits=[dict(op="amend", id=ref, node={**promise, "result": changed_result})],
            ), author="scripted planner")
            assert not proposal.accepted and spec.snapshot().revision == revision
    original_request = status["waitingFor"]
    assert original_request["gate"] == "Build question"
    assert original_request["subject"]["work_ids"] == (["work-retired"] if arm == "stale-direction" else [])
    if arm in {"no-id", "steer-empty"}:
        recovery_request(status, original.leadReturn, revision)
    else:
        options = original_request["ask"]["groups"][0]["options"]
        assert [(o["id"], o["label"]) for o in options] == [("o1", "Local"), ("o2", "Local"), ("other", "Other")]
    if arm == "direction-scope":
        status = answer(original_request, "o1")
        scope = status["waitingFor"]
        assert scope["gate"] == "scope" and scope["subject"]["lead2_revision"] == proposal.revision
        approved_revision = proposal.revision
        status = answer(scope, "approve")
        assert status["waitingFor"]["gate"] == "Build question"
        with frontdoor.opened(product) as store:
            current = store.cursor().leadReturn
            assert len(builds) == 2 and len(steering) == 1 and current != original.leadReturn
            assert SpecStore(store).decision("scope", approved_revision)
            held(store, current, approved_revision)
        return
    if arm == "direction-continue":
        with pytest.raises(ToolError, match=f"Use answer request {original_request['request']}"):
            tool("resume")
        expected_work = lan
        status = answer(original_request, "o2")
    else:
        expected_work = guidance
        status = answer(original_request, "other", guidance)
    with frontdoor.opened(product) as store:
        assert status["state"] == "C" and len(builds) == 2 and len(steering) == 1
        (_, _, direction), = store.records("lead2_build_direction")
        assert direction["source"] == original.leadReturn and direction["work"] == expected_work
        (_, _, first), (ref, _, done) = store.records("lead2_return")
        assert first["outcome"] == "blocked" and done["outcome"] == "done" and not done.get("handoff")
        assert walked == [done["candidate"]] and done["candidate"] != first["candidate"]
        (_, _, target), = store.records("lead2_walk_target")
        assert target == {"delivery": ref, "demo": None}
        assert not store.records("lead2_demo_point") and not store.records("lead2_fault")


def _hold_unchanged_coat_delivery(product):
    """Repeated partials with no named work still leave a resumable owner question."""
    from contextlib import closing

    from seldon.shared import frontdoor

    remaining = []
    report = dict(outcome="partial", acknowledged=True, remaining=remaining, note="The receipt still fails.")
    calls = []

    class Provider:
        def invoke(self, question, _):
            kind = question["kind"]
            calls.append(kind)
            if kind == "LEAD2-STEER":
                assert calls.count("WORK") in (1, 2)
                return json.dumps(dict(disposition="continue")), "coat-steerer"
            assert kind == "WORK"
            builds = calls.count("WORK")
            assert question["execution"]["session"] == ("coat-builder" if builds > 1 else None)
            if builds <= 3:
                return json.dumps(report), "coat-builder"
            assert builds == 4
            return json.dumps(dict(outcome="done", acknowledged=True)), "coat-builder"

    provider = Provider()
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.run().state == "L2-READY"
        returns = run.store.records("lead2_return")
        assert [(row["outcome"], row["remaining"]) for _, _, row in returns] == [("partial", remaining)] * 3
        assert returns[0][2]["candidate"] == returns[1][2]["candidate"]
        assert not run.store.records("lead2_walk_target")
        offer = frontdoor.state(product)["waitingFor"]
        (hit,) = [row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == "build-no-work-reported"]
        assert (hit["itemId"], hit["count"], hit["cause"], hit["request"]) == (
            offer["subject"]["lead2_revision"], 3, returns[-1][0], offer["request"],
        )
        assert offer["subject"]["work_ids"] == []
    group, = offer["ask"]["groups"]
    assert offer["gate"] == "Build question" and offer["subject"]["source"] == returns[-1][0]
    assert [row["id"] for row in group["options"]] == ["continue", "pause", "other"]
    reply = dict(request=offer["request"], replyId="pause-build",
                 selections=[dict(groupId=group["id"], optionId="pause")])
    with closing(Run.reopen(product, provider, lambda _: reply)) as run:
        run.run()
        assert calls.count("WORK") == 3
    paused = frontdoor.state(product)
    assert paused["status"] == "PAUSED" and paused["waitingFor"] is None
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "L2-READY" and calls.count("WORK") == 4
        assert run.step() == "L2-WALK"


def _build_exit_journey(product, arm):
    """Changing the patch and report wording cannot hide an open deployment from the owner."""
    from contextlib import closing

    from seldon.shared import frontdoor
    from seldon.shared.providers import render_question

    stuck_id = None
    check = "Deploy and restore the workshop from a Compose backup."
    builds = []
    answered = False

    class Provider:
        def invoke(self, question, _):
            nonlocal stuck_id
            kind = question["kind"]
            if kind == "LEAD2-BUILD-DIRECTION":
                assert question["facts"]["Owner's words"] == "Leave the deployment out of this delivery."
                return json.dumps(dict(option="drop", work_ids=[stuck_id],
                                       reason="The owner excludes deployment.")), "planner"
            if kind != "WORK":
                return _coat_qa(question), "checker"
            builds.append(question)
            number = len(builds)
            stuck_id = stuck_id or next(iter(question["facts"]["Plan work IDs"]))
            if number == 2 or number == 3 and arm not in {"progress", "drop", "other"}:
                prompt, _ = render_question(question)
                assert "Polish pass 1" in prompt
                if number == 3:
                    assert "Use the preflight logs" in prompt
            workspace = Path(question["execution"]["cwd"])
            (workspace / "claim.txt").write_text("Coat recovered", encoding="utf-8")
            (workspace / "polish.txt").write_text(str(number), encoding="utf-8")
            if answered or arm == "progress" and number == 4:
                facts = question["facts"]
                if arm in {"field", "prerequisite"}:
                    assert stuck_id in facts["Field checks for C"]
                if arm in {"field", "prerequisite", "drop", "other"}:
                    assert stuck_id not in facts.get("Local work to finish", "")
                if arm in {"prerequisite", "other"}:
                    assert "work-guide" in facts["Local work to finish"]
                if arm == "provide":
                    assert stuck_id in facts["Local work to finish"]
                    assert question["execution"]["session"] == "coat-builder"
                return json.dumps(dict(outcome="done", acknowledged=True)), "coat-builder"
            work_id = f"work-{number}" if arm == "progress" else stuck_id
            answer = dict(outcome="partial", acknowledged=True, note=f"Polish pass {number}",
                          remaining=[dict(id=work_id, check=f"{check} Pass {number}.")],
                          worked=[dict(id=work_id, change=f"Polish pass {number}", changed=True)])
            if number > 1:
                prior_id = f"work-{number - 1}" if arm == "progress" else stuck_id
                answer["retry"] = [dict(id=prior_id, different=True, reason="Use the preflight logs", owner_need="Start Docker on the deployment host.",
                                        environment_bound=False)]
            if arm == "prerequisite" or arm in {"provide", "drop", "other"} and number == 2:
                answer["prerequisites"] = [dict(id=work_id, why="Start the Docker engine.")]
            if arm == "prerequisite" or arm in {"field", "drop", "other"}:
                answer["remaining"].append(dict(id="work-guide", check="Finish the local guide."))
            if arm == "limit" and number == 2:
                answer["remaining"][0].update(status="cannot_complete", reason="The Compose engine is unavailable.",
                                              owner_action="Start Docker on the deployment host.")
            return json.dumps(answer), "coat-builder"

    provider = Provider()
    with closing(Run.reopen(product, provider, None)) as run:
        if arm in {"progress", "limit"}:
            assert run.run().state == "C"
            assert len(builds) == (4 if arm == "progress" else 2)
            if arm == "limit":
                proposal = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
                assert "The Compose engine is unavailable" in proposal
                assert "Start Docker on the deployment host" in proposal
            return
        expected = 1 if arm == "prerequisite" else 3 if arm == "field" else 2
        for _ in range(expected + 1):
            run.step()
        assert len(builds) == expected, f"Started WORK {len(builds)} without an owner exit"
    offer = frontdoor.state(product)["waitingFor"]
    group, = offer["ask"]["groups"]
    expected_options = (["continue", "field", "report", "other"] if arm == "field" else
                        ["provide", "field", "drop", "other"])
    assert [row["id"] for row in group["options"]] == expected_options
    assert check in offer["ask"]["proposal"]
    reply = dict(request=offer["request"], replyId="owner-build-exit")
    if arm == "other":
        reply["words"] = "Leave the deployment out of this delivery."
    else:
        reply["selections"] = [dict(groupId=group["id"], optionId="field" if arm == "prerequisite" else arm)]
    answered = True
    with closing(Run.reopen(product, provider, lambda _: reply)) as run:
        if arm == "provide":
            assert run.run().state == "L2-READY"
            assert len(builds) == expected
            assert frontdoor.state(product)["status"] == "PAUSED"
        else:
            run.step()
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.run().state == "C"
        assert len(builds) == expected + 1
    state = frontdoor.state(product)
    proposal = state["waitingFor"]["ask"]["proposal"]
    if arm in {"field", "prerequisite"}:
        assert "Owner field checks" in proposal
        assert check in state["releaseNotes"]["ownerFieldChecks"][stuck_id]["observable"]
        item, = (row for row in state["releaseNotes"]["items"] if row["id"] == stuck_id)
        assert item["section"] == "untested"
    if arm in {"drop", "other"}:
        assert "Dropped from this delivery" in proposal
        assert check in state["releaseNotes"]["deliveryExclusions"][stuck_id]
        assert stuck_id not in state["releaseNotes"]["ownerFieldChecks"]


def _build_item_status_journey(product, arm, monkeypatch):
    """The controller binds IDs, holds only waiting items, and dispatches verifications once."""
    from contextlib import closing

    from seldon.shared import frontdoor

    builds = []
    first_id = None
    env = arm.startswith("env")
    reask = arm == "reask"
    guard = reask or arm in {"focused", "changing", "repeat", "same-approach"}

    class Provider:
        def invoke(self, question, _):
            nonlocal first_id
            if question["kind"] == "LEAD2-BUILD-DIRECTION":
                assert question["facts"]["Owner's words"] == "I'll test the printer at C."
                return json.dumps(dict(option="field", reason="The owner will check it.")), "planner"
            if question["kind"] != "WORK":
                return _coat_qa(question), "checker"
            builds.append(question)
            count = len(builds)
            execution, facts = question["execution"], question["facts"]
            workspace = Path(execution["cwd"])
            if reask:
                (workspace / "deployment.txt").write_text(f"Layer {count}", encoding="utf-8")
                if count == 1:
                    (workspace / "sibling.txt").write_text("ready", encoding="utf-8")
            if count == 4 or arm not in {"repeat", "renamed"}:
                (workspace / "claim.txt").write_text("Coat recovered", encoding="utf-8")
            first_id = first_id or next(iter(facts.get("Plan work IDs", {"fake-plan": "Deploy"})))
            if guard:
                keys = list(facts["Plan work IDs"])
                first, sibling = keys[:2]
                expected = 7 if reask else 4 if arm in {"repeat", "changing"} else 3
                verified = []
                if reask and count == 5:
                    assert (workspace / "sibling.txt").read_text(encoding="utf-8") == "ready"
                    verified = [sibling]
                if count == expected:
                    if arm == "focused":
                        assert sibling in execution["workIds"], "Untouched sibling lost its assignment"
                    if arm in {"repeat", "same-approach"}:
                        assert first in execution["workIds"]
                    return json.dumps(dict(outcome="done", acknowledged=True, worked=[
                        dict(id=key, change="Finished the check") for key in execution["workIds"]
                    ])), "builder"
                if arm == "changing":
                    (workspace / "deployment.txt").write_text(f"Layer {count}", encoding="utf-8")
                key = keys[count - 1] if arm == "changing" else first
                remaining = [dict(id=value, check="Verify the deployment", status="in_progress",
                                  reason="Inspect the deployment receipts.") for value in
                             (keys[:3] if arm == "changing" else [first, sibling] if arm == "focused" and count == 1 else [key])]
                decision = dict(id=sibling if arm == "focused" else key,
                                different=arm not in {"focused", "same-approach"},
                                reason="Inspect the deployment receipts.", owner_need="",
                                environment_bound=False)
                return json.dumps(dict(outcome="partial", acknowledged=True, note=f"Pass {count}",
                    remaining=remaining, worked=[dict(id=key, change=f"Checked receipt {count}", changed=reask)],
                    retry=[decision] if count > 1 else [], verified=verified)), "builder"
            if arm in {"progress", "renamed"} and count == 4 or env and count == 2:
                assert "Connect the local printer" not in facts.get("Local work to finish", "")
                if arm == "env-split":
                    assert execution["workIds"] == {first_id: "Finish the unrelated guide"}
                    (workspace / "guide.txt").write_text("Local guide finished", encoding="utf-8")
                return json.dumps(dict(outcome="done", acknowledged=True)), "builder"
            status = {"blocked": "blocked_by", "cannot": "cannot_complete"}.get(
                arm, "built_unverified_env" if env or arm == "bounce" and count == 2 else "in_progress")
            item = dict(id=f"worker-label-{count}", check="Verify the deployment", status=status,
                        plan_id=first_id if arm != "renamed" else "", reason="Connect the local printer",
                        owner_action="Enable the USB printer on the workshop computer", blocked_by="work-power",
                        verification=dict(executable=sys.executable,
                                          arguments=["-c", f"raise SystemExit({int(arm != 'env-enabled')})"]))
            items = [item]
            if env:
                items.append(dict(id="work-guide", check="Finish the unrelated guide", status="in_progress",
                                  reason="Write the printer guide."))
            if arm == "env-split":
                item.update(id="venue-printer-check", plan_id="", check="Print a receipt on the venue printer.")
                items[1]["id"] = first_id
            if arm == "progress":
                ids = list(facts.get("Plan work IDs", {}))
                item["plan_id"] = ids[min(count, len(ids)) - 1] if ids else first_id
            verified = list(facts.get("Plan work IDs", {}))[:count - 1] if arm == "progress" else []
            worked_ids = execution["workIds"] if arm == "renamed" else [first_id if arm == "env-split" else item["id"]]
            return json.dumps(dict(outcome="partial", acknowledged=True, note=f"Work pass {count}",
                                   remaining=items, verified=verified,
                                   **({"builder_test": dict(executable=sys.executable, arguments=["-c", "pass"])}
                                      if arm == "env-enabled" else {}),
                                   worked=[dict(id=key, change=f"Work pass {count}") for key in worked_ids])), "builder"

    provider = Provider()
    with closing(Run.reopen(product, provider, None)) as run:
        run.step()
        if guard:
            end = run.run()
            if reask or arm in {"repeat", "same-approach"}:
                offer = frontdoor.state(product)["waitingFor"]
                assert end.state == "L2-READY" and offer["gate"] == "Unfinished build work"
                count = 2 if arm == "same-approach" else 3
                assert len(builds) == count
                rule = "build-same-approach" if arm == "same-approach" else "build-attempts"
                (hit,) = [row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == rule]
                assert (hit["itemId"], hit["count"], hit["next"]) == (first_id, count, "ask-owner")
                group, = offer["ask"]["groups"]
                assert {row["id"] for row in group["options"]} == {"continue", "field", "report", "other"}
                assert all(f"Checked receipt {i}" in offer["ask"]["proposal"] for i in range(1, count + 1))
                if reask:
                    assert group["default"] == "continue"
                reply = dict(request=offer["request"], replyId="keep-working",
                             selections=[dict(groupId=group["id"], optionId=group["default"] if reask else "continue")])
                with closing(Run.reopen(product, provider, lambda _: reply)) as resumed:
                    assert resumed.step() == "L2-READY"
                candidate = end.candidate
                with closing(Run.reopen(product, provider, None)) as resumed:
                    end = resumed.run()
                if reask:
                    next_offer = frontdoor.state(product)["waitingFor"]
                    assert len(builds) == 6, "WORK exceeded the renewed allowance"
                    assert end.state == "L2-READY" and next_offer["gate"] == offer["gate"]
                    assert end.candidate != candidate and next_offer["request"] != offer["request"]
                    assert all(f"Checked receipt {i}" in next_offer["ask"]["proposal"] for i in range(1, 7))
                    group, = next_offer["ask"]["groups"]
                    assert group["default"] == "field"
                    assert [row["id"] for row in group["options"]] == ["field", "continue", "report", "other"]
                    reply = dict(request=next_offer["request"], replyId="owner-check",
                                 selections=[dict(groupId=group["id"], optionId=group["default"])])
                    with closing(Run.reopen(product, provider, lambda _: reply)) as resumed:
                        resumed.step()
                    with closing(Run.reopen(product, provider, None)) as resumed:
                        assert resumed.run().state == "C"
                    state = frontdoor.state(product)
                    assert len(builds) == 6 and state["waitingFor"]["gate"] == "C"
                    assert state["releaseNotes"]["ownerFieldChecks"][first_id]["observable"] == "Verify the deployment"
                else:
                    assert end.state == "C" and len(builds) == count + 1
            else:
                assert end.state == "C" and len(builds) == (4 if arm == "changing" else 3)
            return
        if arm == "bounce":
            run.step()
        if env or arm == "bounce":
            pending, = frontdoor.state(product).get("pendingRequests", ())
            assert "Enable the USB printer" in pending["ask"]["proposal"]
            assert frontdoor.state(product)["waitingFor"] is None
            if arm == "env-split":
                assert pending["gate"] == "Enable verification"
                assert "Print a receipt on the venue printer." in pending["ask"]["proposal"]
            if arm in {"bounce", "env-enabled", "env-field", "env-pass", "env-other"}:
                monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
                option = "enabled" if arm == "bounce" else arm.removeprefix("env-")
                if option == "other":
                    frontdoor.relay_answer(product, pending["request"], replyId=option, words="I'll test the printer at C.")
                else:
                    frontdoor.relay_answer(product, pending["request"], replyId=option, selections=[
                        dict(groupId="round", optionId=option)])
        if arm == "blocked":
            for _ in range(3):
                if frontdoor.state(product)["waitingFor"]:
                    break
                run.step()
            end = run.store.cursor()
        else:
            end = run.run()
        state = frontdoor.state(product)
        if arm == "blocked":
            assert end.state == "L2-READY" and state["waitingFor"]
            assert len(builds) == 1 and "work-power" in state["waitingFor"]["ask"]["proposal"]
            return
        assert end.state == "C", run.store.records("lead2_fault")
        assert len(builds) == (2 if env or arm == "bounce" else 1 if arm == "cannot" else 4)
        hits = [row for _, _, row in run.store.records("rule_hit")]
        if env:
            (hit,) = [row for row in hits if row["ruleId"] == "environment-prerequisite"]
            assert run.store.read(hit["cause"])["subject"]["id"] == hit["itemId"]
        if arm in {"renamed", "progress"}:
            assert not any(row["ruleId"].startswith("build-") for row in hits)
        if arm in {"env", "env-field", "env-other", "bounce"}:
            assert first_id in state["releaseNotes"]["ownerFieldChecks"] and not state["pendingRequests"]
        if arm == "env-split":
            fields = state["releaseNotes"]["ownerFieldChecks"]
            (field_id,) = [key for key, field in fields.items()
                           if field["observable"] == "Print a receipt on the venue printer."]
            assert first_id not in fields and field_id != first_id
        if arm == "env-pass":
            assert any(row["label"] == "Verification skipped" and row["id"] == first_id
                       for row in state["releaseNotes"]["items"])
        if arm == "env-enabled":
            evidence, = (row for _, _, row in run.store.records("lead2_builder_proof") if row.get("item") == first_id)
            assert evidence["status"] == "proven" and first_id not in state["releaseNotes"]["ownerFieldChecks"]
            partials = {ref for ref, _, row in run.store.records("lead2_return") if row["outcome"] == "partial"}
            assert not [row for _, _, row in run.store.records("lead2_builder_proof")
                        if row["delivery"] in partials and row["executionStarted"]]
        if arm == "bounce":
            counters = [row for _, _, row in run.store.records("lead2_loop_attempt") if first_id in row["items"]]
            assert len(counters) == 3
        if arm == "cannot":
            assert "Connect the local printer" in state["waitingFor"]["ask"]["proposal"]


def _environment_item_identity_journey(product, arm, monkeypatch):
    """A shared plan link separates environment verification from the stable local assignment."""
    from contextlib import closing

    from seldon.shared import frontdoor

    env_check = "Print a claim on the venue printer."
    local_check = "Finish the local claim guide."
    plan_id = None
    rounds = 0

    class Provider:
        def invoke(self, question, _):
            nonlocal rounds, plan_id
            if question["kind"] != "WORK":
                return _coat_qa(question), "checker"
            rounds += 1
            workspace = Path(question["execution"]["cwd"])
            facts = question["facts"]
            if rounds == 1:
                (workspace / "claim.txt").write_text("Coat recovered", encoding="utf-8")
                plan_id = next(iter(facts["Plan work IDs"]))
                self.env = dict(id="venue-print", plan_id="" if arm == "unlinked" else plan_id,
                                check=env_check, status="built_unverified_env", reason="The printer is off-site.",
                                owner_action="Connect the venue printer.",
                                verification=dict(executable=sys.executable, arguments=[
                                    "-c", "from pathlib import Path; assert Path('claim.txt').is_file()"]))
                self.local = dict(id="guide", plan_id=plan_id, check=local_check, reason="Update the guide.")
                return json.dumps(dict(outcome="done" if arm == "alone" else "partial", acknowledged=True,
                                       remaining=[self.env] if arm == "alone" else [self.env, self.local],
                                       worked=[] if arm == "alone" else [
                                           dict(id="guide", change="Drafted the local guide.")])), "builder"

            assigned = question["execution"]["workIds"]
            assert assigned == {plan_id: local_check}
            if rounds == 2 and arm in {"repeat", "enabled", "relabel"}:
                if arm == "repeat":
                    (self.env["id"],) = facts["Checks waiting for owner access"]
                if arm == "relabel":
                    self.env["id"] = "relabelled-printer"
                    self.local["id"] = "relabelled-guide"
                return json.dumps(dict(outcome="partial", acknowledged=True, remaining=[self.env, self.local],
                                       worked=[dict(id=self.local["id"], change="Added the receipt example.")])), "builder"
            if arm == "relabel":
                (attempts,) = facts["Earlier attempts"].values()
                assert [(row["attempt"], row["tried"]) for row in attempts] == [
                    (1, "Drafted the local guide."), (2, "Added the receipt example."),
                ]
            return json.dumps(dict(outcome="done", acknowledged=True)), "builder"

    provider = Provider()
    with closing(Run.reopen(product, provider, None)) as run:
        run.step()
        state = frontdoor.state(product)
        assert state["waitingFor"] is None
        assert len(state["pendingRequests"]) == 1, "The environment item must reach the owner"
        pending, = state["pendingRequests"]
        assert pending["gate"] == "Enable verification"
        assert env_check in pending["ask"]["proposal"]
        assert local_check not in pending["ask"]["proposal"]
        (hit,) = [row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == "environment-prerequisite"]
        request = pending["request"]
        assert hit["cause"] == request and hit["next"] == "ask-owner-for-access"
        env_id = hit["itemId"]
        if arm in {"repeat", "enabled", "relabel"}:
            run.step()
            (again,) = frontdoor.state(product)["pendingRequests"]
            assert again["request"] == request
        if arm in {"field", "enabled"}:
            monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
            frontdoor.relay_answer(product, request, replyId=arm, selections=[dict(groupId="round", optionId=arm)])
        assert run.run().state == "C", run.store.records("lead2_fault")
        state = frontdoor.state(product)
        fields = state["releaseNotes"]["ownerFieldChecks"]
        hits = [row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == "environment-prerequisite"]
        assert [row["itemId"] for row in hits] == [env_id]
        if arm == "enabled":
            (proof,) = [row for _, _, row in run.store.records("lead2_builder_proof") if row.get("item") == env_id]
            assert proof["status"] == "proven"
            assert env_id not in fields
        else:
            assert fields[env_id]["observable"] == env_check
        if arm in {"field", "enabled"}:
            assert not state["pendingRequests"]
        if arm != "alone":
            assert env_id != plan_id and plan_id not in fields


def _coat_qa(question):
    kind = question["kind"]
    if kind == "LEAD2-HUNT":
        return json.dumps(dict(note="Opened the recovered claim.", probes=[], questions=[]))
    assert kind == "LEAD2-LEAN-CHECK"
    workspace = Path(question["execution"]["walk"])
    suite = workspace / "checks/walk"
    suite.mkdir(parents=True, exist_ok=True)
    rows = {}
    for ref, promise in question["facts"]["Required promises"].items():
        (suite / promise["file"]).write_text(
            "const fs = require('node:fs'); const check = require('../kit/checker-assert.cjs');\n"
            "module.exports = async () => { await check('setup', () => fs.accessSync('claim.txt'));"
            " await check('result', () => require('node:assert/strict').equal("
            "fs.readFileSync('claim.txt', 'utf8'), 'Coat recovered')); };", encoding="utf-8")
        rows[ref] = dict(reason="Read the recovered claim.", severity="Major")
    return json.dumps(rows)


def _walk_selected_coat_delivery(product, tmp_path, monkeypatch, later_delivery, build_reply):
    """Walk the offered candidate once and hand field-only work to final proof."""
    from contextlib import closing

    from seldon.lead2.build import build_brief
    from seldon.shared.providers import _render_question
    from seldon.shared.schema import obj

    blocked = build_reply == "blocked"
    feedback = build_reply == "capture-feedback"
    replay_gate = not (blocked or feedback)
    if replay_gate:
        from seldon.lead2.walk import builder_proof
        from seldon.shared import processes

        def replay_attempt(command, *args, **kwargs):
            if command[-1] == "import threading; threading.Event().wait()":
                kwargs["silence_window"] = .9
            return processes.execute(command, *args, **kwargs)

        monkeypatch.setattr(builder_proof, "execute", replay_attempt)
    final_build = 1 if blocked else 3 if feedback else 4
    field = "field-venue-printer"
    work = [dict(id="work-claim", check="Recover the coat from its receipt.")]
    earlier = [dict(id="work-index", check="Recover the receipt index.")]
    later = [dict(id="work-tablet", check="Recover the claim on a replacement tablet.")]
    mapped_path = "claims.py"
    module = "def recover_claim(receipts, code):\n    return receipts[code]\n"
    heading = "Candidate validation feedback"
    candidates, walked = [], []
    builds = 0
    rejection = None
    promise = None

    class Provider:
        def invoke(self, question, started):
            nonlocal builds, promise
            execution, facts = question["execution"], question["facts"]
            if question["kind"] == "LEAD2-STEER":
                if blocked:
                    assert builds == 1 and not facts["Local work"] and field in facts["Field checks"]
                    return json.dumps(dict(disposition="walk")), "coat-steerer"
                assert feedback and builds == 1
                return json.dumps(dict(disposition="continue")), "coat-steerer"
            if question["kind"] == "WORK":
                assert execution["session"] == ("coat-builder" if builds else None)
                workspace = Path(execution["cwd"])
                if builds:
                    assert gitwork.git(workspace, "rev-parse", "HEAD") == candidates[-1]
                builds += 1
                prompt, _ = _render_question(question)
                if feedback and builds == 2:
                    ref, previous = rejection
                    assert heading in prompt, "The next rendered WORK dropped the persisted Build rejection"
                    for value in (ref, previous["session"], previous["candidate"],
                                  f"spec revision {previous['revision']}", str(workspace), *previous["advice"]):
                        assert value in prompt
                    assert "assigned Git checkout" in prompt
                else:
                    assert heading not in prompt
                    if rejection:
                        assert all(item not in prompt for item in rejection[1]["advice"])
                if blocked:
                    (workspace / "claim.txt").write_text("Coat recovered", encoding="utf-8")
                    return json.dumps(dict(outcome="blocked" if builds == 1 else "done",
                        acknowledged=True, note="The printer is off site.",
                        remaining=[dict(id=field, check="Try the venue printer.")])), "coat-builder"
                slot = "delivery-2" if builds == final_build else "delivery-1"
                assert f"Work toward {slot}." in facts["Next return"]
                if builds == final_build:
                    assert facts["Local work to finish"] == (
                        f"Complete delivery-2 · {later_delivery}.\n"
                        "work-tablet: Recover the claim on a replacement tablet.")
                    (workspace / "tablet.txt").write_text("Recovered on replacement", encoding="utf-8")
                    suite = ({"builder_test": dict(executable=sys.executable,
                                                   arguments=["-c", "import threading; threading.Event().wait()"])}
                             if replay_gate else {})
                    return json.dumps(dict(outcome="done", acknowledged=True,
                                           ready_delivery_id="delivery-2", **suite)), "coat-builder"
                if feedback:
                    answer = dict(outcome="partial", acknowledged=True, remaining=[])
                    if builds == 1:
                        promise = next(line.split(": ", 1)[0] for line in prompt.splitlines()
                                       if ": The next shift finds the same outstanding coat" in line)
                        scratch = tmp_path / "scratch"
                        scratch.mkdir()
                        (scratch / mapped_path).write_bytes(module.encode())
                    else:
                        (workspace / mapped_path).write_bytes(module.encode())
                        (workspace / "claim.txt").write_text("Coat recovered", encoding="utf-8")
                        answer.update(ready_delivery_id="delivery-1", remaining=later)
                    answer["code_map"] = [dict(promise=promise, modules=[mapped_path], tests=[])]
                    return json.dumps(answer), "coat-builder"
                answer = dict(outcome="partial", acknowledged=True, remaining=later if builds == 3 else work,
                              builder_test=dict(executable=sys.executable, arguments=["-c", "pass"]))
                if builds == 1:
                    answer.update(delivery_id="delivery-1", note="The selected delivery is unfinished.", remaining=earlier)
                else:
                    answer.update(ready_delivery_id="delivery-1" if builds == 3 else "delivery-2",
                                  note="Later work remains." if builds == 3 else "The receipt still fails.")
                (workspace / "claim.txt").write_text(
                    "Coat recovered" if builds == 3 else "Receipt missing", encoding="utf-8")
                if builds in (2, 3):
                    (row,) = earlier if builds == 2 else work
                    assert facts["Local work to finish"] == f"{row['id']}: {row['check']}"
                    answer["worked"] = [dict(id=row["id"], change="Finished the receipt index" if builds == 2
                                             else "Recovered the coat from its receipt", changed=builds == 3)]
                if builds == 2:
                    return json.dumps(answer), "coat-builder"
                folder = tmp_path / f"interrupted-work-{builds}"
                folder.mkdir()
                started(folder)
                events = [dict(type="thread.started", thread_id="coat-builder"),
                          dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(answer))),
                          dict(type="turn.completed")]
                (folder / "stdout.bin").write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
                (folder / "result.json").write_text(json.dumps(dict(cleanupVerified=True, timedOut=False)),
                                                    encoding="utf-8")
                raise InterruptedError("Controller stopped after the provider finished")
            kind = question["kind"]
            if kind in {"LEAD2-LEAN-CHECK", "LEAD2-HUNT"}:
                workspace = Path(execution["walk"])
                candidate = facts.get("Candidate", execution.get("candidate"))
                assert candidate == candidates[-1]
                assert (workspace / "claim.txt").read_text(encoding="utf-8") == "Coat recovered"
                if candidate not in walked:
                    walked.append(candidate)
            return _coat_qa(question), "independent-checker"

    def finish(run):
        assert run.run().state == "C", run.store.records("lead2_fault")

    provider = Provider()
    if blocked:
        with closing(Run.reopen(product, provider, None)) as run:
            assert run.step() == "L2-READY"
            candidates.append(run.store.cursor().candidate)
            assert not run.store.records("lead2_walk_target")
            finish(run)
            assert walked == candidates and not run.store.records("lead2_demo_point")
        from seldon.shared.frontdoor import state

        notes = state(str(product))["releaseNotes"]
        assert any(row["id"] == field for row in notes["items"])
        return
    if feedback:
        with closing(Run.reopen(product, provider, None)) as run:
            initial = run.store.cursor().candidate
            assert run.step() == "L2-READY"  # Ordinary partial return, with a scratch-only mapped file.
            cursor = run.store.cursor()
            candidates.append(cursor.candidate)
            assert cursor.candidate == initial
            assert not gitwork.git(product, "ls-tree", cursor.candidate, "--", mapped_path)
            previous = run.store.read(cursor.leadReturn)
            rejection = cursor.leadReturn, previous
            entry, = previous["code_map"]
            assert entry["promise"].startswith(promise) and not entry["modules"]
            assert previous["advice"] == [
                f"{entry['promise']} modules: replace {mapped_path!r} with a tracked repository-relative path."
            ]
            assert run.step() == "L2-READY"  # Ordinary continuation now writes into the assigned checkout.
            cursor = run.store.cursor()
            candidates.append(cursor.candidate)
            assert gitwork.git(product, "show", f"{cursor.candidate}:{mapped_path}") == module.rstrip()
            current = run.store.read(cursor.leadReturn)
            assert current["code_map"] == [{**entry, "modules": [mapped_path]}]
            assert not current["advice"]
            assert run.step() == "L2-WALK"
            assert run.step() == "L2-WALK"
            assert run.step() == "L2-READY"
            assert walked == candidates[-1:]
            assert run.step() == "L2-READY"
            candidates.append(run.store.cursor().candidate)
            finish(run)
            assert walked == candidates[-2:]
        return
    with closing(Run.reopen(product, provider, None)) as run, monkeypatch.context() as old:
        fields = dict(build_brief.WORK["properties"])
        fields["delivery_id"] = fields.pop("ready_delivery_id", build_brief.STRING)
        old.setattr(build_brief, "WORK", obj(**fields))
        with pytest.raises(InterruptedError):
            run.step()
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "L2-READY"  # Consume the old receipt and retain its patch.
        candidates.append(run.store.cursor().candidate)
        assert gitwork.git(product, "show", f"{candidates[-1]}:claim.txt") == "Receipt missing"
        assert run.step() == "L2-READY"  # Continue the same writer without queuing a Walk.
        candidates.append(run.store.cursor().candidate)
        assert [(row["outcome"], row["remaining"]) for _, _, row in run.store.records("lead2_return")] == [
            ("partial", earlier), ("partial", work)]
        assert builds == 2 and not run.store.records("lead2_demo_point") and not walked
        with pytest.raises(InterruptedError):
            run.step()
    with closing(Run.reopen(product, provider, None)) as run, monkeypatch.context() as old:
        record = run.store.record

        def ordinal_point(kind, body):
            if kind == "lead2_demo_point":
                body = {key: value for key, value in body.items() if key != "delivery"}
            return record(kind, body)

        old.setattr(run.store, "record", ordinal_point)
        assert run.step() == "L2-READY"  # Recover the ready receipt and persist a historical point shape.
        candidates.append(run.store.cursor().candidate)
        assert candidates[-1] != candidates[0]
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "L2-WALK"
        assert run.step() == "L2-WALK"
        assert run.step() == "L2-READY"
        assert walked == candidates[-1:] and builds == 3
        walk = run.store.records("lead2_walk")[-1][2]
        assert not walk["final"]
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "L2-READY"
        candidates.append(run.store.cursor().candidate)
        finish(run)
        assert walked == candidates[-2:] and len(run.store.records("lead2_demo_point")) == 1
        from seldon.lead2.pages.status_read import status
        from seldon.lead2.walk.walk_digest import DIGEST, DIRECTORY
        from seldon.shared.frontdoor import state

        ready, final = [row for _, _, row in run.store.records("lead2_builder_proof") if row["executionStarted"]]
        assert [ready["candidate"], final["candidate"]] == candidates[-2:]
        assert (ready["status"], final["status"]) == ("proven", "unexercised")
        (hit,) = [row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == "replay-silence"]
        assert run.store.read(hit["cause"]) == final
        assert any(frame.get("ruleHit", {}).get("cause") == hit["cause"] for frame in status(run.store)["frames"])
        proposal = state(product)["waitingFor"]["ask"]["proposal"]
        assert "Limits Seldon hit" in proposal and "replay-silence" in proposal and final["reason"] in proposal
        walk = run.store.records("lead2_walk")[-1][0]
        assert "replay-silence" in (run.store.root / DIRECTORY / walk / DIGEST).read_text(encoding="utf-8")


@pytest.mark.fast
def test_fresh_lead_attempt_and_pause_journey(tmp_path, monkeypatch):
    """Transport recovery can retry. An unusable answer waits for an explicit resume.

    The approval journey cannot catch hidden retries, raw provider warnings leaking into chat,
    or the idle controller reporting a paused run as active.
    """
    from types import SimpleNamespace

    from seldon.shared import decisions, frontdoor
    from seldon.lead2.common import chat

    warning = '{"type":"warning","message":"private diagnostic"}'
    clock = time.time
    monkeypatch.setattr(chat, "time", SimpleNamespace(time=lambda: clock() + 180))
    product = tmp_path / "product"

    class Planner:
        calls = 0

        def invoke(self, question, started):
            self.calls += 1
            progress = frontdoor.state(product)
            assert progress["status"] == "RUNNING" and "resume" not in progress["next"].lower()
            assert progress["attempt"]["number"] == (2 if self.calls == 2 else 1)
            assert "3 min" in progress["reason"] and warning not in progress["reason"]
            if self.calls == 1:
                raise ProviderFailure(f"Provider timed out; {warning}", True, True)
            if self.calls == 2:
                return json.dumps({"answer": {"reason": 12, "product_name": "Shelf",
                                   "questions": [], "aligned": False, "size": "micro",
                                   "size_reason": "One screen"}}), None
            if self.calls == 4:
                raise ProviderFailure(f"Provider timed out; {warning}", False, True)
            assert "Exact corrections" not in question["facts"]
            answer = {"reason": "Keep the shelf visible", "aligned": False, "product_name": "Shelf", "size": "micro",
                      "size_reason": "One screen", "questions": [], "retire": [],
                      "person": [{"ref": "keeper", "role": "Librarian"}],
                      "story": [{"ref": "shelf", "story": "View the shelf"}],
                      "link": [{"source": "brief", "targets": ["shelf"]},
                               {"source": "keeper", "targets": ["shelf"]}]}
            return json.dumps({"answer": answer}), None

    def waiting(_):
        raise decisions.Waiting()

    planner = Planner()
    run = Run(product, tmp_path / "workers", "Show a shared shelf.", {}, planner, waiting)
    try:
        assert run.run().state == "ALIGN" and planner.calls == 2
        assert len(run.store.records("lead2_unusable_answer")) == 1
        assert "reason: expected string" in frontdoor.state(product)["reason"]
    finally:
        run.close()
    run = Run.reopen(product, planner, waiting)
    try:
        assert run.run().state == "A" and planner.calls == 3
        paused = frontdoor.pause(str(product))
        assert paused["status"] == "PAUSED" and frontdoor.state(product)["status"] == "PAUSED"
        request = paused["waitingFor"]["request"]
    finally:
        run.close()
    reply = {"request": request, "replyId": "revise",
             "selections": [{"groupId": "round", "optionId": "revise"}]}
    run = Run.reopen(product, planner, lambda _: reply)
    try:
        assert run.run().state == "ALIGN" and planner.calls == 4
        failed = frontdoor.state(product)
        assert failed["status"] == "PAUSED" and failed["reason"] == "The planner timed out."
        assert warning in run.store.records("provider_failure")[-1][2]["reason"]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_attempt_clock_after_pause_journey(tmp_path, monkeypatch):
    """An unfinished retry stops ticking at pause and its successor starts a fresh clock.

    The completed-attempt cases cannot catch an interrupted attempt resurfacing at resume.
    Exercise the front-door pause, controller run loop, and the browser's cached status reader.
    """
    import subprocess
    from contextlib import closing
    from types import SimpleNamespace

    from seldon.lead2.common import chat
    from seldon.lead2.pages.status_run_pages import Projection
    from seldon.shared import frontdoor, inference
    from seldon.shared.store import Store

    product = tmp_path / "product"
    marker = tmp_path / "in-retry"
    side = frontdoor.side(product)
    side.mkdir()
    now = time.time()
    monkeypatch.setenv("PYTHONPATH", str(Path(frontdoor.__file__).resolve().parents[2]))
    script = """
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from seldon.shared import inference
from seldon.shared.providers import ProviderFailure
from seldon.shared.run import Run

product, workers, marker = map(Path, sys.argv[1:4])

class Planner:
    calls = 0
    elapsed = 0

    def invoke(self, question, started):
        self.calls += 1
        if self.calls == 1:
            self.elapsed = 12
            raise ProviderFailure("Provider timed out.", True, True)
        marker.touch()
        sys.stdin.read()

planner = Planner()
inference.time = SimpleNamespace(time=lambda: float(sys.argv[4]), monotonic=lambda: planner.elapsed)
with closing(Run(product, workers, "Show a shared shelf.", {}, planner, None)) as run:
    run.run()
"""
    monkeypatch.setattr(chat, "time", SimpleNamespace(time=lambda: now))
    with subprocess.Popen([sys.executable, "-c", script, str(product), str(tmp_path / "workers"),
                           str(marker), str(now - 959)], stdin=subprocess.PIPE) as child:
        try:
            side.joinpath("controller.json").write_text(json.dumps({"pid": child.pid}), encoding="utf-8")
            deadline = time.monotonic() + 10
            while not marker.exists():
                assert child.poll() is None and time.monotonic() < deadline
                time.sleep(.01)
            with closing(Store(product, readonly=True)) as store:
                projection = Projection((), store, "journey")

                def browser():
                    return json.loads(projection.read(full=True)[1])["timeCost"]

                live = frontdoor.state(product)
                assert live["attempt"] == {"number": 2, "elapsedSeconds": 959, "role": "planner"}
                assert live["calls"][-1]["elapsedSeconds"] is None
                before = browser()
                assert (before["active"], before["activeStartedAt"]) == ("planning_pre_spec", now - 959)
                booked = before["phases"]["planning_pre_spec"]
                assert booked["rounds"] == 2 and booked["seconds"] == 12

                paused = frontdoor.pause(str(product))
                assert paused["status"] == "PAUSED" and "attempt" not in paused
                at_pause = browser()
                assert paused["calls"] == live["calls"] and at_pause["phases"] == before["phases"]

                resumed = []
                monkeypatch.setattr(inference, "time", SimpleNamespace(
                    time=lambda: now - 7, monotonic=time.monotonic))

                def provider(question):
                    resumed.append((frontdoor.state(product), browser()))
                    raise ProviderFailure("Provider timed out.", False, True)

                with closing(Run.reopen(product, provider, None)) as run:
                    step = run.step

                    def before_step():
                        # The run loop has published resume and owns the lease. The next
                        # question and attempt will be published only after these reads.
                        resumed.append((frontdoor.state(product), browser()))
                        return step()

                    run.step = before_step
                    run.run()
                (gap, at_resume), (current, at_call) = resumed
                assert gap["status"] == current["status"] == "RUNNING"
                assert (at_pause["activeStartedAt"], gap.get("attempt"), at_resume["activeStartedAt"]) == (
                    None, None, None)
                assert "Attempt" not in gap["reason"] and "Attempt 1, 7 s elapsed." in current["reason"]
                assert at_pause["active"] is at_resume["active"] is None
                assert gap["calls"] == live["calls"] and at_resume["phases"] == before["phases"]
                assert current["attempt"] == {"number": 1, "elapsedSeconds": 7, "role": "planner"}
                assert current["calls"][:-1] == live["calls"]
                assert (at_call["active"], at_call["activeStartedAt"]) == ("planning_pre_spec", now - 7)
                assert at_call["phases"]["planning_pre_spec"] == {**booked, "rounds": 3}
        finally:
            if child.poll() is None:
                child.kill()
