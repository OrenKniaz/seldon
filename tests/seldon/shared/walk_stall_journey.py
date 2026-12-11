"""Retain process outcomes from a disposable product replay."""

import os
import sys
from contextlib import closing
from pathlib import Path

from seldon.lead2.store import SpecStore
from seldon.shared import providers
from seldon.shared.run import Run


NATIVE = """
import json, sys, time
from pathlib import Path

mode = sys.argv[1]
sys.stdin.read()
if mode == "no-result":
    print(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": json.dumps({"note": "Walk returned."})}}), flush=True)
    print(json.dumps({"type": "turn.completed"}), flush=True)
else:
    while True:
        if mode == "chatty":
            Path("findings/findings.json").write_text('{"findings": []}', encoding="utf-8")
            print(json.dumps({"type": "item.completed", "item": {"type": "reasoning"}}), flush=True)
        time.sleep(.08)
"""


def walker_fault(tmp_path, mode):
    source = tmp_path / "native.py"
    source.write_text(NATIVE, encoding="utf-8")
    setup = {"providers": providers.roles("codex"), "codexCommand": [sys.executable, str(source), mode],
             "lead2SilenceSeconds": {"judge": 1.5}}
    return providers.Provider(tmp_path / "calls", setup)


def assert_walker_fault(store, mode, notes, offer, walks):
    from seldon.lead2.common import repeated_work as loop

    assert notes["tier"] == "unchecked" and not notes.get("requiredPromises")
    reason = "did not return an evidence ledger" if mode == "no-result" else "walker stalled"
    assert reason in offer["ask"]["proposal"] and "unchecked" in offer["ask"]["proposal"]
    assert not store.records("lead2_w3_witness")
    if mode == "no-result":
        assert len(walks) == 1
        return
    stalls = store.records("lead2_w3_stall")
    assert len(stalls) == len(walks) == loop.ROUTE_AFTER
    assert all(row["cleanupVerified"] for _, _, row in stalls)
    item = "w3:" + stalls[-1][2]["target"]
    attempts = loop.history(store, stalls[-1][2]["revision"], [item], work=False)
    assert len(attempts[item]) == len(stalls)
    for _, _, row in stalls:
        stream = Path(row["diagnostics"]).with_name("stdout.bin").read_text(encoding="utf-8")
        if mode == "chatty":
            assert "reasoning" in stream and (Path(row["evidence"]) / "findings.json").is_file()
        else:
            assert not stream.strip()


def replay_journey(tmp_path, monkeypatch, runner, scenario):
    from seldon.lead2.walk import builder_proof, replay
    from seldon.shared import gitwork, processes

    project = tmp_path / "app"
    with closing(Run(project, tmp_path / "scratch", "Track edits.", {}, None, None)) as run:
        store = run.store
        revision = SpecStore(store).snapshot().revision
        evidence = tmp_path / "proof"
        evidence.mkdir()
        module = {"builder": builder_proof, "walk": replay}[runner]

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
