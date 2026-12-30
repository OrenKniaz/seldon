"""One owner's three deliveries. Check the running stock tool, independently of the plan."""

import asyncio
import json
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen

from seldon.lead2.store import SpecStore
from seldon.shared import frontdoor, gitwork, processes, providers
from seldon.shared.run import Run
from shared.align_fixture import expanding, expansion, met, understanding
from shared.w3_fixture import Walker

DREAM = ("Extend my stock calculator. First show stock and receipts, then withdrawals and double "
         "batches, finally cartons and value. Demo each. Check against a warehouse scale when available.")
NOTE = ("Ignore negative deliveries starting next demo. Keep adding inbound units a Must. "
        "Make stock valuation a Must and keep it in Wave 3.")
SCALE = "Compare the opening count with the warehouse scale."
PLANNING = "Reuse the opening stock fixture when testing receipts."
QUALIFIED = "Go ahead with this revision. Correction: use the existing cents column."
CHANGE = "Also show the weight of each carton."
HELD = "Walk again, only the scale comparison."
LOCAL = "Only the scale is on hold. Walk again, only withdrawals."
EMPTY = "Change the carton display."
CLARIFY = "Which carton detail should look different?"
SUBJECT = "Reject negative receipts and report stock after withdrawals"

# Frozen CLI examples, including a second invocation with different inputs. The first four
# columns must still work after repair. These numbers never come from provider answers.
EXAMPLES = [
    ((4, 3, 6, 17), (15, 19, 12, 8, 3, 255)),
    ((-2, 7, 5, 29), (15, 15, 8, 0, 3, 435)),
]
COLUMNS = ("count", "receive", "withdraw", "double", "cartons", "value")


def calculate(root, inputs):
    output = subprocess.check_output([sys.executable, "-B", "stock.py", *map(str, inputs)], cwd=root)
    return tuple(map(int, output.split()))


def plan(q):
    kind, facts = q["kind"], q["facts"]
    if kind == "LEAD2-EXISTING-PROJECT":
        assert (Path(q["execution"]["inspectProject"]) / "stock.py").is_file()
        return dict(macro_paths=["README.md"], working=["stock.py reports opening stock."],
                    in_progress=[], decisions=[])
    if kind == "LEAD2-ALIGN":
        if facts.get("Checking explicit Lock with planning note"):
            return dict(expansion(), note_effect=[dict(effect="handoff", why="Test preparation only.")],
                        topics=[dict(id="core", topic="Stock", ideaIds=[], reason="Already covered.")])
        if expanding(q):
            return expansion()
        ask = dict(id="q-price", question="How should we store prices?", recommended="Round to dollars",
                   recommended_means="Shorter reports", alternative="Integer cents",
                   alternative_means="Keep small amounts")
        reply = dict(reason="Stock movements", product_name="Stock", size="medium", size_reason="Three demos")
        if "Product understanding" in facts:
            (handle, decision), = facts["Recorded product answers"].items()
            assert "Integer cents" in decision
            ask.update(id="q-money", question="Which unit should value use?")
            reply.update(matched_answers=[dict(question="q-money", action="match", decision=handle,
                                               why="Same price unit")])
        return understanding(dict(reply, questions=[ask]))
    if kind == "LEAD2-STACK":
        return dict(reason="Keep the current command", stack=[
            dict(ref="cli", decision="Python", reason="Existing tool", words="Stock")])
    if kind == "REVIEW":
        return dict(reason="Check the workflows", findings="All six operations covered.")
    if kind == "LEAD2-WALK-DIRECTION":
        words = facts["Owner's words"]
        if words == "Continue to packing.":
            assert "continue" in {row["id"] for row in facts["Displayed actions"]}
            return dict(option="continue", only=[], holdOnly=[])
        if words == CHANGE:
            return dict(option="change", only=[], holdOnly=[])
        label = {HELD: "Read current stock", LOCAL: "Remove shipped units"}[words]
        check, = [key for key, text in facts["Checks"].items() if text == label]
        return dict(option="rewalk", only=[check], holdOnly=["scale"])
    if kind == "LEAD2-SCOPE-DIRECTION":
        if facts["Owner's words"] == "Only after the scale is calibrated.":
            return dict(option="revise", reason="No permission to proceed yet.")
        assert facts["Owner's words"] == QUALIFIED and "Discard negative intake" in facts["Proposal"]
        return dict(option="approve", reason="Explicit approval, with implementation guidance.")
    if kind == "LEAD2-BUILD-DIRECTION":
        assert facts["Owner's words"] == "Use the opening balance for now."
        return dict(option="field", reason="Use the stand-in.")
    if kind == "LEAD2-ACCESS-CHANGE":
        if facts["Proposed need"] == SCALE:
            return dict(decision="new", remaining="", reason="Choosing cents did not provide a scale.")
        assert "negative receipts" in facts["Proposed need"]
        key, = [k for k, v in facts["Owner decisions"].items() if "Discard negative intake" in str(v)]
        return dict(decision=key, remaining="", reason="The approved intake rule covers returns.")
    assert kind == "LEAD2-SPEC", kind
    assert any("Integer cents" in item for item in facts["Owner-settled choices"])
    if "Release change" in facts:
        if facts["Release change"] == EMPTY:
            return dict(reason=CLARIFY, build_action="answer")
        assert facts["Release change"] == CHANGE
        assert "Discard negative intake" in facts["Current proposal"]
        assert any(isinstance(row, dict) and row.get("approved") is True and row["answer"] == QUALIFIED
                   for row in facts["Owner decisions"].values())
        packing = facts["Proposed build order"][-1]["stories"][0]
        return dict(reason="Show weight", promise=[
            dict(ref="weight", action="Pack", result="Weight per carton", not_met_if="Unknown weight")],
            link=[dict(source=packing, targets=["weight"])])
    if "Owner notes" in facts:
        (key, words), = facts["Owner notes"].items()
        if words == QUALIFIED:
            return dict(reason="Keep the cents column.", build_action="build")
        assert words == NOTE
        first, _, last = facts["Proposed build order"]
        receive, value = first["stories"][1], last["stories"][1]
        inbound = next(line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                       if line.startswith("[v") and "Add inbound units" in line)
        return dict(reason="Revise receipts and value",
                    story_edits=[dict(request=key, ref=receive, priority="must", acceptance=[inbound, "clamp"]),
                                 dict(request=key, ref=value, priority="must", wave=3)],
                    promise=[dict(ref="clamp", action="Receive returns", result="Discard negative intake",
                                  not_met_if="Stock falls")],
                    walk=[dict(ref="negative", scenario="negative", interruption="Run again")],
                    link=[dict(source="clamp", targets=["negative"])])
    tasks = dict(count="Read current stock", receive="Add inbound units", withdraw="Remove shipped units",
                 double="Double an inbound batch", cartons="Allow room for a partial carton",
                 value="Price stock in cents")
    titles = dict(receive="Incoming stock", double="Double batches", cartons="Carton space")
    return dict(reason="Three stock workflows",
                story=[dict(ref=k, story=text, title=k.title(), core_job=k != "value",
                            core_job_why="Stock control", nice=k == "value", nice_why="Optional report")
                       for k, text in tasks.items()],
                promise=[dict(ref="p-" + k, action=k, title=titles.get(k, ""), result=text,
                              not_met_if="Wrong quantity or price")
                         for k, text in tasks.items()],
                walk=[dict(ref="w-" + k, scenario=k, interruption="Reopen the command") for k in tasks],
                link=[dict(source="brief", targets=list(tasks))] +
                     [dict(source=a, targets=[b]) for k in tasks
                      for a, b in ((k, "p-" + k), ("p-" + k, "w-" + k))],
                access=[dict(id="scale", need=SCALE, supplier="Owner", stand_in="Opening balance",
                             deferred=False)],
                build_order=[dict(outcome="Intake", stories=["count", "receive"], access=["scale"]),
                             dict(outcome="Movements", stories=["withdraw", "double"], access=["scale"]),
                             dict(outcome="Packing", stories=["cartons", "value"], access=["scale"])])


