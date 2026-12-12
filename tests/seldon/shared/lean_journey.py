"""Run the default QA path against an app with observable state changes."""

import json
import shlex
import subprocess
from contextlib import closing
from pathlib import Path

from seldon.shared import frontdoor, gitwork
from seldon.shared.decisions import Waiting
from seldon.shared.run import Run


from shared.align_fixture import expanding, expansion, understanding


def lean_journey(tmp_path, monkeypatch, case):
    monkeypatch.delenv("SELDON_ON", raising=False)
    scenario_case = case.startswith("scenario-")
    legacy = case.startswith("legacy-")
    fault = case.removeprefix("walker-") if case.startswith("walker-") else ""
    if fault:
        from shared.walk_stall_journey import walker_fault

        native = walker_fault(tmp_path, fault)
    saved_events, walks, builds, build_prompts, owner_questions, primary_blocker = [], [], [], [], [], []
    required = []
    product = tmp_path / "product"
    env_step = "Read the count on the venue display."
    recipe = "Run node board.cjs. Seeded demo: staff@example.test."
    counts = {"Current count": ("board", "15"), "Export readiness": ("export", "ready")}
    environment_need = "Node 20 is required for the venue display browser check."
    environment_case = case in {"environment-repeat", "environment-across-ids"}
    plan_blocker_case = case in {"plan-id-repeat", "design-id-repeat"}
    if case == "unchecked":
        monkeypatch.setenv("SELDON_OFF", "w3")
    if case == "step-log-retry":
        from seldon.lead2.walk.step_log import W3StepLog

        append = W3StepLog.append

        def fail_once(path, lines):
            if not saved_events:
                saved_events.append(path)
                raise PermissionError("Injected one denied append")
            append(path, lines)

        monkeypatch.setattr(W3StepLog, "append", staticmethod(fail_once))

    def plan(facts):
        by_title = {}
        for line in facts["Current proposal"].splitlines():
            if line.startswith("[s"):
                alias, _, body = line.partition("] ")
                by_title[json.loads(body)["title"]] = alias[1:]
        story = {"board": by_title["Board"], "export": by_title["Export"]}
        answer = dict(reason="Use a board and an export.",
            build_order=[dict(outcome=label, stories=[story[file]]) for label, (file, _) in counts.items()],
            promise=[dict(ref=file, action="Open " + label, result=label, not_met_if="The value differs")
                     for label, (file, _) in counts.items()],
            walk=[dict(ref=f"walk-{file}", scenario="Read " + label, interruption="Reopen the file")
                  for label, (file, _) in counts.items()],
            link=[entry for file, _ in counts.values() for entry in
                  (dict(source=story[file], targets=[file]), dict(source=file, targets=[f"walk-{file}"]))])
        if case == "field":
            answer["access"] = [dict(id="venue", need=env_step, supplier="Venue manager",
                                     stand_in="Use local data.", deferred=True)]
        if case == "shared":
            answer["link"].append(dict(source="export", targets=["walk-board"]))
        if scenario_case:
            answer["check"] = [dict(ref="board-saved", action="Open the saved count", expected="15")]
            answer["link"].append(dict(source="board", targets=["board-saved"]))
        if case == "design-id-repeat":
            answer["design"] = [dict(ref="bounded-stop", decision="Bound the display stop.",
                                     reason="Release the display promptly.", words="Stop promptly.")]
            answer["link"].append(dict(source="board", targets=["bounded-stop"]))
        return answer

    class Worker:
        def invoke(self, question, _started):
            kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
            if kind == "LEAD2-ALIGN":
                answer = expansion() if expanding(question) else understanding(dict(
                    reason="The count and export are independent.", product_name="Board",
                    size="medium" if case == "good" else "small", size_reason="Two outputs",
                    person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                    story=[dict(ref="board", story="Read the count", title="Board"),
                           dict(ref="export", story="Read the export status", title="Export")],
                    link=[dict(source="brief", targets=["board", "export"]),
                          dict(source="staff", targets=["board", "export"]),
                          dict(source="manager", targets=["board"])]))
            elif kind == "LEAD2-STACK" and case == "good":
                answer = dict(reason="Use the existing Node runtime.", stack=[], questions=[])
            elif kind == "LEAD2-SPEC":
                answer = plan(facts)
            elif kind == "REVIEW":
                answer = dict(reason="Review the two features.", findings="Two features are covered.")
            elif kind == "LEAD2-REQUIRED-PROOF":
                required[:] = [ref for ref, row in facts["Promises"].items() if row["result"] == "Current count"]
                answer = dict(required=[] if case == "empty" else list(facts["Promises"]) if case == "shared" else required)
            elif kind == "LEAD2-W3":
                from shared.w3_fixture import Walker

                walks.append(question)
                if fault:
                    return native.invoke(question, _started)
                walker = Walker(question)
                (promise,) = required
                scenarios = walker.scenarios(promise)
                main = [ref for ref in scenarios if walker.nodes[ref]["kind"] == "walk"]
                saved = [ref for ref in scenarios if walker.nodes[ref]["kind"] == "check"]
                board = (walker.product / "board.txt").read_text(encoding="utf-8")
                if case in {"scenario-unnamed", "legacy-qa", "legacy-repair"}:
                    main = []
                script = "findings/read-count.cjs"
                (walker.target / script).write_text(
                    "console.log(require('node:fs').readFileSync('board.txt','utf8'));", encoding="utf-8")
                walker.record("board-count", main, observed=board, expected="15", replay=script,
                              failure="The board displays 14 instead of 15.")
                if case == "scenario-partial":
                    walker.ledger["positiveProofClaims"][0]["evidenceIds"].append("unapproved-step")
                if case == "shared":
                    claim = walker.ledger["positiveProofClaims"][0]
                    claim["evidenceIds"] = [key for key in claim["evidenceIds"]
                                            if walker.steps[key]["promise"] == promise]
                elif case == "one-read":
                    claim = walker.ledger["positiveProofClaims"][0]
                    walker.ledger["positiveProofClaims"].append(dict(
                        claim, claim="Restarted and read 15.", evidenceIds=walker.evidence(main, "recovery")))
                elif board == "15" and (not scenario_case or case == "scenario-complete"):
                    walker.record("reopened", main, phase="recovery", expected="15",
                                  observed=(walker.product / "board.txt").read_text(),
                                  modules=["board.cjs", "imaginary.cjs"], tests=["absent.cjs"])
                if case == "scenario-outside":
                    walker.ledger["positiveProofClaims"][0]["witness"] = str(walker.product / "board.txt")
                if case == "scenario-complete":
                    walker.record("saved-count", saved, observed=(walker.product / "saved.txt").read_text(),
                                  expected="15")
                if case == "good":
                    if len(builds) == 1:
                        assert not (walker.product / "export.txt").exists()
                    else:
                        export, = walker.nodes.keys() - set(scenarios)
                        walker.record("export", [export], observed=(walker.product / "export.txt").read_text(),
                                      expected="ready")
                if case == "repeat" and len(builds) == 4:
                    walker.record("export", [], observed=(walker.product / "export.txt").read_text(),
                                  expected="ready", replay=script, failure="The export is unavailable.")
                if case == "question":
                    walker.ledger["ownerQuestions"].append(dict(question="Should the board retain the last filter?"))
                if case == "remainder":
                    walker.ledger["notTried"] = [dict(reason="Second staff login unavailable",
                                                     evidenceIds=walker.evidence(main, "recovery")),
                                                 "Offline export"]
                answer = walker.save()
            elif kind == "WORK":
                workspace = Path(execution["cwd"])
                from seldon.shared.providers import render_question

                prompt, _ = render_question(question)
                build_prompts.append((execution.get("session"), prompt))
                builds.append(workspace)
                turn = len(builds)
                references = facts["Plan references"]
                count_id = next((key for key, label in references.items() if label == "Current count"), required[0]
                                 if required else None)
                if turn == 1:
                    assert "Read Current count" in prompt
                    assert ("Read Export readiness" in prompt) == (case != "good")
                    assert "Test these yourself before you return done" in prompt
                    if case != "no-guide":
                        (workspace / "TRY.md").write_text(recipe)
                    (workspace / "board.cjs").write_text("console.log('15');", encoding="utf-8")
                elif case == "good":
                    assert execution["session"] == "builder-1" and "Read Export readiness" in prompt
                    assert (workspace / "board.txt").read_text() == "15"
                elif execution["session"] is None:
                    assert facts["Repair records"]
                answer = dict(outcome="done", launch_recipe=recipe)
                if (environment_case and turn <= 2) or plan_blocker_case:
                    (workspace / "board.txt").write_text("15", encoding="utf-8")
                    (workspace / "export.txt").write_text("ready", encoding="utf-8")
                    (workspace / "probe.txt").write_text("ready", encoding="utf-8")
                    (workspace / f"feature-{turn}.txt").write_text("Local work", encoding="utf-8")
                    if turn == 1:
                        key = count_id
                        if case == "design-id-repeat":
                            key = next(ref for ref, row in facts["Approved spec"]["outcomes"].items()
                                       if row["kind"] == "design")
                        primary_blocker.append(key)
                    if environment_case:
                        key, need = primary_blocker[0], environment_need
                        if turn == 2:
                            assert execution["session"] == "builder"
                            assert "Finish everything else without it" in prompt
                            assert environment_need in prompt
                            if case == "environment-across-ids":
                                key = next(ref for ref, label in references.items() if label == "Export readiness")
                                need = "  node   20 is required for the venue display browser check. "
                        return json.dumps(dict(outcome="blocked", blocker_id=key, environment_need=need,
                                               launch_recipe=recipe)), "builder"
                    assert turn <= 4, "The owner was not asked after the third return for the same plan ID."
                    key = next(key for key, label in references.items() if label == "Export readiness"
                               ) if turn == 2 else primary_blocker[0]
                    return json.dumps(dict(outcome="blocked", blocker_id=key,
                                           owner_question="" if case == "design-id-repeat" else f"Choose how to proceed with {key}.",
                                           launch_recipe=recipe)), "builder"
                if case == "env-mark" and turn == 1:
                    mark(question, count_id, workspace)
                if turn > 1 and case != "good":
                    repair = [finding for batch in facts["Repair records"].values()
                              for finding in batch["findings"].values()]
                    for finding in repair:
                        proof = finding["reproduction"]
                        assert proof["file"].startswith("findings/")
                        if "displays 14" in finding["reason"]:
                            assert proof["expected"] == "15" and finding["promises"]
                board = "14" if case == "repeat" or case == "must-fix" and turn == 1 else "15"
                (workspace / "board.txt").write_text(board, encoding="utf-8")
                (workspace / "saved.txt").write_text("15", encoding="utf-8")
                if case != "good" or turn > 1:
                    export = "offline" if case == "repeat" and turn == 4 else "ready"
                    (workspace / "export.txt").write_text(export, encoding="utf-8")
                (workspace / f"return-{turn}.txt").write_text("Candidate return", encoding="utf-8")
                return json.dumps(answer), f"builder-{turn}"
            else:
                raise AssertionError(kind)
            return json.dumps(answer), None

    def mark(question, key, workspace):
        from seldon.lead2.common.work_marks import launcher

        # Exercise the real worker command against the active run from the worker's checkout.
        script = launcher(tmp_path, question["execution"]["markTool"])
        subprocess.run([*script, key, "env", "--missing", "Venue access is unavailable.",
                        "--enable", "Connect the venue display.", "--check", shlex.join(["node", "board.cjs"]),
                        "--observable", env_step], cwd=workspace, check=True, capture_output=True, text=True)

    def user(item):
        if item["gate"] == "Build progress":
            assert plan_blocker_case
            owner_questions.append(item)
            assert len(builds) == 4
            assert primary_blocker[0] in item["ask"]["proposal"]
            assert [row["id"] for row in item["ask"]["groups"][0]["options"]] == ["keep", "qa", "other"]
            return dict(request=item["request"], replyId="qa-now", selections=[
                dict(groupId="round", optionId="qa")])
        if item["gate"] in {"C", "Related findings", "Repeated work"}:
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]
            if item["gate"] != "A" or group["id"] == "round"])

    provider = Worker()
    words = "Keep the count and export status visible."
    if legacy:
        from seldon.lead2.pages.status_proof import read_proof
        from seldon.lead2.store import SpecStore
        from shared.w3_legacy import checkpoint

        with closing(Run(product, tmp_path / "workers", words, {}, provider, user)) as initial:
            while initial.store.cursor().state != "L2-WALK":
                initial.step()
            request = checkpoint(initial.store, case, required[0])
            candidate = initial.store.cursor().candidate
            if case != "legacy-check":
                spec = SpecStore(initial.store, readonly=True)
                proof = read_proof(initial.store, spec, spec.snapshot().revision, None)
                assert not proof["current"] and not proof["checks"]
                assert not any(story["walked"] for story in proof["stories"].values())
        pending = frontdoor.state(product)
        assert pending["waitingFor"] is None and pending["releaseNotes"] is None
        run = Run.reopen(product, provider, user)
    else:
        run = Run(product, tmp_path / "workers", words, {}, provider, user)
    with closing(run):
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        state = frontdoor.state(product)
        offer = state["waitingFor"]
        if case == "repeat":
            assert offer["gate"] == "Related findings"
            assert len(builds) == 5
            assert "The board displays 14 instead of 15." in offer["ask"]["proposal"]
            assert "Attempt 3" in offer["ask"]["proposal"]
            assert offer["subject"]["repairIds"] == ["w3:board-count"]
            return
        assert end.state == offer["gate"] == "C"
        notes = state["releaseNotes"]
        if fault:
            from shared.walk_stall_journey import assert_walker_fault

            assert_walker_fault(run.store, fault, notes, offer, walks)
            with closing(Run.reopen(product, provider, user)) as reopened:
                assert reopened.run().decision == offer["request"]
            assert frontdoor.state(product)["releaseNotes"] == notes
            return
        if legacy:
            assert end.candidate == candidate and len(walks) == len(builds) == 1
            assert request is None or offer["request"] != request
            (check,) = notes["requiredPromises"].values()
            if case == "legacy-check":
                assert check["status"] == "passed"
                assert run.store.read(check["receipt"])["file"].startswith("findings/")
            else:
                assert check["status"] == "unexercised" and check["receipt"] is None
                assert "Q observed a stale display." in offer["ask"]["proposal"]
                assert not any(item["fixable"] for item in notes["items"] if item["section"] == "history")
            return
        if case in {"field", "unchecked", "empty", "one-read", "remainder", "question", "no-guide", "shared"}:
            assert notes["recommendAccept"] is False
            assert next(o["label"] for o in offer["ask"]["groups"][0]["options"]
                        if o["id"] == "approve") == "Accept anyway"
        if case == "empty":
            assert not notes["requiredPromises"] and "No required promises" in offer["ask"]["proposal"]
            return
        if case == "shared":
            assert notes["requiredPromises"][required[0]]["status"] == "partly evidenced"
            other, = [row for ref, row in notes["requiredPromises"].items() if ref != required[0]]
            assert other["status"] == "unexercised"
            return
        if case == "unchecked":
            assert notes["tier"] == "unchecked" and "unchecked" in offer["ask"]["proposal"]
            assert not walks and not notes.get("requiredPromises")
            return
        (key, check), = notes["requiredPromises"].items()
        assert recipe == walks[0]["facts"]["Local runner"]["startRecipe"]
        if case in {"one-read", "remainder"}:
            assert check["status"] == "partly evidenced"
            if case == "one-read":
                assert "unexercised" in offer["ask"]["proposal"] and "Reopen the file" in offer["ask"]["proposal"]
            else:
                for gap in ("Second staff login unavailable", "Offline export"):
                    assert gap in offer["ask"]["proposal"]
                    assert any(gap in item["text"] and item["section"] == "untested" for item in notes["items"])
        elif case == "field":
            assert check["status"] == "passed"
            assert env_step in offer["ask"]["proposal"] and notes["ownerFieldChecks"]
        elif case in {"question", "no-guide"}:
            assert check["status"] == "passed"
            assert ("Should the board retain" if case == "question" else "setup guide") in offer["ask"]["proposal"]
        elif environment_case:
            assert not notes["recommendAccept"]
            assert len(builds) == 2 and not owner_questions
            (field,) = notes["ownerFieldChecks"].values()
            assert field["observable"] == environment_need
            assert offer["ask"]["proposal"].count(environment_need) == 1
            assert (check["status"], check["receipt"]) == ("unexercised", None)
            assert gitwork.git(product, "show", f"{end.candidate}:feature-2.txt") == "Local work"
        elif plan_blocker_case:
            assert len(owner_questions) == 1 and len(builds) == 4
            assert all(session == "builder" and prompt.splitlines()[0] == "Continue."
                       for session, prompt in build_prompts[1:])
            assert check["status"] == "passed"
        elif case == "env-mark":
            assert check["status"] == "unexercised" and not check["receipt"]
            assert "Connect the venue display." in notes["ownerFieldChecks"][key]["procedure"]
        elif scenario_case:
            observed = {row["label"]: row["status"] for row in check["scenarios"].values()}
            assert observed == {
                "Read Current count": "proven" if case in {"scenario-partial", "scenario-complete"} else "unexercised",
                "Recovery · Read Current count — Reopen the file": (
                    "proven" if case == "scenario-complete" else "unexercised"),
                "Open the saved count": "proven" if case == "scenario-complete" else "unexercised",
            }
            assert check["status"] == {"scenario-complete": "passed", "scenario-partial": "partly evidenced"
                                      }.get(case, "unexercised")
            assert notes["recommendAccept"] == (case == "scenario-complete")
            for ref, row in check["scenarios"].items():
                assert f'{row["label"]} [{ref}] · {row["status"]}' in offer["ask"]["proposal"]
        else:
            assert check["status"] == "passed" and notes["recommendAccept"]
            assert any("Board" in gap and "missing tests" in gap for gap in notes["gaps"])
            if case == "good":
                assert len(builds) == len(walks) == 2
            elif case == "must-fix":
                assert len(builds) == len(walks) == 2
                assert "The board displays 14 instead of 15." in offer["ask"]["proposal"]
            else:
                assert len(builds) == len(walks) == 1
        if case == "step-log-retry":
            (step_log,) = saved_events
            steps = [json.loads(line)["step"] for line in step_log.read_text().splitlines()]
            assert steps == ["walker-start", "walker-returned", "result"]
