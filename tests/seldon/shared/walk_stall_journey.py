"""Retain process outcomes from a disposable product replay."""

import sys
from contextlib import closing
from pathlib import Path

from seldon.lead2.store import SpecStore
from seldon.shared import providers
from seldon.shared.run import Run


NATIVE = """
import json, sys, time
from pathlib import Path

sys.stdin.read()
while True:
    Path("findings/findings.json").write_text('{"findings": []}', encoding="utf-8")
    print(json.dumps({"type": "item.completed", "item": {"type": "reasoning"}}), flush=True)
    time.sleep(.08)
"""


def walker_fault(tmp_path):
    source = tmp_path / "native.py"
    source.write_text(NATIVE, encoding="utf-8")
    setup = {"providers": providers.roles("codex"), "codexCommand": [sys.executable, str(source)],
             "lead2SilenceSeconds": {"judge": 1.5}}
    return providers.Provider(tmp_path / "calls", setup)


def assert_walker_fault(store, notes, offer, walks):
    from seldon.lead2.common import repeated_work as loop

    assert notes["tier"] == "unchecked" and not notes.get("requiredPromises")
    assert "walker stalled" in offer["ask"]["proposal"] and "unchecked" in offer["ask"]["proposal"]
    assert "walker stalled" in offer["ask"]["notices"][0]
    assert not store.records("lead2_w3_witness")
    stalls = store.records("lead2_w3_stall")
    assert len(stalls) == len(walks) == loop.ROUTE_AFTER
    assert all(row["cleanupVerified"] for _, _, row in stalls)
    item = "w3:" + stalls[-1][2]["target"]
    attempts = loop.history(store, stalls[-1][2]["revision"], [item], work=False)
    assert len(attempts[item]) == len(stalls)
    for _, _, row in stalls:
        stream = Path(row["diagnostics"]).with_name("stdout.bin").read_text(encoding="utf-8")
        assert "reasoning" in stream and (Path(row["evidence"]) / "findings.json").is_file()


def replay_journey(tmp_path, monkeypatch):
    from seldon.lead2.walk import builder_proof, replay
    from seldon.shared import gitwork, processes

    project = tmp_path / "app"
    with closing(Run(project, tmp_path / "scratch", "Track edits.", {}, None, None)) as run:
        store = run.store
        revision = SpecStore(store).snapshot().revision
        evidence = tmp_path / "proof"
        evidence.mkdir()

        def short_attempt(*args, **kwargs):
            return processes.execute(*args, **dict(kwargs, silence_window=.9, timeout=2.8))

        monkeypatch.setattr(builder_proof, "execute", short_attempt)
        monkeypatch.setattr(replay, "execute", short_attempt)
        directory = project / "checks/walk"
        directory.mkdir(parents=True)
        (directory / "edit.cjs").write_text(
            "module.exports = async () => { for (let i = 0; i < 15; i++) {"
            "process.stderr.write('editing'); await new Promise(r => setTimeout(r, 100)); } };",
            encoding="utf-8")
        gitwork.git(project, "add", "checks/walk")

        def deliver(code):
            (project / "suite.py").write_text("import time\n" + code, encoding="utf-8")
            gitwork.git(project, "add", "suite.py")
            tree = gitwork.git(project, "write-tree")
            candidate = gitwork.commit(project, tree, gitwork.git(project, "rev-parse", "HEAD"))
            gitwork.checkout(project, candidate)
            last = dict(candidate=candidate, revision=revision, builder_test=[sys.executable, "suite.py"])
            proof = builder_proof.replay(store, candidate, last)
            assert proof["cleanupVerified"]
            return proof, last

        # A fresh delivery must not inherit the previous candidate's aborted or failing proof.
        silent, _ = deliver("time.sleep(4)")
        noisy, _ = deliver("for _ in range(40):\n print('editing', flush=True); time.sleep(.1)")
        assert silent["status"] == noisy["status"] == "unexercised"
        assert {(row["ruleId"], row["cause"]) for _, _, row in store.records("rule_hit")} == {
            ("replay-silence", silent["id"]), ("replay-ceiling", noisy["id"])}
        failed, _ = deliver("raise SystemExit(1)")
        assert failed["status"] == "failed"
        passed, last = deliver("for _ in range(15):\n print('saved', flush=True); time.sleep(.1)")
        assert passed["status"] == "proven"
        assert builder_proof.replay(store, last["candidate"], last)["id"] == passed["id"]
        ref, _ = replay.run(store, project, evidence, [dict(script="edit.cjs")], last)
        walk = store.read(ref)
        assert walk["cleanupVerified"] and walk["outcomes"]["edit.cjs"] == "passed"