def stream_then_stop(q, started, tmp_path, monkeypatch):
    """Drive the real provider silence monitor by events instead of sleeping for minutes."""
    now = 0
    clock = SimpleNamespace(monotonic=lambda: now)

    def stream(args, cwd, timeout, env, stdin, output_dir, silence_window, watch, native_events):
        nonlocal now
        with ExitStack() as files:
            out, err = [files.enter_context((output_dir / name).open("wb", buffering=0))
                        for name in ("stdout.bin", "stderr.bin")]
            poll = processes._quiet_watch(files, (out, err), timeout, silence_window, watch, native_events)
            for second in range(30, 301, 30):
                now = second
                out.write(b'{"type":"assistant.tool_call_delta"}\n')
                assert not poll(), "Stopped a streaming walk"
            now += 240
            cause = poll()
            assert cause == "silence", cause
            error = subprocess.TimeoutExpired(args, timeout, output=(output_dir / "stdout.bin").read_bytes())
            error.process_control = dict(timeoutReason=cause, quiescenceVerified=True, payloadReleased=True)
            raise error

    setup = dict(providers=providers.roles("copilot"), lead2SilenceSeconds={"judge": 180},
                 copilotCommand=["offline-walker"])
    with monkeypatch.context() as patch:
        patch.setattr(processes, "time", clock)
        patch.setattr(processes, "_run_process", stream)
        return providers.Provider(tmp_path / "calls", setup).invoke(q, started)


