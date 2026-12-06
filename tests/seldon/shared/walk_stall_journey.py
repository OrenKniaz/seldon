"""A foreground hunt that keeps emitting provider events still escalates a stalled app check."""

import sys
from contextlib import closing
from dataclasses import replace

from seldon.lead2.store import SpecStore
from seldon.shared import providers
from seldon.shared.run import Run

NATIVE = """
import json, os, sys, time
from pathlib import Path

prompt = sys.stdin.read()
if 'Use a different method' not in prompt:
    progress = Path(os.environ['SELDON_WALK_ACTIVITY'] + '.jsonl')
    with progress.open('a') as stream:
        for event in (
            {'kind': 'start', 'check': 'reopen', 'expected': 'The count is restored.'},
            {'kind': 'step', 'check': 'reopen', 'id': 'opened'},
        ):
            print(json.dumps(dict(event, pid=os.getpid())), file=stream)
    while True:
        print(json.dumps({'type': 'item.completed', 'item': {'type': 'reasoning'}}), flush=True)
        time.sleep(.08)
answer = dict(note='Reopened using a shorter path.', probes=[], questions=[])
print(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(answer)}}))
print(json.dumps({'type': 'turn.completed'}))
"""


def stall_journey(tmp_path, monkeypatch):
    source = tmp_path / "native.py"
    source.write_text(NATIVE, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(source)],
             "lead2SilenceSeconds": {"judge": 4}}
    native = providers.Provider(tmp_path / "calls", setup)

    class Provider:
        def invoke(self, question, started):
            assert question["kind"] == "LEAD2-HUNT"
            return native.invoke(question, started)

    project = tmp_path / "app"
    provider = Provider()
    with closing(Run(project, tmp_path / "scratch", "Track edits.", setup, provider, None)) as run:
        store = run.store
        cursor = store.cursor()
        revision = SpecStore(store).snapshot().revision
        plan = store.record("lead2_plan", {"build_order": [{"outcome": "Track edits"}]})
        approval = store.record("approval", {"subject": {"plan": plan, "lead2_revision": revision},
                                            "demonstrations": [], "scripted": True})
        delivery = store.record("lead2_return", dict(candidate=cursor.candidate, revision=revision,
                                                    outcome="done", code_map=[]))
        target = store.record("lead2_walk_target", {"delivery": delivery, "demo": None})
        store.cursor(replace(cursor, state="L2-WALK", B=approval, leadReturn=delivery))
        pause = run.run()
        assert pause.state == "L2-WALK"
    with closing(Run.reopen(project, provider, None)) as run:
        run.run()
    with closing(Run.reopen(project, provider, None)) as run:
        run.run()
    with closing(Run.reopen(project, provider, None)) as run:
        run.run()
        store = run.store
        offers = store.records("decision_request")
        assert offers[-1][2]["gate"] == "Walk stall", store.records("lead2_fault")
        stalls = [row for _, _, row in store.records("lead2_walk_stall")]
        assert len(stalls) == 3
        assert all(row["target"] == target and row["lastStep"] == "opened" and row["cleanupVerified"]
                   and row["verdict"] is None for row in stalls)

    def answer(request):
        if request["gate"] == "Walk stall":
            return dict(request=request["request"], replyId="carry-stall",
                        selections=[dict(groupId="round", optionId="report")])
        from seldon.shared.decisions import Waiting

        raise Waiting()

    with closing(Run.reopen(project, provider, answer)) as run:
        end = run.run()
        assert end.state == "C", run.store.records("lead2_fault")
        assert len(run.store.records("lead2_hunt")) == 1
        from seldon.shared import rule_hits

        hits = rule_hits.rows(run.store)
        clocks = [row for row in hits if row["ruleId"] == "walk-foreground-silence"]
        assert [run.store.read(row["cause"])["lastStep"] for row in clocks] == ["opened"] * 3
        (limit,) = [row for row in hits if row["ruleId"] == "walk-stall-attempts"]
        assert (limit["itemId"], limit["count"], limit["disposition"]) == ("reopen", 3, "carry-unverified")


def replay_journey(tmp_path, monkeypatch, runner, scenario):
    from seldon.lead2.walk import builder_proof, hunt_replay, replay
    from seldon.shared import gitwork, processes

    project = tmp_path / "app"
    with closing(Run(project, tmp_path / "scratch", "Track edits.", {}, None, None)) as run:
        store = run.store
        revision = SpecStore(store).snapshot().revision
        evidence = tmp_path / "proof"
        evidence.mkdir()
        module = {"builder": builder_proof, "hunt": hunt_replay, "walk": replay}[runner]

        def short_attempt(*args, **kwargs):
            return processes.execute(*args, **dict(kwargs, silence_window=.9, timeout=2.8))

        monkeypatch.setattr(module, "execute", short_attempt)
        if runner == "walk":
            directory = project / "checks/walk"
            directory.mkdir(parents=True)
            (directory / "edit.cjs").write_text(
                "module.exports = async () => { for (let i = 0; i < 15; i++) {"
                "process.stderr.write('editing'); await new Promise(r => setTimeout(r, 100)); } };",
                encoding="utf-8")
        else:
            code = {
                "healthy": f"for _ in range(15):\n os.write({1 if runner == 'builder' else 2}, b'x'); time.sleep(.1)",
                "silent": "time.sleep(4)",
                "chatty": "for _ in range(40):\n print('{\"type\":\"log\"}', flush=True); time.sleep(.1)",
                "failed": "raise SystemExit(1)",
            }[scenario]
            (project / "suite.py").write_text("import os, time\n" + code, encoding="utf-8")
        gitwork.git(project, "add", "checks/walk" if runner == "walk" else "suite.py")
        tree = gitwork.git(project, "write-tree")
        candidate = gitwork.commit(project, tree, store.cursor().candidate)
        gitwork.checkout(project, candidate)
        last = dict(candidate=candidate, revision=revision, builder_test=[sys.executable, "suite.py"])
        if runner == "builder":
            proof = builder_proof.replay(store, "delivery", last)
            assert proof == builder_proof.replay(store, "delivery", last)
            assert len(store.records(builder_proof.RECORD)) == 1
            status = proof["status"]
        elif runner == "hunt":
            work = dict(**last, target="walk", evidence=str(evidence))
            proof = hunt_replay.run(store, work, lambda: candidate, "finding",
                                    dict(executable=sys.executable, arguments=["suite.py"]))
            status = proof["outcome"]
        else:
            ref, _ = replay.run(store, project, evidence, [dict(script="edit.cjs")], last)
            proof = store.read(ref)
            status = proof["outcomes"].get("edit.cjs")
        assert proof["cleanupVerified"]
        hits = [row for _, _, row in store.records("rule_hit")]
        if scenario in {"silent", "chatty"}:
            assert status == "unexercised"
            (hit,) = hits
            assert hit["ruleId"] == {"silent": "replay-silence", "chatty": "replay-ceiling"}[scenario]
            assert hit["cause"] == proof["id"]
            assert "Inspect" in proof["reason"] and "exit" in proof["reason"]
        else:
            expected = "failed" if scenario == "failed" else "proven" if runner == "builder" else "passed"
            assert status == expected, proof
            assert not hits
