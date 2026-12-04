"""A real HTTP poller on a disposable Lead2 walk and replay."""

import json
import sys
from contextlib import closing
from dataclasses import replace

import pytest

from seldon.lead2.common import chat
from seldon.lead2.store import SpecStore
from seldon.lead2.walk import replay
from seldon.shared import gitwork, providers
from seldon.shared.run import Run

SILENCE = 6

APP = """
let revision = 0;
require('node:http').createServer((request, response) => {
  console.log(request.method, request.url);
  if (request.method === 'POST') revision++;
  response.end(String(revision));
}).listen(Number(process.env.PORT), '127.0.0.1');
"""
CHECK = """
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {setTimeout: sleep} = require('node:timers/promises');
const serve = require('../kit/serve.cjs');
module.exports = ({expect, step}) => serve([process.execPath, 'app.cjs'], async ({url}) => {
  expect(fs.readFileSync('story.txt', 'utf8'), 'An edit is visible to the next reader.');
  assert.equal(await (await fetch(url)).text(), '0');
  step('opened-revision-zero');
  if (!process.env.PROGRESS) {
    for (;;) {
      assert.equal(await (await fetch(url)).text(), '0');
      await sleep(80);
    }
  }
  for (let revision = 1; revision <= 5; revision++) {
    await (await fetch(url, {method: 'POST'})).text();
    assert.equal(await (await fetch(url)).text(), String(revision));
    step('observed-edit');
  }
});
"""
READ = """
const assert = require('node:assert/strict');
const serve = require('../kit/serve.cjs');
module.exports = () => serve([process.execPath, 'app.cjs'], async ({url}) => {
  assert.equal(await (await fetch(url)).text(), '0');
});
"""
NATIVE = """
import json, os, subprocess, sys, time
from pathlib import Path

prompt = sys.stdin.read()
progress = 'Use a different method to observe the blocked action directly' in prompt
if progress:
    os.environ['PROGRESS'] = '1'
process = subprocess.Popen(['node', 'checks/kit/walk.cjs', 'edit.cjs'])
while process.poll() is None:
    print(json.dumps({'type': 'item.completed', 'item': {'type': 'reasoning'}}), flush=True)
    time.sleep(.08)
assert progress and process.returncode == 0
story = Path('story.txt').read_text(encoding='utf-8')
answer = dict(stories=[dict(story=story, outcome='works', reason='A second reader sees each edit.',
    screenshot='', coverage=[json.loads(Path('scope.json').read_text())], script='edit.cjs',
    wrong_result_why='Observed each committed revision.', wrong_or_lost_result=False)],
    notes=[], guide_path='')
print(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(answer)}}))
print(json.dumps({'type': 'turn.completed'}))
"""