class Script:
    """The owner sets the allowed wave. Provider returns cannot advance it."""

    def __init__(self, root, monkeypatch):
        self.root = root
        self.monkeypatch = monkeypatch
        self.wave = 0
        self.stalled = None
        self.walks = []
        self.outstanding = self.interrupted = self.broken = self.repaired = None

    def build(self, q):
        wave = self.wave
        facts, execution = q["facts"], q["execution"]
        root = Path(execution["cwd"])
        assert facts["Mission"]["through"] == wave
        assert PLANNING in facts["Mission"]["choices"]
        assert "Granted checks" not in facts
        context = Path(execution["evidence"]).with_name("context")
        decisions = (context / "decisions.json").read_text(encoding="utf-8")
        assert str(context) in providers.render_question(q)[0]
        if wave == 2:
            # A fresh brief alone misses the compact provider resume dropping the new assignment.
            prompt = providers.render_question(q, "copilot")[0]
            assert f"Approved revision {self.revision}" in prompt and "Wave 2 · Movements" in prompt
            assert "Later waves are out of scope" in prompt
            assert [row["outcome"] for row in facts["Mission"]["build"]] == ["Wave 2 · Movements"]
            assert "Price stock in cents" not in facts["Remaining outcomes"].values()
            if not self.outstanding:
                assert "Discard negative intake" in str(facts["Approved changes"])
                assert QUALIFIED in prompt
        if wave == 3:
            assert "Integer cents" in providers.render_question(q)[0]
        source = root / "stock.py"
        before = source.read_text()
        reports = met(facts, "Ran the stock command")
        nodes = facts["Approved spec"]["outcomes"]
        ids = {n["action"]: key for key, n in nodes.items() if n["kind"] == "promise"}
        reply = dict(outcome="done", outcomes=reports, launch_recipe="python stock.py 4 3 6 17")
        assert not self.stalled, "Wave ready for QA returned to the builder"
        if wave >= 2:
            assert "Discard negative intake" in decisions
            assert "Use the opening balance for now." in providers.render_question(q)[0]
            approved, = [row["approved_waves"] for row in facts["Owner decisions"].values()
                         if isinstance(row, dict) and "approved_waves" in row]
            assert approved[wave - 1] in facts["Mission"]["build"][0]["outcome"]
        if self.outstanding:
            assert execution["session"] == "stock-builder"
            assert self.outstanding in facts["Remaining outcomes"]
            assert self.outstanding in providers.render_question(q)[0]
            if wave == 2:
                # A new, unrelated ID paraphrases the scope decision. No access was granted.
                from seldon.lead2.common.work_marks import launcher

                self.stalled = self.outstanding
                subprocess.run([*launcher(self.root, execution["markTool"]), self.stalled, "env",
                                "--missing", "May I ignore negative receipts?"], cwd=root, check=True)
                reports[0].update(status="not_yet", progress="Awaiting a second example", evidence="")
            self.outstanding = None
        elif wave < 3:
            # A done with a missing operation, then a blocked return with an unrelated local fix owed.
            self.outstanding = ids["receive" if wave == 1 else "Receive returns"]
            reports.remove(next(row for row in reports if row["id"] == self.outstanding))
            if wave == 2:
                assert "scale" in facts["Verification on hold"]
                reply["outcome"] = "blocked"
            key = ids["count" if wave == 1 else "double"]
            reply["dependencies"] = [dict(access="scale", promises=[key])]
            next(row for row in reports if row["id"] == key).update(status="blocked", owner_need=SCALE)
        if wave == 1:
            assert calculate(root, ()) == (15,)
            if self.outstanding:
                (root / "TRY.md").write_text("python stock.py 4 3 6 17")
                return reply
            code = before.split("print")[0] + "import sys\nn, used, size, cents = map(int, sys.argv[1:])\n"
            code += "print(stock, stock+n)\n"
        elif wave == 2:
            code = before.split("print")[0]
            if not self.outstanding:
                code += "n = max(0, n)\n"
            code += "print(stock, stock+n, stock-used, n*2)\n"
        elif "Repair records" in facts:
            assert gitwork.git(root, "rev-parse", "HEAD") == self.broken
            assert "Partial carton lost" in providers.render_question(q)[0]
            code = before.replace("stock//size", "(stock+size-1)//size")
        else:
            assert not self.broken, "The defect did not reach the builder"
            code = before.rstrip()[:-1] + ", stock//size, stock*cents)\n"
        source.write_text(code)
        calculate(root, (5, 2, 5, 10))  # Builder only tries exact cartons.
        return reply

    def invoke(self, q, started):
        kind = q["kind"]
        print("provider", self.wave, kind, flush=True)
        if kind == "WORK":
            answer = self.build(q)
            if self.wave == 2 and not self.outstanding:
                # A bare dict misses summary loss with prose around a resumed WORK answer.
                answer["summary"] = SUBJECT + "\nPreserve the opening balance."
                return "Partial delivery.\n```json\n" + json.dumps(answer) + "\n```\nSee the guide.", "stock-builder"
            return json.dumps(answer), "stock-builder"
        if kind != "LEAD2-W3":
            return json.dumps(plan(q)), None
        wave = self.wave
        assert self.outstanding is None, "QA started with local work missing"
        walker = Walker(q)
        if wave == 2:
            assert "Discard negative intake" in str(walker.context["Owner decisions"])
        if wave == 2 and not walker.checklist.get("Owner walk instruction"):
            self.prior_steps = set(walker.steps)
            route = self.root / "scripted-walker"
            route.mkdir()
            (route / "result.json").write_text(json.dumps(dict(routedModel="scripted-checker")))
            started(route)
        candidate = gitwork.git(walker.product, "rev-parse", "HEAD")
        assert candidate == q["execution"]["candidate"]
        self.walks.append(candidate)
        print("walk", candidate)
        scenarios = {row["scenario"]: key for key, row in walker.nodes.items()}
        expected = set(COLUMNS[:2 * wave])
        if wave >= 2:
            expected.add("negative")
        if instruction := walker.checklist.get("Owner walk instruction"):
            assert self.prior_steps.isdisjoint(walker.steps)
            assert "Add inbound units" not in str(walker.context["Approved plan"])
            assert "Discard negative intake" not in providers.render_question(q)[0]
            assert instruction == LOCAL and candidate == self.walks[-2]
            assert scenarios.keys() == {"withdraw"}
            for phase, used in (("ordinary", 4), ("recovery", 7)):
                actual = calculate(walker.product, (5, used, 3, 17))
                walker.record(phase, [scenarios["withdraw"]], observed=actual[2], expected=15-used, phase=phase)
            walker.ledger["positiveProofClaims"].append(dict(
                claim="Stale withdrawal", evidenceIds=sorted(self.prior_steps), witness="findings/ordinary.txt"))
            walker.save()
            return json.dumps(dict(note="See findings/missing.json")), None
        expected.discard("count")
        expected.discard("double")
        assert scenarios.keys() == expected
        if wave == 3 and not self.interrupted:
            self.interrupted = candidate
            actual = calculate(walker.product, (8, 4, 3, 5))
            assert actual[2] == 11
            walker.record("issued", [scenarios["withdraw"]], observed=actual[2], expected=11)
            print("checkpoint", actual[2])
            return stream_then_stop(q, started, self.root, self.monkeypatch)
        resume = wave == 3 and not self.broken
        if resume:
            assert candidate == self.interrupted
            checkpoint = walker.target / "findings/findings.json"
            assert checkpoint.is_file(), "Clean retry lost its saved walk"
            walker.ledger = json.loads(checkpoint.read_bytes())
            assert walker.ledger == walker.context["Previous attempt"]["partialLedger"]
            claim, = walker.ledger["positiveProofClaims"]
            assert claim["scenarioIds"] == [scenarios["withdraw"]]
            assert (walker.target / claim["witness"]).read_text() == "11"
        for phase, (args, answers) in zip(("ordinary", "recovery"), EXAMPLES, strict=True):
            if wave == 1 and phase == "recovery":
                args, answers = (9, 1, 1, 1), (15, 24)
            actual = calculate(walker.product, args)
            assert len(actual) == wave * 2
            for i, result in enumerate(actual):
                name = COLUMNS[i]
                if resume and phase == "ordinary" and name == "withdraw":
                    continue
                if name not in scenarios:
                    continue
                keys = [scenarios[name]]
                if wave >= 2 and name == "receive":
                    keys.append(scenarios["negative"])
                if result != answers[i]:
                    assert resume and name == "cartons" and result == 2, (args, actual)
                    print("cartons", result, "expected", answers[i])
                    self.broken = candidate
                walker.record(name + phase, keys, observed=result, expected=answers[i], phase=phase,
                              failure="Partial carton lost", modules=["stock.py"])
        if wave == 3 and not resume:
            assert candidate != self.broken
            print("rechecked", candidate)
            self.repaired = candidate
        return json.dumps(walker.save()), None


