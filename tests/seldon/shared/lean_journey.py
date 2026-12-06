"""Run the default QA path against an app with observable state changes."""

import asyncio
import json
import subprocess
from contextlib import closing
from pathlib import Path

from seldon.shared import frontdoor
from seldon.shared.decisions import Waiting
from seldon.shared.run import Run
from seldon.shared.store import Store


def lean_journey(tmp_path, monkeypatch, case):
    monkeypatch.delenv("SELDON_ON", raising=False)
    claim_fault = case in {"claim-tagged", "claim-untagged"}
    lean = case
    stale_case = case in {"good", "fault", "repair-limit", "repair-other"}
    sequence_error = case == "sequence-error"
    limited_receipt = case in {"receipt-pass-limit", "receipt-fail-limit"}
    related = case == "related"
    overlap = case == "hunt-overlap"
    longpath = case == "longpath"
    if longpath:
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.longpaths")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    stagnant = case == "fresh-after-stalls"
    held_repair = case == "held-repair"
    reask = case == "repair-reask"
    repair_case = related or case == "unrelated" or overlap or stagnant or longpath
    required = []
    checker_attempts, hunts, judgments = [], [], []
    product = tmp_path / "product"
    builds = []
    counts = {"Current count": ("board", "15"), "Export readiness": ("export", "ready")}
    earlier_reason = "The initial board displays the wrong count."
    field_check = "Read the count on the venue display."
    field_prerequisite = "The venue display is off site."
    seed = "app/seed.cjs"
    seed_kit = "checks/kit/seed-helper.cjs"
    seed_observations = []
    policy_question = "Should a stale save preserve the first change or warn before overwriting?"
    check_limit = "The venue display was outside this check's coverage."

    def plan(facts):
        by_title = {}
        for line in facts["Current proposal"].splitlines():
            if line.startswith("[s"):
                alias, _, body = line.partition("] ")
                by_title[json.loads(body)["title"]] = alias[1:]
        story = {"board": by_title["Board"], "export": by_title["Export"]}
        return dict(reason="Use a board and an export.",
            build_order=[dict(outcome=label, stories=[story[file]]) for label, (file, _) in counts.items()],
            promise=[dict(ref=file, action="Open " + label, result=label, not_met_if="The value differs")
                     for label, (file, _) in counts.items()],
            walk=[dict(ref=f"walk-{file}", scenario="Read " + label, interruption="Reopen the file")
                  for label, (file, _) in counts.items()],
            link=[entry for file, _ in counts.values() for entry in
                  (dict(source=story[file], targets=[file]), dict(source=file, targets=[f"walk-{file}"]))])

    class Worker:
        def invoke(self, question, _started):
            kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
            if kind == "LEAD2-ALIGN":
                answer = dict(reason="The count and export are independent.", aligned=True, product_name="Board",
                    size="medium" if case == "good" else "small", size_reason="Two outputs", idea_sentence=[1],
                    person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                    story=[dict(ref="board", story="Read the count", title="Board"),
                           dict(ref="export", story="Read the export status", title="Export")],
                    link=[dict(source="brief", targets=["board", "export"]),
                          dict(source="staff", targets=["board", "export"]),
                          dict(source="manager", targets=["board"])])
            elif kind == "LEAD2-STACK" and case == "good":
                answer = dict(reason="Use the existing Node runtime.", stack=[], questions=[])
            elif kind == "LEAD2-SPEC":
                answer = plan(facts)
            elif kind == "REVIEW":
                answer = dict(reason="Review the two features.", findings="Two features are covered.")
            elif kind == "LEAD2-REQUIRED-PROOF":
                required[:] = [ref for ref, row in facts["Promises"].items() if row["result"] == "Current count"]
                answer = dict(required=required)
            elif kind == "LEAD2-LEAN-CHECK":
                workspace = Path(execution["walk"])
                (ref, promise), = facts["Required promises"].items()
                assert promise["result"] == "Current count"
                if case.startswith("checker-"):
                    checker_attempts.append(question)
                    step = len(checker_attempts)
                    answer = {ref: dict(reason=f"Tried fixture {step}.", severity="Major")}
                    if step > 1:
                        from seldon.shared.providers import render_question

                        prompt, _ = render_question(question)
                        assert "Tried fixture 1." in prompt
                        if step == 3:
                            assert "Inspect the fixture receipt" in prompt
                        answer["retry"] = [dict(id=ref, different=case == "checker-repeat",
                            reason="Inspect the fixture receipt" if case == "checker-repeat" else "Fixture unavailable.",
                            owner_need="Provide a usable fixture.", environment_bound=False)]
                    return json.dumps(answer), "board-checker"
                suite = workspace / "checks/walk"
                suite.mkdir(parents=True, exist_ok=True)
                setup = "wrong-fixture" if lean == "unreachable" else "ready"
                (suite / promise["file"]).write_text(
                    "const fs = require('node:fs');\n"
                    "const assert = require('node:assert/strict');\n"
                    "const check = require('../kit/checker-assert.cjs');\n"
                    "module.exports = async () => {\n"
                    f"  await check('setup', () => assert.equal(fs.readFileSync('probe.txt', 'utf8'), '{setup}'));\n"
                    "  await check('result', () => assert.equal(fs.readFileSync('board.txt', 'utf8'), '15'));\n"
                    "};\n", encoding="utf-8")
                scope = execution["planTool"]
                from seldon.lead2.plan_tool import server
                with closing(Store(product)) as tool_store:
                    app = server(tool_store, **{key: value for key, value in scope.items() if key != "project"})
                    response = asyncio.run(app.call_tool("run_check", {"test_file": promise["file"]}))
                    assert not response.is_error
                answer = {ref: dict(reason=earlier_reason if held_repair else
                                    "Read the count on the initially opened board." if limited_receipt else
                                    "Read 15 on the initially opened board.", severity="Major")}
                if limited_receipt:
                    answer["cannot_complete"] = [dict(id=ref, reason=check_limit,
                        owner_need="Check the venue display on site.", environment_bound=True)]
            elif kind == "WORK":
                workspace = Path(execution["cwd"])
                if builds:
                    assignment = execution["workIds"]
                    assert execution["session"] is None, f"Expected a fresh repair session for {assignment!r}"
                    assert facts.get("Repair records"), f"Expected a repair record for {assignment!r}"
                builds.append(workspace)
                if reask and 2 <= len(builds) <= 7:
                    (workspace / "repair.txt").write_text(f"Pass {len(builds) - 1}", encoding="utf-8")
                    verified = []
                    if len(builds) == 6:
                        assert (workspace / "export.txt").read_text(encoding="utf-8") == "ready"
                        verified = [key for key, outcome in facts["Plan work IDs"].items()
                                    if outcome == "Export readiness"]
                    (key,) = execution["workIds"]
                    return json.dumps(dict(outcome="done", acknowledged=True, verified=verified,
                        worked=[dict(id=key, change=f"Checked reopen receipt {len(builds) - 1}", changed=True)])), "repairer"
                if stagnant and 2 <= len(builds) <= 4:
                    return json.dumps(dict(outcome="done", acknowledged=True, verified=required,
                        worked=[dict(id=key, change="Reproduced the same failed count")
                                for key in execution["workIds"]],
                        note="Reproduced the same failed count.")), "repairer"
                if stagnant and len(builds) == 5:
                    reasons = {row["reason"] for batch in facts["Repair records"].values()
                               for row in batch["findings"].values()}
                    assert reasons == {f"Count is lost on {name}."
                                       for name in ("switch", "resume", "export-again")}, reasons
                    for name in ("reopen", "switch", "resume", "export-again"):
                        (workspace / f"{name}.txt").write_text("15", encoding="utf-8")
                if case == "repair-limit" and len(builds) == 3:
                    (key,) = facts["Earlier attempts"]
                    assert "Tried alternate fixture" in facts["Earlier attempts"][key][0]["tried"]
                    return json.dumps(dict(outcome="done", acknowledged=True,
                        worked=[dict(id=key, change="Tried a clean service")], retry=[dict(id=key,
                        different=False, reason="Repeated save requires an unavailable service.",
                        owner_need="Supply an isolated service.", environment_bound=False)])), "repairer"
                if case == "repair-limit" and len(builds) == 2:
                    return json.dumps(dict(outcome="done", acknowledged=True,
                                           note="Tried alternate fixture without success.",
                                           worked=[dict(id=key, change="Tried alternate fixture")
                                                   for key in execution["workIds"]])), "repairer"
                (workspace / "export.txt").write_text("ready", encoding="utf-8")
                (workspace / "probe.txt").write_text("ready", encoding="utf-8")
                answer = dict(outcome="done", note="Board and export are ready.", acknowledged=True,
                              worked=[dict(id=key, change=(f"Tried reopen fixture {len(builds)}."
                                                          if (claim_fault or case.startswith("hunt-")) and len(builds) > 1
                                                          else "Board and export are ready"))
                                      for key in execution["workIds"]])
                (workspace / "board.txt").write_text("15", encoding="utf-8")
                if case == "receipt-fail-limit" and len(builds) == 1:
                    (workspace / "board.txt").write_text("14", encoding="utf-8")
                count_id = next(key for key, label in facts["Plan work IDs"].items() if label == "Current count")
                if held_repair:
                    if len(builds) == 1:
                        (workspace / "board.txt").write_text("14", encoding="utf-8")
                    else:
                        assert len(builds) == 2, "Expected the owner field decision after the final partial"
                        answer.update(outcome="partial", remaining=[dict(id=count_id, check=field_check)],
                                      prerequisites=[dict(id=count_id, why=field_prerequisite)])
                    return json.dumps(answer), f"builder-{len(builds)}"
                if stale_case or sequence_error or case == "sequence-policy":
                    guard = (case != "fault" or len(builds) > 1) and case not in {"repair-limit", "repair-other"}
                    stale = ("throw Error('Stale save crashed')" if sequence_error and len(builds) == 1
                             else "return 'conflict'")
                    (workspace / "edits.cjs").write_text(
                        "let value = 0;\n"
                        "exports.open = () => ({initial: value});\n"
                        "exports.save = (session, next) => {\n"
                        + (f"  if (session.initial !== value) {stale};\n" if guard else "")
                        + "  value = next; return 'saved';\n};\n"
                        "exports.persisted = () => value;\n", encoding="utf-8")
                builder_file, builder_value = ("export", "ready") if limited_receipt else ("board", "15")
                (workspace / "builder-test.cjs").write_text(
                    f"require('node:assert/strict').equal(require('node:fs')"
                    f".readFileSync('{builder_file}.txt','utf8'),'{builder_value}');",
                    encoding="utf-8")
                if overlap:
                    (workspace / seed).parent.mkdir(exist_ok=True)
                    (workspace / seed).write_text(
                        "console.log(require('../checks/kit/seed-helper.cjs').initial);", encoding="utf-8")
                    (workspace / seed_kit).parent.mkdir(parents=True, exist_ok=True)
                    (workspace / seed_kit).write_text("exports.initial = 15;", encoding="utf-8")
                    (workspace / "checks/kit/browser.cjs").write_text(
                        "module.exports = () => 'builder helper';\n", encoding="utf-8")
                answer.update(builder_test=dict(executable="node", arguments=["builder-test.cjs"]),
                              builder_test_files=["builder-test.cjs", seed, seed_kit] if overlap else
                              ["builder-test.cjs"],
                              shared_journeys=["Board"] if repair_case else [],
                              product_map=dict(entry_points=["Board"], role_accounts=[], starting_records=[]),
                              code_map=[dict(promise=count_id, modules=[], tests=["builder-test.cjs"])])
                for name in ("reopen", "switch", "resume", "export-again"):
                    (workspace / (name + ".txt")).write_text("0", encoding="utf-8")
                if reask and len(builds) == 8:
                    (workspace / "reopen.txt").write_text("15", encoding="utf-8")
                if repair_case:
                    fixed = ("reopen", "switch", "resume", "export-again")[:len(builds)-1]
                    for name in fixed:
                        (workspace / (name + ".txt")).write_text("15", encoding="utf-8")
                return json.dumps(answer), f"builder-{len(builds)}"
            elif kind == "LEAD2-REPAIR-DIRECTION":
                assert facts["Owner's words"] == "Leave this for release notes."
                answer = dict(option="release-notes", reason="The owner wants the known issue disclosed.")
            elif kind == "LEAD2-WALK":
                assert reask or case in {"claim-untagged", "hunt-repeat", "hunt-limit"}
                judgments.append(question)
                (finding, evidence), = facts["Findings"].items()
                (promise,) = facts["Required promises"]
                assert evidence["observed"] == "0" and evidence["actions"] == ["reopen"]
                answer = {finding: [promise]}
            elif kind == "LEAD2-HUNT":
                hunts.append(question)
                workspace = Path(execution["walk"])
                assert not (workspace / "builder-test.cjs").exists()
                if overlap:
                    seeded = subprocess.run(["node", seed], cwd=workspace, capture_output=True, text=True)
                    seed_observations.append((seeded.returncode, seeded.stdout.strip()))
                assert "Accepted plan" not in facts and "Screenshots and artifacts" not in facts
                answer = dict(note="Explored the board.", probes=[],
                              questions=[dict(reason="Should the board retain the last filter?")])
                if stale_case and len(hunts) == 1:
                    script = workspace / "hunt-stale.cjs"
                    script.write_text(
                        "const app = require('./edits.cjs');\n"
                        "const first = app.open();\n"
                        "const second = app.open();\n"
                        "if (first.initial !== 0 || second.initial !== 0) process.exit(2);\n"
                        "app.save(first, 1);\n"
                        "if (app.persisted() !== 1) process.exit(2);\n"
                        "app.save(second, 2);\n"
                        "const persisted = app.open().initial;\n"
                        "console.log(persisted);\n"
                        "process.exit(persisted === 1 ? 0 : 1);\n", encoding="utf-8")
                    answer["probes"] = [dict(executable="node", arguments=[script.name], files=[script.name],
                        reason="A stale edit can overwrite the first saved count.", expected="1",
                        observed="1" if case == "good" else "2", promises=required, severity="Major",
                        actions=["Open two sessions", "Save first", "Save stale session", "Reopen"],
                        related_findings=[])]
                    answer["sequences"] = [dict(id="stale", status="attempted", probe=0,
                                                reason="Reopen after competing edits.")]
                if case in {"sequence-missing", "sequence-policy"} and "Named sequences" in facts:
                    answer["sequences"] = [dict(id="blank", status="not applicable", probe=None,
                                                reason="The board has no required text input.")]
                    if case == "sequence-policy":
                        seen = subprocess.run(["node", "-e",
                            "const app = require('./edits.cjs'); const first = app.open(), second = app.open(); "
                            "app.save(first, 1); console.log(app.save(second, 2));"],
                            cwd=workspace, capture_output=True, text=True)
                        assert (seen.returncode, seen.stdout.strip()) == (0, "conflict")
                        answer["sequences"].append(dict(id="stale", status="owner question", probe=None,
                                                        reason=policy_question))
                if sequence_error and len(hunts) == 1:
                    script = workspace / "hunt-stale.cjs"
                    script.write_text(
                        "const app = require('./edits.cjs');\n"
                        "const first = app.open(), second = app.open();\n"
                        "if (app.save(first, 1) !== 'saved') process.exit(2);\n"
                        "try { console.log(app.save(second, 2)); }\n"
                        "catch (error) { console.log(error.message); process.exit(1); }\n",
                        encoding="utf-8")
                    seen = subprocess.run(["node", script.name], cwd=workspace, capture_output=True, text=True)
                    assert (seen.returncode, seen.stdout.strip()) == (1, "Stale save crashed")
                    answer.update(probes=[dict(executable="node", arguments=[script.name], files=[script.name],
                        reason="A stale save crashes.", expected="The save returns normally.",
                        observed=seen.stdout.strip(), promises=required, severity="Major",
                        actions=["Open two sessions", "Save first", "Save stale session"], related_findings=[])],
                        sequences=[dict(id="stale", status="owner question", probe=0, reason=policy_question)])
                if claim_fault or case in {"hunt-limit", "hunt-repeat", "repair-reask"}:
                    if len(hunts) == 1:
                        answer["probes"] = [dict(executable="node",
                            arguments=["-e", "process.exit(require('node:fs').readFileSync('reopen.txt','utf8') === '15' ? 0 : 1)"],
                            files=[], reason="Reopen loses the count.", expected="15", observed="0",
                            actions=["reopen"], promises=required if case == "claim-tagged" else [],
                            severity="Major", related_findings=[])]
                        if case == "hunt-limit":
                            answer["cannot_complete"] = [dict(id="hunt-offsite", reason="The venue is unavailable.",
                                owner_need="Check the venue display on site.", environment_bound=True)]
                    elif not reask:
                        (key,) = facts["Earlier attempts"]
                        assert facts["Earlier attempts"][key][-1]["tried"] == f"Tried reopen fixture {len(builds)}."
                        answer["retry"] = [dict(id=key, different=case != "hunt-limit",
                                               reason="Reopen needs a saved fixture.",
                                               owner_need="Provide the saved fixture.", environment_bound=True)]
                if repair_case and len(builds) <= (1 if longpath else 4):
                    name = ("reopen", "switch", "resume", "export-again")[len(builds)-1]
                    script = name + ".js"
                    cache = (
                        "const path = require('node:path');\n"
                        "const dir = path.resolve('.venv/npm-cache', 'a'.repeat(100), 'b'.repeat(100));\n"
                        "const file = path.join(dir, 'c'.repeat(80));\n"
                        "fs.mkdirSync(path.toNamespacedPath(dir), {recursive: true});\n"
                        "fs.writeFileSync(path.toNamespacedPath(file), 'disposable');\n"
                        "console.log(file);\n"
                    ) if longpath else ""
                    (workspace / script).write_text(
                        "const fs = require('node:fs');\n"
                        + cache + f"const seen = fs.readFileSync('{name}.txt', 'utf8');\n"
                        "console.log(seen); process.exit(seen === '15' ? 0 : 1);\n", encoding="utf-8")
                    earlier = list(facts.get("Earlier findings", {}))
                    for key in earlier:
                        if stagnant and facts["Earlier findings"][key] != "Export stays ready.":
                            assert facts["Replay results"][key] == "failed"
                        else:
                            assert facts["Replay results"][key] == "passed"
                    answer["probes"] = [dict(executable="node", arguments=[script], files=[script],
                        reason=f"Count is lost on {name}.", expected="15", observed="0",
                        actions=[name], promises=[], severity="Major", related_findings=earlier[:1] if related else [])]
                    if len(builds) == 1:
                        answer["probes"].append(dict(executable="node",
                            arguments=["-e", "process.exit(require('node:fs').readFileSync('export.txt','utf8') "
                                       "=== 'ready' ? 0 : 1)"], files=["export.txt"], reason="Export stays ready.",
                            expected="ready", observed="ready", actions=["Export"], promises=[],
                            severity="Standard", related_findings=[]))
                        if overlap:
                            helper = "checks/kit/browser.cjs"
                            (workspace / helper).parent.mkdir(parents=True, exist_ok=True)
                            (workspace / helper).write_text(
                                "exports.setup = file => require('node:fs').readFileSync(file, 'utf8');\n",
                                encoding="utf-8")
                            for probe, (file, expected) in zip(answer["probes"], [("reopen.txt", "15"),
                                                                                ("export.txt", "ready")]):
                                probe.update(arguments=["-e",
                                    f"let seen; try {{ seen = require('./{helper}').setup('{file}'); "
                                    f"if (require('node:child_process').execFileSync(process.execPath, "
                                    f"['{seed}'], {{encoding:'utf8', stdio:['ignore','pipe','pipe']}}).trim() !== '15') "
                                    "throw Error('Seed command returned the wrong count'); "
                                    "if (require('node:fs').existsSync('builder-test.cjs')) "
                                    "throw Error('Builder test leaked into replay'); } "
                                    "catch (error) { console.error(error.message); process.exit(2); } "
                                    f"console.log(seen); process.exit(seen === '{expected}' ? 0 : 1);"],
                                    files=[helper])
            else:
                raise AssertionError(kind)
            return json.dumps(answer), None

    def user(item):
        if case == "repair-limit" and item["gate"] == "Unfinished build work":
            assert "Supply an isolated service" in item["ask"]["proposal"]
            return dict(request=item["request"], replyId="report-repair", selections=[
                dict(groupId="round", optionId="report")])
        if held_repair and item["gate"] == "Unfinished build work":
            return dict(request=item["request"], replyId="field-count", selections=[
                dict(groupId="round", optionId="field")])
        if item["gate"] in {"C", "Related findings", "Repeated work"}:
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]])

    provider = Worker()
    words = "Keep the count and export status visible."
    if stale_case:
        words += " A stale edit must preserve the first saved count."
    with closing(Run(product, tmp_path / "workers", words, {}, provider, user)) as run:
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        if overlap:
            mismatch, control, *_ = [row for _, _, row in run.store.records("lead2_hunt_replay")]
            assert (seed_observations, [
                (row["outcome"], row["exitCode"], row["stdout"].strip()) for row in (mismatch, control)
            ]) == ([(0, "15")] * len(hunts), [("failed", 1, "0"), ("passed", 0, "ready")]), (
                mismatch["stderr"], control["stderr"])
            assert mismatch["candidate"] == control["candidate"]
        state = frontdoor.state(product)
        offer = state["waitingFor"]
        if limited_receipt:
            assert end.state == offer["gate"] == "C"
            notes = state["releaseNotes"]
            (key, check), = notes["requiredPromises"].items()
            assert check_limit in notes["ownerFieldChecks"][key]["procedure"]
            if case == "receipt-pass-limit":
                assert check["status"] == "passed" and check["receipt"]
                assert "Read the count on the initially opened board." in offer["ask"]["proposal"]
            else:
                (_, _, repair), = run.store.records("lead2_walk_repair")
                assert repair["defects"] == [key]
                failed = run.store.read(repair["observations"][key])
                assert failed["candidate"] == repair["candidate"] != notes["candidate"]
                assert failed["reproduction"]["assertionOutput"]["outcome"] == "failed"
                assert (check["status"], check["receipt"]) == ("unexercised", None)
            return
        if sequence_error:
            assert end.state == offer["gate"] == "C"
            (_, _, repair), = run.store.records("lead2_walk_repair")
            ((fail_ref, _, failed), (pass_ref, _, passed)) = run.store.records("lead2_hunt_replay")
            assert repair["defects"] == [failed["finding"]] == [passed["finding"]]
            assert failed["candidate"] == repair["candidate"] != passed["candidate"] == end.candidate
            assert (failed["exitCode"], failed["stdout"].strip()) == (1, "Stale save crashed")
            assert (passed["exitCode"], passed["stdout"].strip()) == (0, "conflict")
            assert state["releaseNotes"]["hunterSequences"]["stale"]["receipt"] == pass_ref
            assert policy_question not in offer["ask"]["proposal"]
            first_hunt = run.store.records("lead2_hunt")[0][2]
            assert first_hunt["sequences"]["stale"] == {"status": "attempted", "receipt": fail_ref}
            return
        expected_rule = {"held-repair": "build-prerequisite", "repair-limit": "build-same-approach",
                         "checker-limit": "declared-limit", "checker-repeat": "core-attempts",
                         "repair-reask": "repair-attempts", "hunt-limit": "declared-limit",
                         "fresh-after-stalls": "repair-attempts"}.get(case)
        hits = run.store.records("rule_hit")
        if expected_rule:
            assert any(row["ruleId"] == expected_rule for _, _, row in hits)
        if case != "good":
            (stack_route,) = [row for _, _, row in hits if row["ruleId"] == "stack-size-route"]
            assert run.store.read(stack_route["cause"])["size"] == "small"
        if stagnant:
            (hit,) = [row for _, _, row in hits if row["ruleId"] == "repair-attempts"]
            assert (hit["count"], hit["next"]) == (3, "assign-other-findings-first")
            assert run.store.read(hit["itemId"])["reason"] == "Count is lost on reopen."
        if case == "good":
            assert not hits
            assert offer["ask"]["proposal"].rstrip().endswith("### Limits Seldon hit")
        if case in {"good", "fault"}:
            assert end.state == offer["gate"] == "C"
            assert len(builds) == (2 if case == "fault" else 1)
            replays = run.store.records("lead2_hunt_replay")
            repairs = run.store.records("lead2_walk_repair")
            if case == "fault":
                (failed, passed) = [row for _, _, row in replays]
                assert (failed["exitCode"], failed["stdout"].strip()) == (1, "2")
                (_, _, repair), = repairs
                assert repair["defects"] == [failed["finding"]] == [passed["finding"]]
                assert repair["candidate"] == failed["candidate"] != passed["candidate"]
            else:
                assert not repairs
            receipt, _, passed = replays[-1]
            assert (passed["candidate"], passed["exitCode"], passed["stdout"].strip()) == (end.candidate, 0, "1")
            assert state["releaseNotes"]["hunterSequences"]["stale"]["receipt"] == receipt
            assert "Stale two-session edit · attempted" in offer["ask"]["proposal"]
        if case in {"sequence-missing", "sequence-policy"}:
            assert end.state == offer["gate"] == "C" and len(builds) == 1
            notes = state["releaseNotes"]
            if case == "sequence-missing":
                rows = notes.get("hunterSequences", {})
                assert set(rows) == {"stale", "repeat", "blank", "reload", "back"}
                assert rows["back"]["status"] == "not attempted"
                assert "Back after confirm · not attempted" in offer["ask"]["proposal"]
                assert rows["blank"]["status"] == "not applicable"
            else:
                assert any(row["id"] == "stale" and row["section"] == "questions"
                           and row["text"] == policy_question for row in notes["items"])
                assert notes["hunterSequences"]["stale"]["status"] == "owner question"
                assert "### Owner questions" in offer["ask"]["proposal"]
                assert policy_question in offer["ask"]["proposal"]
            return
        if longpath:
            assert end.state == offer["gate"] == "C" and len(builds) == 2
            replays = [row for _, _, row in run.store.records("lead2_hunt_replay")]
            mismatch, fixed = [row for row in replays if len(row["stdout"].splitlines()) == 2]
            assert (mismatch["outcome"], mismatch["exitCode"], fixed["outcome"]) == ("failed", 1, "passed")
            for row, expected in ((mismatch, "0"), (fixed, "15")):
                cache_file, seen = row["stdout"].splitlines()
                assert len(cache_file) > 260 and seen == expected
                assert not Path(cache_file).parents[4].exists(), cache_file
            return
        if held_repair:
            assert end.state == offer["gate"] == "C" and len(builds) == 2
            notes = state["releaseNotes"]
            (key, check), = notes["requiredPromises"].items()
            walks = run.store.records("lead2_walk")
            old_candidate, current_candidate = [row["candidate"] for _, _, row in walks]
            assert notes["candidate"] == current_candidate != old_candidate
            assert (check["status"], check["receipt"]) == ("unexercised", None)
            current, _, history = offer["ask"]["proposal"].partition("### Earlier evidence")
            field = notes["ownerFieldChecks"].get(key, {})
            assert {
                "current disposition": "Owner field check" in check["reason"] and earlier_reason not in current,
                "labelled history": earlier_reason in history and old_candidate in history,
                "late field decision": (field.get("observable"), field.get("procedure")),
            } == {"current disposition": True, "labelled history": True,
                  "late field decision": (field_check, field_prerequisite)}
            return
        if reask:
            assert len(builds) == 4 and offer["gate"] == "Related findings"
            (finding,) = run.store.read(end.decision)["subject"]["repairIds"]
            group, = offer["ask"]["groups"]
            assert group["default"] == "fix-now"
            reply = dict(request=offer["request"], replyId="keep-repairing",
                         selections=[dict(groupId=group["id"], optionId=group["default"])])
            with closing(Run.reopen(product, provider, lambda item: reply if item["request"] == offer["request"]
                                    else user(item))) as resumed:
                final = resumed.run()
            next_offer = frontdoor.state(product)["waitingFor"]
            assert len(builds) == 7, "Repair exceeded the renewed allowance"
            assert final.state == "L2-WALK" and next_offer["gate"] == offer["gate"]
            assert final.candidate != end.candidate and next_offer["request"] != offer["request"]
            assert all(f"Checked reopen receipt {i}" in next_offer["ask"]["proposal"] for i in range(1, 7))
            group, = next_offer["ask"]["groups"]
            assert group["default"] == "field"
            assert [row["id"] for row in group["options"]] == ["field", "fix-now", "release-notes", "other"]
            reply = dict(request=next_offer["request"], replyId="owner-check",
                         selections=[dict(groupId=group["id"], optionId=group["default"])])
            with closing(Run.reopen(product, provider, lambda item: reply if item["request"] == next_offer["request"]
                                    else user(item))) as resumed:
                assert resumed.run().state == "C"
            state = frontdoor.state(product)
            assert len(builds) == 7 and state["waitingFor"]["gate"] == "C"
            assert finding in state["releaseNotes"]["ownerFieldChecks"]
            from seldon.lead2.pages.status_read import status
            from seldon.lead2.pages.walk_page import digest

            projected = status(run.store)
            decisions = [frame["ruleHit"] for frame in projected["frames"] if "ruleHit" in frame
                         and frame["ruleHit"]["ruleId"] == "repair-attempts"]
            assert [(row["itemId"], row["count"], row["disposition"]) for row in decisions] == [
                (finding, 3, "keep-going"), (finding, 3, "owner-field-check"),
            ]
            _, _, walk = run.store.records("lead2_release_notes")[-1]
            body = digest(run.store, f"{walk['walk']}/DIGEST.md")[1].decode()
            for action in ("keep going", "owner field check"):
                rendered = f"repair-attempts · {finding} · 3 · {action}"
                assert rendered in state["waitingFor"]["ask"]["proposal"] and rendered in body
            assert len([row for _, _, row in run.store.records("rule_hit") if row["ruleId"] == "repair-attempts"]) == 2
            return
        if case.startswith("checker-"):
            if case == "checker-repeat":
                assert len(checker_attempts) == 3 and offer["gate"] == "Repeated work"
                assert "Inspect the fixture receipt" in offer["ask"]["proposal"]
                def carry(item):
                    if item["gate"] == "C":
                        raise Waiting()
                    return dict(request=item["request"], replyId="carry-check", selections=[
                        dict(groupId="round", optionId="report")])
                with closing(Run.reopen(product, provider, carry)) as resumed:
                    assert resumed.run().state == "C" and len(checker_attempts) == 3
            else:
                assert end.state == "C" and len(checker_attempts) == 2
            state = frontdoor.state(product)
            (check,) = state["releaseNotes"]["requiredPromises"].values()
            assert check["status"] == "unexercised"
            assert ("Provide a usable fixture" if case == "checker-limit" else "Current count") in (
                state["waitingFor"]["ask"]["proposal"])
            return
        if case in {"repair-limit", "hunt-limit"}:
            assert end.state == "C" and offer["gate"] == "C"
            if case == "repair-limit":
                assert len(builds) == 3 and "Supply an isolated service" in offer["ask"]["proposal"]
            else:
                assert len(builds) == len(hunts) == 2
                assert "Provide the saved fixture" in offer["ask"]["proposal"]
                assert "hunt-offsite" in state["releaseNotes"]["ownerFieldChecks"]
                (check,) = state["releaseNotes"]["requiredPromises"].values()
                assert check["status"] == "failed" and "Reopen loses the count." in check["reason"]
            return
        if not claim_fault and case not in {"repair-other", "hunt-repeat"}:
            assert end.state == "C"
        else:
            assert end.state == "L2-WALK" and offer["gate"] == "Related findings"
            assert {row["id"] for row in offer["ask"]["groups"][0]["options"]} == {
                "release-notes", "fix-now", "field", "other"}
        if offer["gate"] == "Related findings":
            if claim_fault or case == "hunt-repeat":
                assert len(builds) == 4 and len(hunts) >= 2
                assert "Attempt 3" in offer["ask"]["proposal"] and "Tried reopen fixture 4." in (
                    offer["ask"]["proposal"])
            def take_notes(item):
                if item["gate"] == "C":
                    raise Waiting()
                if case == "repair-other":
                    return dict(request=item["request"], replyId="prose-notes", words="Leave this for release notes.")
                return dict(request=item["request"], replyId="include-notes",
                            selections=[dict(groupId="round", optionId="release-notes")])
            with closing(Run.reopen(product, provider, take_notes)) as resumed:
                assert resumed.run().state == "C"
                if claim_fault or case == "hunt-repeat":
                    assert len(builds) == 4 and len(hunts) >= 2
        state = frontdoor.state(product)
        notes = state["releaseNotes"]
        required, = notes["requiredPromises"].values()
        if claim_fault or case == "hunt-repeat":
            assert required["receipt"] and required["setupVerified"]
            assert any(row["outcome"] == "failed" and row["candidate"] == notes["candidate"]
                       for _, _, row in run.store.records("lead2_hunt_replay"))
            assert required["status"] == "failed"
            assert "Reopen loses the count." in required["reason"]
            assert len(judgments) == (case != "claim-tagged")
        elif case == "repair-other":
            assert required["status"] == "failed" and "A stale edit can overwrite" in required["reason"]
        else:
            assert required["status"] == ("unexercised" if case == "unreachable" else "passed")
        if case == "good" or claim_fault:
            proposal = state["waitingFor"]["ask"]["proposal"]
            assert "passed: Read 15 on the initially opened board." in proposal
            if claim_fault:
                assert "**failed**" in proposal and "Reopen loses the count." in proposal
        assert required["setupVerified"] == (case != "unreachable")
        assert notes["builderTest"]["status"] == "proven"
        assert notes["builderTest"]["candidate"] == state["releaseNotes"]["candidate"]
        if case in {"good", "hunt-overlap"}:
            deliveries = [ref for ref, _, row in run.store.records("lead2_return") if row["outcome"] == "done"]
            exercised = [row["delivery"] for _, _, row in run.store.records("lead2_builder_proof")
                         if row["executionStarted"]]
            assert exercised == deliveries and len(exercised) == len(builds)
        assert notes["recommendAccept"] == (case in {
            "good", "fault", "unrelated", "related", "hunt-overlap", "fresh-after-stalls"})
        if case != "fault":
            assert "Should the board retain the last filter?" in state["waitingFor"]["ask"]["proposal"]
        if repair_case:
            assert len(builds) == 5
            assert [row["outcome"] for _, _, row in run.store.records("lead2_hunt_replay")
                    if row["candidate"] == state["releaseNotes"]["candidate"]] == ["passed"] * 5