def stall_journey(tmp_path, monkeypatch, route):
    start_with_replay = route != "live-walk"
    uncertain_cleanup = route == "unverified-replay"
    native = tmp_path / "native.py"
    native.write_text(NATIVE, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.delenv("PROGRESS", raising=False)
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(native)],
             "lead2SilenceSeconds": {"judge": SILENCE}}
    provider = providers.Provider(tmp_path / "calls", setup)
    real_execute = replay.execute

    def faster_replay(*args, silence_window, env, **kwargs):
        result = real_execute(*args, silence_window=SILENCE, env=env, **kwargs)
        return {**result, "cleanupVerified": False} if uncertain_cleanup else result

    monkeypatch.setattr(replay, "execute", faster_replay)
    project = tmp_path / "app"
    with closing(Run(project, tmp_path / "scratch", "Track edits.", setup, provider, None, mode="lead2")) as run:
        store = run.store
        spec = SpecStore(store)
        def outcome(name, text):
            return [
                dict(op="add", name=name, node=dict(kind="story", title=name, priority="must", story=text)),
                dict(op="add", name=name + "-promise", node=dict(kind="promise", title=name,
                    action="Read the revision", result=text, not_met_if="The displayed revision differs.")),
                dict(op="add", name=name + "-walk", node=dict(kind="walk", scenario=text,
                                                              interruption="Reconnect the reader")),
                dict(op="link", source=name, target=name + "-promise"),
                dict(op="link", source=name + "-promise", target=name + "-walk"),
                dict(op="link", source="reader", target=name),
            ]

        edits = [dict(op="add", name="reader", node=dict(kind="person", role="Reader"))]
        edits += outcome("edit", "A second reader sees an edit.")
        if start_with_replay:
            edits += outcome("initial", "The first reader sees revision zero.")
        result = spec.apply(dict(revision=0, reason="Record the expected revisions.", mode="substantive",
                                 edits=edits), author="owner")
        story = result.names["$edit"]
        def scope(name):
            return dict(promise=result.names[f"${name}-promise"], scenario=result.names[f"${name}-walk"],
                        role=result.names["$reader"], owner_path=True)

        suite = project / "checks" / "walk"
        suite.mkdir()
        (suite / "edit.cjs").write_text(CHECK, encoding="utf-8")
        (suite / "read.cjs").write_text(READ, encoding="utf-8")
        (project / "app.cjs").write_text(APP, encoding="utf-8")
        (project / "story.txt").write_text(story, encoding="utf-8")
        (project / "scope.json").write_text(json.dumps(scope("edit")), encoding="utf-8")
        gitwork.git(project, "add", "app.cjs", "story.txt", "scope.json", "checks/walk")
        candidate = gitwork.commit(project, gitwork.git(project, "write-tree"), store.cursor().candidate)
        last = dict(candidate=candidate, revision=result.revision, outcome="done", code_map=[])
        delivery = store.record("lead2_return", last)
        plan = store.record("lead2_plan", {"build_order": [{"outcome": "Edit"}]})
        approval = store.record("approval", {"subject": {"plan": plan, "lead2_revision": result.revision},
                                            "demonstrations": [], "scripted": True})
        request = {"delivery": delivery, "demo": None}
        if start_with_replay:
            initial = result.names["$initial"]
            baseline = store.record("lead2_story_result", {"story": initial, "stories": [initial],
                "promises": [result.names["$initial-promise"]], "reason": "Revision zero was visible.",
                "coverage": [scope("initial")],
                "kind": "rough", "script": "read.cjs", "outcome": "works"})
            previous = store.record("lead2_story_result", {"story": story, "stories": [story],
                "coverage": [scope("edit")],
                "reason": "Earlier edit check.", "kind": "rough", "script": "edit.cjs", "outcome": "broken"})
            prior = store.record("lead2_walk", {**last, "target": "initial-walk",
                                               "suite": candidate, "results": {}, "notes": [],
                                               "evidence": [baseline, previous]})
            request.update(prior=prior, items={previous: previous}, stories=[story])
        target = store.record("lead2_walk_target", request)
        store.cursor(replace(store.cursor(), state="L2-WALK", candidate=candidate, B=approval, leadReturn=delivery))
        if uncertain_cleanup:
            assert run.run().state == "L2-WALK"
        else:
            assert run.step() == "L2-WALK"
        if start_with_replay:
            (replayed, _, receipt), = store.records("lead2_replay")
            assert receipt["outcomes"] == {"read.cjs": "passed"}
            first = {**receipt, **receipt["walkStall"]}
        else:
            (_, _, first), = store.records("lead2_walk_stall")
        assert (first["candidate"], first["revision"], first["target"], first["check"]) == (
            candidate, result.revision, target, "edit.cjs")
        assert first["outcome"] == "stalled" and first["verdict"] is None
        assert first["cleanupVerified"] is not uncertain_cleanup
        assert first["lastStep"] == "opened-revision-zero" and first["stories"] == [story]
        assert first["expected"] == "An edit is visible to the next reader."
        if uncertain_cleanup:
            assert "Replay cleanup is unverified" in store.cursor().failure and not store.records("lead2_fault")

        chat.set_paused(store, True)
    with closing(Run.reopen(project, provider, None)) as run:
        run.run()
        if uncertain_cleanup:
            assert "Replay cleanup is unverified" in run.store.cursor().failure and not run.store.records("lead2_fault")
            assert len(run.store.records("lead2_replay")) == 1 and not run.store.records("attempt")
            return
        first_offer = run.store.cursor().decision
        assert run.store.read(first_offer)["gate"] == "Walk stall"
        assert len(run.store.records("lead2_walk_stall")) == (1 if start_with_replay else 2)
        assert len(run.store.records("lead2_replay")) == int(start_with_replay)

    def pick(option):
        return lambda request: {"request": request["request"], "replyId": option,
                               "selections": [{"groupId": "round", "optionId": option}]}

    with closing(Run.reopen(project, provider, pick("pause"))) as run:
        run.run()
        assert chat.manually_paused(run.store)
        assert not run.store.cursor().decision

    with closing(Run.reopen(project, provider, None)) as run:
        run.run()
        offer = run.store.read(run.store.cursor().decision)
        assert "stalled again with no verdict" in offer["ask"]["proposal"]
        assert "An edit is visible to the next reader." in offer["ask"]["proposal"]
        assert len(run.store.records("lead2_walk_stall")) == (1 if start_with_replay else 2)

    with closing(Run.reopen(project, provider, pick("another"))) as run:
        assert run.step() == "L2-WALK"
        assert run.step() == "L2-WALK"
        assert run.step() == "C"
        _, _, observed = run.store.records("lead2_walk")[-1]
        assert run.store.read(observed["results"][story])["outcome"] == "works"
        if start_with_replay:
            retained = run.store.read(observed["results"][initial])
            assert retained["outcome"] == "works" and retained["source"] == replayed
            monkeypatch.setenv("PROGRESS", "1")
            evidence = tmp_path / "progressing-replay"
            evidence.mkdir()
            ref, reason = replay.run(run.store, project, evidence, [{"id": story, "script": "edit.cjs"}], last)
            assert not reason and run.store.read(ref)["passed"]