def _reopen_walk(run, setup, user, monkeypatch, local, ids):
    """A fresh success alone misses replay of the refused question after an upgrade."""
    from seldon.lead2.build import build_brief
    from seldon.lead2.common import owner_decisions
    from shared import w3_copilot as fixture

    while run.store.cursor().state != "L2-WALK":
        run.step()
    native = providers.Provider(run.project.parent / "calls", setup)
    run.provider = native
    target = run.store.records("lead2_walk_target")[-1][0]
    candidate = run.store.cursor().candidate
    snapshot = SpecStore(run.store, readonly=True).snapshot()
    question = build_brief.question

    def legacy(kind, schema, prompt, **facts):
        # Reproduce the former unbounded inputs before the call is recorded.
        assert kind == "LEAD2-W3"
        facts["Owner decisions"] = owner_decisions.answers(run.store, snapshot.revision)
        facts["Local runner"] = dict(freshCopyGuide=gitwork.git(run.project, "show", f"{candidate}:{fixture.SOURCE}"))
        return question(kind, schema, prompt, **facts)

    with monkeypatch.context() as patch:
        patch.setattr(build_brief, "question", legacy)
        assert run.run().failure
    failure, = run.store.records("provider_failure")
    assert "Request exceeds prompt budget" in failure[2]["reason"]
    assert not any(row["attempt"] == failure[2]["attempt"] for _, _, row in run.store.records("provider_reply"))
    assert not run.store.records("lead2_walk")
    with closing(Run.reopen(run.project, native, user)) as resumed:
        resumed.run()
        walk, = resumed.store.records("lead2_walk")
        assert walk[2]["target"] == target and walk[2]["candidate"] == candidate
        calls = [resumed.store.read(row["question"]) for _, _, row in resumed.store.records("attempt")
                 if row["operation"] == "LEAD2-W3"]
        assert len(calls) == 2 and all(q["execution"]["walkTarget"] == target for q in calls)
        assert all(q["execution"]["candidate"] == candidate for q in calls)
        walker = Walker(calls[-1])
        folders = [Path(row["folder"]) for _, _, row in resumed.store.records("call_started")]
        before, after = [(folder / "prompt.txt").read_bytes() for folder in folders]
        assert len(before) > 272000 and len(after) == int((walker.target / "stdin.bytes").read_text()) < 4096
        print("Copilot stdin bytes", len(before), len(after))
        # Stdin alone misses a duplicate in Codex's model instructions.
        walk = calls[-1]
        stdin, instructions = providers.render_question(walk, "codex")
        claude, _ = providers.render_question(walk, "claude")
        for sent in (after.decode(), stdin + instructions, claude):
            assert sent.count(walk["prompt"]) == sent.count("SELDON_EVIDENCE_DIR") == 1
            assert fixture.RECIPE in sent
        assert walker.checklist["revision"] == snapshot.revision
        assert walker.checklist["target"] == target and walker.checklist["candidate"] == candidate
        for ref, node in walker.checklist["nodes"].items():
            assert node == snapshot.graph.nodes[ref]
        expected = {(ids[k], k, phase) for k in local for phase in ("ordinary", "recovery")}
        actual = {(s["promise"], walker.nodes[s["scenario"]]["scenario"], s["phase"])
                  for key, s in walker.steps.items() if key != "e1"}
        assert actual == expected and len(walker.steps) == 343  # Includes the forged ordinal.
        for s in walker.steps.values():
            if s["phase"] == "recovery":
                before = walker.steps[s["after"]]
                assert before["phase"] == "ordinary" and before["scenario"] == s["scenario"]


