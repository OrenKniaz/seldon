"""Retain process outcomes from a disposable product replay."""

import sys
from contextlib import closing
from pathlib import Path

from seldon.lead2.store import SpecStore
from seldon.shared import providers
from seldon.shared.run import Run


NATIVE = """
import json, os, sys, time
from pathlib import Path

prompt = sys.stdin.read()
print(json.dumps({"type":"model.call_start","data":{"model":"observed-checker"}}), flush=True)
ledger = Path(os.environ["SELDON_EVIDENCE_DIR"]) / "findings.json"
steps = list(json.loads(Path(os.environ["SELDON_WALK_CHECKLIST"]).read_bytes())["steps"])
if mode in {"walker-ledger", "walker-resume", "walker-edited", "walker-progress"}:
    product = Path(os.environ["SELDON_PRODUCT_DIR"])
    if mode == "walker-ledger" and ledger.exists():
        assert json.loads(ledger.read_bytes())["notTried"]
    elif mode == "walker-ledger":
        # No provider output during the browser wait. Only the same observation grows.
        for i in range(6):
            ledger.write_text(json.dumps({"activity": "Opening" + "." * i}))
            time.sleep(.43)
        ledger.write_text(json.dumps({"notTried": ["Remaining export"]}))
    elif mode == "walker-progress" and ledger.exists():
        assert sys.argv[sys.argv.index("--resume") + 1] == "reader"
        claims = json.loads(ledger.read_bytes())["positiveProofClaims"]
        assert len(claims) == len(steps)
        first = dict(action="Read the count.", evidenceIds=claims[0]["evidenceIds"], witness=claims[0]["witness"])
        answer = dict(tryIt=dict(mainStory="worked", steps=[first]))
        print(json.dumps(dict(type="assistant.message", data=dict(content=json.dumps(answer)))))
        sys.exit()
    elif mode == "walker-progress":
        print(json.dumps({"type":"session.start","data":{"sessionId":"reader"}}), flush=True)
        body = {"positiveProofClaims":[]}
        for step in steps:
            time.sleep(1)
            witness = ledger.parent / (step + ".txt")
            value = " ".join((product / name).read_text() for name in ("board.txt","export.txt"))
            witness.write_text(value)
            body["positiveProofClaims"].append(dict(claim=value, witness="findings/"+witness.name,
                                                     evidenceIds=[step]))
            ledger.write_text(json.dumps(body))
        time.sleep(12)  # All observations are on disk, but the final answer never arrives.
    else:
        counter = Path("runtime/attempt")
        attempt = int(counter.read_text()) + 1 if counter.exists() else 1
        counter.write_text(str(attempt))
        if mode == "walker-edited" and attempt == 1:
            (product / "board.txt").write_text("999")
        if attempt == 1 or mode == "walker-edited" and attempt == 2:
            assert not ledger.exists() and not Path("findings/e1.txt").exists()
            body = {"positiveProofClaims":[]}
        else:
            body = json.loads(ledger.read_bytes())
            first = "e2" if mode == "walker-edited" else "e1"
            assert Path(f"findings/{first}.txt").read_text() == "15 ready"
        key = f"e{attempt}"
        witness = Path(f"findings/{key}.txt")
        observed = " ".join((product / name).read_text() for name in ("board.txt","export.txt"))
        witness.write_text(observed)
        step = steps[0]
        body["positiveProofClaims"].append({"claim":observed, "witness":str(witness), "evidenceIds":[step]})
        if mode == "walker-resume" and attempt == 1:
            # One read cannot establish the result after reopening.
            body["positiveProofClaims"][0]["evidenceIds"].append(steps[1])
            body["notTried"] = [dict(evidenceIds=steps[2:], reason="Not yet reached")]
        if mode == "walker-resume" and attempt == 3:
            body.pop("notTried")
        if mode == "walker-edited":
            body["notTried"] = [dict(evidenceIds=steps[1:], reason="No local access")]
        ledger.write_text(json.dumps(body))
        # One retry exits normally after a single new witness, leaving two steps undone.
        if attempt == 1 or mode == "walker-resume" and attempt == 3:
            time.sleep(12)
    print(json.dumps({"type":"assistant.message","data":{"content":json.dumps({"note":"Read the board."})}}))
    sys.exit()
if mode != "walker-silent":
    if mode == "walker-ceiling" and ledger.exists():
        steps = json.loads(ledger.read_bytes())["positiveProofClaims"][0]["evidenceIds"]
    for _ in range(32 if mode == "walker-stream" else 100):
        if mode == "walker-ceiling":
            Path("findings/read.js").write_text("console.log(15)")
            row = dict(claim="partial count", witness="findings/read.js", evidenceIds=[steps[0]])
            ledger.write_text(json.dumps({"positiveProofClaims": [row] * (_+1)}))
        print(json.dumps({"type":"assistant.tool_call_delta","data":{"toolName":"shell"}}), flush=True)
        time.sleep(.08)
if mode == "walker-stream":
    Path("findings/findings.json").write_text('{"notTried":["Remaining export"]}')
    print(json.dumps({"type":"assistant.message","data":{"content":json.dumps({"note":"Read the board."})}}))
else:
    Path("findings/read.js").write_text("console.log(15)")
    if ledger.exists():
        steps = json.loads(ledger.read_bytes())["positiveProofClaims"][0]["evidenceIds"]
    Path("findings/findings.json").write_text(json.dumps({
        "launchRecipe":"node board.cjs --local", "currentStep":steps[0], "activity":"Reading the counter",
        "positiveProofClaims":[{"claim":"partial count", "witness":"findings/read.js","evidenceIds":[steps[0]]}]}))
    time.sleep(12)
"""