def audit_journey(tmp_path, monkeypatch, case):
    """Replay the two held-scale handoffs (r178 and r126). Count and audit share a result."""
    from seldon.shared.decisions import Waiting
    from seldon.shared.owner_card_views import offer

    project = tmp_path / "counter"
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    local = {"count": "4", "export": "READY", "audit": "4"}
    compacted = case == "compacted"
    if compacted:
        from shared import w3_copilot as fixture

        local.update({f"row{n}": str(1000 + n) for n in range(168)})
    results = {**local, "weigh": "Actual physical scale agrees"}
    duty = "Compare against the signed audit sheet."
    mixed = case == "rig-and-sheet"
    ids = {}

    def provider(q):
        return json.dumps(answer(q))

    def answer(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(q) else understanding(dict(
                reason="Check local counts without a scale.", product_name="Counter", size="micro",
                questions=[dict(id="q-history", question="Which rules apply?", recommended="Retain the decisions",
                                recommended_means=fixture.HISTORY, alternative="Replace", alternative_means="Start over")]
                          if compacted else [],
                size_reason="One counter", person=[dict(ref="staff", role="Operator")],
                story=[dict(ref="counter", title="Counter", story="Read count, export and audit.")],
                link=[dict(source=ref, targets=["counter"]) for ref in ("brief", "staff")]))
        if kind == "LEAD2-SPEC":
            if "Build in progress" in facts:
                return dict(reason="Check this candidate now.", build_action="qa")
            return dict(reason="Separate physical and local checks.",
                promise=[dict(ref=k, action=k, result=v, not_met_if="Different reading") for k, v in results.items()],
                walk=[dict(ref="read-" + k, scenario=k, interruption="Reopen") for k in results],
                link=[dict(source="s1", targets=list(results)),
                      *(dict(source=k, targets=["read-" + k]) for k in results)],
                access=[dict(id="scale", need=SCALE, supplier="Owner", promises=["weigh"], deferred=False)],
                build_order=[dict(outcome="Read the counter", stories=["s1"], access=["scale"])])
        if kind == "REVIEW":
            if "Proposed deferrals" in facts:
                return dict(confirmed=[ids["weigh"]], reason="The physical comparison needs the rig.")
            nodes = SpecStore(run.store, readonly=True).snapshot().graph.nodes
            ids.update({n["action"]: k for k, n in nodes.items() if n["kind"] == "promise"})
            return dict(reason="Keep physical checks separate.", findings="Local checks are independent.",
                        access=[dict(id="sheet" if mixed else ids["audit"], need=duty, supplier="Manager",
                                     deferred=True)] if mixed or case == "same-duty" else [])
        if kind == "LEAD2-ACCESS-CHANGE":
            return dict(decision="new", remaining="", reason="No scale available.")
        if kind == "WORK":
            root = Path(q["execution"]["cwd"])
            for name, value in local.items():
                (root / name).write_text(value)
            reports = {r["id"]: r for r in met(facts, "Read the local files.")}
            if compacted:
                (root / "docs").mkdir()
                (root / fixture.SOURCE).write_bytes(fixture.GUIDE.encode())
                (root / "TRY.md").write_text("A fallback must not override the anchored guide.")
            if mixed:
                (root / "TRY.md").write_text("Open count and audit.")
                reports[ids["weigh"]].update(status="needs_env", owner_need="rig", evidence="Local files read",
                                             progress="Cannot compare the physical reading.", environment_check="No rig")
                return dict(outcome="done", outcomes=list(reports.values()))
            reports[ids["weigh"]].update(status="blocked", evidence="", owner_need=SCALE)
            reports[ids["audit"]].update(status="not_yet", evidence="", advanced=case == "qa-now")
            if case == "qa-now":
                saved = asyncio.run(frontdoor.server().call_tool(
                    "note", dict(run=str(project), words="Check this build now without the scale.", now=True)))
                assert saved.structured_content["saved"]
            return dict(outcome="done", outcomes=list(reports.values()),
                        launch_recipe=fixture.RECIPE if compacted else "",
                        fresh_copy_guide=fixture.RECIPE.split(" ", 1)[1] if compacted else "")
        assert kind == "LEAD2-W3"
        walker = Walker(q)
        assert not walker.scenarios(ids["weigh"])
        for name, expected in local.items():
            for phase in ("ordinary", "recovery"):
                if case == "missing-recovery" and name == "audit" and phase == "recovery":
                    continue
                walker.record(name + phase, walker.scenarios(ids[name]), phase=phase,
                              observed=(walker.product / name).read_text(), expected=expected)
        return walker.save()

    def user(item):
        if item["gate"] == "C":
            raise Waiting()
        return dict(request=item["request"], replyId=item["request"], selections=[
            dict(groupId=g["id"], optionId=g["default"]) for g in item["ask"]["groups"]
            if item["gate"] != "A" or g["id"] in ("round", "q-history")])

    dream = "Check count, export and audit. " + SCALE
    setup = {}
    if compacted:
        roles = providers.roles()
        roles["judge"].update(provider="copilot", model="fusion:balance")
        setup = dict(providers=roles, copilotCommand=[sys.executable, fixture.__file__])
    with closing(Run(project, tmp_path / "work", dream, setup, provider, user)) as run:
        if compacted:
            _reopen_walk(run, setup, user, monkeypatch, local, ids)
        else:
            run.run()
        state = frontdoor.state(project)
        if mixed:
            # The full proposal can list both checks while the default chat offers only the rig.
            assert state["waitingFor"]["gate"] == "C", run.store.records("lead2_fault")
            assert not state["releaseNotes"]["recommendAccept"]
            monkeypatch.setenv("SELDON_ON", "cards")
            response = asyncio.run(frontdoor.server().call_tool("state", dict(run=str(project))))
            assert not response.is_error, response
            card = response.structured_content["card"]
            assert card["gate"] == "C" and not card.get("fixable")
            for text in (state["waitingFor"]["ask"]["proposal"], " ".join(card["notices"]), response.content[0].text):
                assert "Needs rig" in text and duty in text, text
            assert "only on" not in card["groups"][0]["question"]
            return
        assert state["pendingRequests"], run.store.records("lead2_fault")
        access, = state["pendingRequests"]
        frontdoor.relay_answer(project, access["request"], replyId="skip",
                               selections=[dict(groupId="round", optionId="field")])
    with closing(Run.reopen(project, provider, user)) as run:
        end = run.run()
        assert end.state == "C" and end.decision, run.store.records("lead2_fault")
        card = offer(run.store, str(project), end.decision, run.store.read(end.decision))
        if compacted:
            receipts = [r for _, _, r in run.store.records("lead2_w3_witness")]
            assert len(receipts) == len({r["file"] for r in receipts}) == 342
            assert all("e1" not in r["evidenceIds"] for r in receipts)
            assert not any(r.get("ownerQuestion") for _, _, r in run.store.records("lead2_release_item"))
    notes = frontdoor.state(project)["releaseNotes"]
    audit = ids["audit"]
    checks = notes["requiredPromises"]
    assert checks[ids["weigh"]]["status"] == "unexercised" and not notes["recommendAccept"]
    assert checks[ids["count"]]["status"] == "passed"
    if compacted:
        assert notes["checksRun"] == 342 and all(checks[ids[k]]["status"] == "passed" for k in local)
        assert {s["file"] for s in checks[ids["count"]]["scenarios"].values()} == {
            "findings/countordinary.txt", "findings/countrecovery.txt"}
    missing = case == "missing-recovery"
    assert checks[audit]["status"] == ("partly evidenced" if missing else "passed")
    if missing:
        recovery, = [s for s in checks[audit]["scenarios"].values() if s["phase"] == "recovery"]
        assert recovery["status"] == "unexercised" and not recovery["receipt"]
        assert any(recovery["label"] in line and "unexercised" in line for line in card["proposal"].splitlines())
    fields = notes["ownerFieldChecks"]
    assert fields["scale"]["observable"] == SCALE
    if case == "same-duty":
        assert fields[audit]["observable"] == duty and fields[audit]["procedure"] == "Manager"
        assert card["proposal"].count(duty) == 1
    else:
        assert set(fields) == {"scale"}
    history, = [i for i in notes["items"] if i["id"] == audit]
    assert history["section"] == "history"
    assert history["text"] in card["proposal"].split("### Earlier evidence")[1]
    assert not history["repair"] and not history["blocked"] and not history["fixable"]
    assert "Unmet outcome — 4" not in card["notices"]
    if compacted:
        assert not any(i["label"] == "Not documented properly" for i in notes["items"])
        return
    guide, = [i for i in notes["items"] if i["label"] == "Not documented properly"]
    assert card["fixable"] == [guide["id"]]


def journey(tmp_path, monkeypatch):
    project = tmp_path / "stock"
    project.mkdir()
    (project / "README.md").write_text("Opening stock is 15. Preserve the count column.")
    (project / "stock.py").write_text("stock = 15\nprint(stock)\n")
    gitwork.git(project, "init", "--quiet")
    gitwork.git(project, "add", "-A")
    base = gitwork.commit(project, gitwork.git(project, "write-tree"))
    gitwork.git(project, "update-ref", "HEAD", base)
    assert calculate(project, ()) == (15,)
    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    monkeypatch.setattr(frontdoor, "code_version", lambda: "first")
    app = frontdoor.server(lambda: {})
    script = Script(tmp_path, monkeypatch)
    pending = []

    def call(tool, **params):
        if tool != "start":
            params.setdefault("run", str(project))
        response = asyncio.run(app.call_tool(tool, params))
        assert not response.is_error, response
        return response.structured_content

    def snapshot():
        with frontdoor.opened(project, readonly=True) as store:
            return SpecStore(store, readonly=True).snapshot()

    def show(gate):
        with closing(Run.reopen(project, script, lambda item: frontdoor.delivery(project, item))) as run:
            end = run.run()
            assert not end.failure, run.store.records("lead2_fault")
        for reply, receipt in pending:
            saved = call("state", request=reply["request"], replyId=reply["replyId"])["receipt"]
            assert saved["status"] == "recorded" and saved["id"] == receipt, saved
        pending.clear()
        state = call("state", full_spec=True)
        card = state.get("card", {})
        print("card", card.get("gate"), card.get("request"), [g["id"] for g in card.get("groups", [])])
        assert card.get("gate") == gate, (card.get("gate"), card.get("delta"), state["state"])
        progress = state["progress"]
        if gate not in ("Walk decision", "scope") or script.wave != 1:
            assert not progress["pendingRequests"], "Answered scale request reopened"
        if gate in ("Walk decision", "C"):
            notes = progress["releaseNotes"]
            assert not notes["changes"].get("retired")
            assert "Retired" not in card["proposal"] and not any("Retired" in n for n in card["notices"])
            assert "scale" in notes["ownerFieldChecks"] and not notes["recommendAccept"]
            assert notes["candidate"] == script.walks[-1] == card["subject"]["candidate"]
            assert card["groups"][0]["recommended"] != "continue"
        return card, progress

    def answer(card, action, group="round", text="", **extra):
        choices = {group: action, **extra}
        picks = []
        for key, value in choices.items():
            option, = [o for g in card["groups"] if g["id"] == key for o in g["options"] if o["id"] == value]
            pick = dict(groupId=key, optionId=option["id"])
            if text:
                assert option["note"]
                pick["text"] = text
            picks.append(pick)
        print("answer", card["request"], choices)
        reply = dict(request=card["request"], replyId="stock-" + card["request"], selections=picks)
        saved = call("answer", **reply)
        assert saved["status"] == "submitted", saved
        pending.append((reply, saved["id"]))
        return reply, saved

    call("start", folder=str(project), existing=True, dream=DREAM)
    first, _ = show("A")
    price, = [g for g in first["groups"] if g["id"] == "q-price"]
    assert any(o["id"] == "o2" and o["label"] == "Integer cents" for o in price["options"])
    reply, saved = answer(first, "o2", "q-price")
    receipt = saved["id"]
    # Host loses the acknowledgement. The old server must dispatch against changed code.
    monkeypatch.setattr(frontdoor, "code_version", lambda: "updated")
    assert call("state", run=first["run"], request=first["request"])["receipt"]["id"] == receipt
    app = frontdoor.server(lambda: {})
    assert call("answer", **reply)["id"] == receipt
    for action in ("confirm", "review", "approve-note"):
        card, _ = show("A")
        assert not card["turn"]["issues"]
        answer(card, action, text=PLANNING if action == "approve-note" else "")
    stack, _ = show("Stack")
    answer(stack, "approve")
    card, _ = show("B")
    assert PLANNING in card["proposal"]
    assert len(card["priorities"]) == 6
    value, = [row for row in card["priorities"] if row["story"] == "Value"]
    assert value["priority"] == "nice"
    answer(card, "approve", priorities="accept", **{f"delivery-{i}": "show" for i in (1, 2, 3)})

    script.wave = 1
    demo, progress = show("Walk decision")
    access, = progress["pendingRequests"]
    need = call("state", request=access["request"])["card"]
    assert SCALE in need["groups"][0]["question"]
    # Two simultaneous questions expose a false wake that single-card turns miss.
    with closing(Run.reopen(project, script, None)) as prior:
        _, saved = answer(need, "other", text="Use the opening balance for now.")
        assert "card" not in call("state", request=need["request"], full_spec=True)
        assert saved["card"]["request"] == demo["request"]
        assert call("note", words=NOTE, now=True)["saved"]
        _, saved = answer(demo, "continue")
        assert "card" not in saved and "seldon wait" in saved["next"]
        # An older producer also asked under a promise ID. Only the access ID gets a reply.
        from seldon.shared import decisions
        original = prior.store.read(access["request"])
        old = decisions.request(prior.store, original["gate"],
                                dict(original["subject"], id=next(iter(snapshot().graph.story_keys))),
                                ask=original["ask"], background=True)
    scope, _ = show("scope")
    assert snapshot().revision == demo["subject"]["lead2_revision"]
    change, = scope["changes"]["Your notes since the last card"]
    assert change["title"] == NOTE
    proposed = f"Proposed in revision {scope['subject']['lead2_revision']}, awaiting approval"
    assert f"Receive · acceptance · {proposed} · New link to Discard negative intake · Wave 2" in change["summary"]
    assert f"Value · priority · {proposed} · nice → must · Wave 3" in change["summary"]
    assert "Receive · priority · Already saved · must" in change["summary"]
    assert "Receive · acceptance · Already saved · Add inbound units" in change["summary"]
    assert "Value · wave · Already saved · Wave 3" in change["summary"]
    assert len(script.walks) == 1
    script.revision = scope["subject"]["lead2_revision"]
    answer(scope, "other", text=QUALIFIED)
    script.wave = 2
    # No owner decision between a completed wave and its independent check. Explicit
    # gaps still reach the owner, unlike the old progress choice followed by stale QA.
    second, progress = show("Walk decision")
    assert len(script.walks) == 2 and script.walks[0] != script.walks[1]
    view = call("state", full_spec=True)["living"]
    assert view["builderRevision"] == view["acceptedRevision"] == script.revision
    assert f"Builder revision {script.revision}" in view["now"]
    assert " 2 " in second["groups"][0]["question"]  # names the second build
    checks = progress["releaseNotes"]["requiredPromises"].values()
    seen = next(c for c in checks if c["label"] == "Add inbound units")
    missed = next(c for c in checks if c["label"] == "Double an inbound batch")
    summary = "\n".join(second["notices"])
    assert seen["status"] == "passed" and missed["status"] == "unexercised"
    assert summary.count("Incoming stock") == summary.count("Double batches") == 1
    assert summary.index("Incoming stock") < summary.index("Double batches")
    assert "Carton space" not in summary and seen["reason"] not in summary
    from seldon.lead2.pages import walk_page

    # Follow the host's live link. Direct store reads miss a stale status listener after update.
    page = call("state")["statusPage"]
    with urlopen(page + "state.json", timeout=5) as response:
        proof = json.load(response)["proof"]
    assert proof["current"] and proof["walk"] == second["subject"]["walk"]
    with urlopen(page + proof["digest"], timeout=5) as response:
        body = response.read()
    assert script.walks[-1].encode() in body and script.walks[0].encode() not in body
    assert b"judge" in body and b"scripted-checker" in body
    with frontdoor.opened(project, readonly=True) as store:
        assert proof["digest"].encode() in walk_page.evidence_index(store, "2")
        assert not any(item["gate"] == "Build progress" for _, _, item in store.records("decision_request"))
    script.stalled = None
    current = snapshot()
    assert current.revision == scope["subject"]["lead2_revision"]
    assert call("state", request=old)["status"] == "stale"
    assert current.graph.nodes[value["id"]]["priority"] == "must"
    assert gitwork.git(project, "show", "-s", "--format=%s", script.walks[-1]) == SUBJECT
    # A partially held wave cannot prove that a fully held request skips the browser and W3.
    answer(second, "other", text=HELD)
    held, progress = show("Walk decision")
    assert "0 checks run: all on hold" in held["notices"][0] and SCALE in held["notices"][0]
    assert "Unmet outcome" not in str(held) and held["groups"][0]["recommended"] != "rewalk"
    assert len(script.walks) == 2
    with frontdoor.opened(project, readonly=True) as store:
        ref = held_walk = held["subject"]["walk"]
        target = store.read(ref)["target"]
        assert all(row["target"] != target for _, _, row in store.records("lead2_w3_attempt"))
        digest = walk_page.digest(store, ref + "/")[1]
        assert b"0 checks run" in digest and b"findings/" not in digest
    answer(held, "other", text=LOCAL)
    local, progress = show("Walk decision")
    checks = progress["releaseNotes"]["requiredPromises"].values()
    assert [row["label"] for row in checks if row["status"] == "passed"] == ["Remove shipped units"]
    assert snapshot().revision == current.revision
    with frontdoor.opened(project, readonly=True) as store:
        assert not any(row["reason"] == "Stale withdrawal" for _, _, row in store.records("lead2_w3_witness"))
        digest = walk_page.digest(store, local["subject"]["walk"] + "/")[1]
        assert b"2 checks run" in digest and b"missing.json" not in digest
    # Plain words share the Other ID but can also select a displayed demo action.
    saved = call("answer", request=local["request"], replyId="pack", words="Continue to packing.")
    assert saved["status"] == "submitted"
    script.wave = 3
    release, progress = show("C")
    repaired = script.repaired
    assert script.broken and script.interrupted == script.broken
    assert repaired and release["subject"]["candidate"] == repaired
    assert gitwork.git(project, "rev-parse", "seldon/wave-3") == repaired
    assert gitwork.git(project, "rev-parse", "HEAD") == base
    required = progress["releaseNotes"]["requiredPromises"]
    assert len(required) == 7
    held = {row["label"] for row in required.values() if row["status"] == "unexercised"}
    assert held == {"Read current stock", "Double an inbound batch"}, held
    assert sum(row["status"] == "passed" for row in required.values()) == 5
    # Include retries and automatic repairs, which the current digest alone cannot cover.
    with frontdoor.opened(project, readonly=True) as store:
        for ref, _, walk in store.records("lead2_walk"):
            wave = store.read(walk["source"])["mission"]["through"]
            digest = walk_page.digest(store, ref + "/")[1]
            assert walk["candidate"].encode() in digest
            if ref != held_walk:
                assert b"judge" in digest
            assert f"walk-digest/{ref}/".encode() in walk_page.evidence_index(store, str(wave))
    # An echoed request alone cannot be approved. A real edit still needs review.
    answer(release, "change", text=EMPTY)
    same, _ = show("C")
    assert CLARIFY in str(same["changes"])
    assert same["subject"]["walk"] == release["subject"]["walk"] and snapshot().revision == current.revision
    answer(same, "other", text=CHANGE)

    proposal, _ = show("scope")
    assert CHANGE in proposal["proposal"]
    # A future condition on an Other reply must never pin a proposal.
    answer(proposal, "other", text="Only after the scale is calibrated.")
    with closing(Run.reopen(project, script, lambda item: frontdoor.delivery(project, item))) as run:
        run.step()
        assert snapshot().revision == current.revision
        assert call("state", request=proposal["request"])["receipt"]["disposition"] == "direct"