def walker_fault(tmp_path, case):
    source = tmp_path / "native.py"
    source.write_text(f"mode = {case!r}\n" + NATIVE, encoding="utf-8")
    roles = providers.roles("copilot")
    roles["judge"].update(provider="copilot", model="fusion:balance")
    roles["build"]["timeout"] = 3.5 if case in {"walker-ceiling", "walker-progress"} else 8
    setup = {"providers": roles, "copilotCommand": [sys.executable, str(source)],
             "lead2SilenceSeconds": {"judge": 1.5}}
    return providers.Provider(tmp_path / "calls", setup)


def resolve_walk(run, product, walks, case, monkeypatch, tmp_path):
    from seldon.shared import frontdoor

    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    from seldon.lead2.walk import walk_kit

    if case == "kit-skip":
        helper = tmp_path / "browser.cjs"
        helper.write_text("module.exports = async () => {"
                          "throw Object.assign(Error(), {code:'BROWSER_UNAVAILABLE'})}")
        monkeypatch.setattr(walk_kit, "HELPER", helper)
    elif case == "kit-install":
        # Fresh install. No local browser links or global Node packages.
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.delenv("NODE_PATH", raising=False)
    elif case == "kit-ready":
        # A stale global driver must not shadow the shipped one.
        package = tmp_path / "playwright"
        package.mkdir()
        (package / "package.json").write_text("{}")
        (package / "index.js").write_text("throw Error('stale driver')")
        monkeypatch.setenv("NODE_PATH", str(tmp_path))
    run.run()
    state = frontdoor.state(product)
    if case in {"kit-ready", "kit-install"}:
        assert walks and not state["pendingRequests"]
        return
    (ask,) = state["pendingRequests"]
    run.run()
    assert frontdoor.state(product)["pendingRequests"] == [ask]
    if case == "kit-skip":
        assert not walks and "Edge" in ask["ask"]["proposal"] and "Chrome" in ask["ask"]["proposal"]
        assert "Playwright" not in str(ask) and "Setup is incomplete" not in str(ask)
        assert [o["id"] for o in ask["ask"]["groups"][0]["options"]] == ["again", "field", "other"]
    else:
        assert len(walks) == 2 and "observed-checker" in ask["ask"]["proposal"]
    frontdoor.relay_answer(product, ask["request"], replyId="walk", selections=[
        dict(groupId="round", optionId="field")])


def assert_walker_fault(store, notes, offer, walks, case):
    from seldon.lead2.pages.status_read import status

    calls = status(store)["timeCost"]["phases"]["walk"]["calls"]
    assert len(calls) == len(walks)
    for label in calls:
        assert "observed-checker" in label and label in offer["ask"]["proposal"]
    stalls = store.records("lead2_w3_stall")
    hits = [row for _, _, row in store.records("rule_hit") if row["ruleId"].startswith("walk-")]
    assert len(hits) == len(stalls)
    for hit in hits:
        assert hit["ruleId"] in offer["ask"]["proposal"]
    if case == "walker-progress":
        assert not hits and len(walks) == 2 and notes["mainStoryProven"]
        assert all(check["status"] == "passed" for check in notes["requiredPromises"].values())
        return
    if case in {"walker-resume", "walker-edited"}:
        # A retry must finish using only new work. Repeating the whole walk hides lost evidence.
        expected = ["e1", "e2", "e3", "e4"] if case == "walker-resume" else ["e2", "e3", "e4", "e5"]
        assert len(stalls) == (3 if case == "walker-resume" else 1) and notes["tier"] == "w3"
        if case == "walker-resume":
            assert any(hit["ruleId"] == "walk-incomplete" for hit in hits)
        assert all(check["status"] == "passed" for check in notes["requiredPromises"].values())
        files = [row["file"] for _, _, row in store.records("lead2_w3_witness")]
        assert files == [f"findings/{key}.txt" for key in expected]
        # Compare the submitted bytes up to the end of the stable brief, before provider framing.
        original = providers.render_question(walks[0])[0].encode()
        submitted = [(Path(row["folder"]) / "prompt.txt").read_text(encoding="utf-8").encode()
                     for _, _, row in store.records("call_started")]
        assert len(submitted) == len(walks)
        end = submitted[0].index(original) + len(original)
        assert all(prompt.startswith(submitted[0][:end]) for prompt in submitted[1:])
        return
    if case in {"walker-stream", "walker-ledger"}:
        assert not stalls and len(walks) == 2 and "Remaining export" in offer["ask"]["proposal"]
        return
    assert notes["tier"] == "unchecked" and not notes.get("requiredPromises")
    assert "unchecked" in offer["ask"]["proposal"]
    assert offer["ask"]["notices"][0].startswith("Checks unverified")
    assert not store.records("lead2_w3_witness")
    assert len(stalls) == len(walks) == 2
    assert all(row["cleanupVerified"] for _, _, row in stalls)
    limit = "walk-ceiling" if case == "walker-ceiling" else "walk-silence"
    assert all(hit["ruleId"] == limit for hit in hits)
    if case == "walker-silent":
        prompt, _ = providers.render_question(walks[1])
        context = (Path(walks[1]["execution"]["walk"]) / "context.json").read_text(encoding="utf-8")
        assert "partial count" not in prompt
        for text in ("partial count", "node board.cjs --local", "Reading the counter", "read.js",
                     Path(stalls[0][2]["evidence"]).name):
            assert text in context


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
