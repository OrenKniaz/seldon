"""Checker tool, clean independent executions, repair build and owner release in one journey."""

import asyncio
import json
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path
from threading import Barrier

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from seldon.lead2.pages.status_read import status
from seldon.shared import frontdoor, gitwork
from seldon.shared.decisions import Waiting
from seldon.shared.providers import Provider, ROLES
from seldon.shared.run import Run
from seldon.shared.store import Store


def checker_journey(tmp_path, monkeypatch, mode, workers, *, planner_observables=False, struggle=False, hunt=False):
    enabled = "linkObservables" if planner_observables else "checker2"
    monkeypatch.setenv("SELDON_ON", enabled + (",bugHunt" if hunt else ""))
    monkeypatch.setenv("SELDON_CHECKER2_MODE", mode)
    monkeypatch.setenv("SELDON_CHECKER2_WORKERS", str(workers))
    product = tmp_path / "product"
    prepares = Provider(tmp_path / "calls", {"providers": ROLES, "codexCommand": ["codex"]})
    builds, visited = [], []
    shared_claims, meet = {}, Barrier(workers, timeout=25)
    interruption = deferred = None
    directions = 0
    counts = {"Current count": ("board", "15"), "Export readiness": ("export", "ready")}
    owner_procedure = "At the venue, open the board on the manager's phone and verify the count is 15."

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

    async def prove(question):
        nonlocal interruption, deferred
        facts, execution = question["facts"], question["execution"]
        _, invocation = prepares.prepare(question)
        command = invocation["command"]
        options = tomllib.loads("\n".join(command[i + 1] for i, arg in enumerate(command) if arg == "-c"))
        workspace = Path(execution["walk"])
        suite = workspace / "checks/walk"
        suite.mkdir(parents=True, exist_ok=True)
        config = options["mcp_servers"]["plan"]
        async with stdio_client(StdioServerParameters(**config)) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert {"expect_observations", "report_result", "run_check", "promise", "trace", "search"} <= tools
                assert not {"link_check", "report_fix"} & tools

                async def call(tool, **args):
                    result = await session.call_tool(tool, args)
                    assert not result.is_error, result
                    return result.structured_content or json.loads(result.content[0].text)

                async def report(args, red=False):
                    nonlocal interruption
                    receipt = await call("report_result", **args)
                    assert receipt["credited"], receipt
                    if red and interruption is None:
                        interruption = dict(args=args, report=receipt["report"], retried=False)
                        return True
                    return False

                if interruption and not interruption["retried"]:
                    receipt = await call("report_result", **interruption["args"])
                    assert receipt["report"] == interruption["report"]
                    interruption["retried"] = True

                manual = iter(facts.get("Batches", ()))
                while assigned := (await call("next") if mode == "pull" else next(manual, {})):
                    if assigned.get("complete"):
                        break
                    batch = assigned["batch"]
                    if mode == "pull":
                        assert (await call("next"))["batch"] == batch
                    if workers > 1 and len(builds) == 1 and workspace not in shared_claims:
                        shared_claims[workspace] = batch
                        await asyncio.to_thread(meet.wait)
                    visited.append((len(builds), batch))
                    nodes = assigned["nodes"]
                    items = assigned["tuples"] or {"integrated": {}}
                    unexercised = {}
                    for key, row in items.items():
                        file, expected = counts[nodes[row["promise"]]["result"]] if row else ("probe", "ready")
                        assert row or batch == "integrated"
                        repro = dict(reason=f"Read the {file} file.", actions=[f"Open {file}.txt"],
                                     observed=expected)
                        if row and nodes[row["role"]]["role"] == "Manager":
                            assert not planner_observables, "The owner's field link went to the local checker."
                            unexercised[key] = dict(disposition="blocked", reason="Manager has no file access here.")
                            continue
                        script = f"{file}.cjs"
                        if mode == "nudge" and len(builds) == 2 and file == "export":
                            earlier = next(row for row in facts["Saved checks to diagnose"].values()
                                           if row["tuple"] == key)
                            assert earlier["tuple"] == key and earlier["outcome"] == "failed"
                            with closing(Store(product, readonly=True)) as reader_store:
                                failure, = [row for row in status(reader_store)["checker"]["receipts"]
                                            if row["disposition"] == "replay"]
                                assert failure["outcome"] == "failed" and failure["outputRef"] == earlier["output_ref"]
                                assert failure["witnessed"] and not failure["credited"]
                            await report(dict(tuple_id=key, disposition="defect", test_file=script,
                                              output_ref=earlier["output_ref"], assertion="read",
                                              expectation_ref=earlier["expected_observation"]["id"],
                                              repro={**repro, "observed": "held", "severity": "Major"}))
                            continue
                        if mode == "push" and len(builds) == 1 and file == "export":
                            assert deferred is not None
                            await report(deferred)
                            continue
                        if mode == "push" and len(builds) == 1 and file == "board":
                            with closing(Store(product, readonly=True)) as reader_store:
                                export, = [key for key, scope in status(reader_store)["checker"]["tuples"].items()
                                           if scope["promise"] != row["promise"]]
                            export_obs = await call(
                                "expect_observations", observations={export: "Staff reads ready from export.txt."})
                            deferred = dict(tuple_id=export, disposition="pass", test_file=script,
                                            expectation_ref=export_obs["observations"][export]["id"],
                                            assertion="export", repro=dict(reason="Export status is ready.",
                                                                           observed="ready"))
                        (suite / script).write_text(
                            "const assert = require('node:assert/strict');\n"
                            "const fs = require('node:fs');\n"
                            "const check = require('../kit/checker-assert.cjs');\n"
                            "module.exports = async () => {\n"
                            "  const verify = async () => {\n"
                            "    let loaded = false;\n"
                            "    setTimeout(() => { loaded = true; }, 75);\n"
                            f"    const value = await check.waitFor(() => loaded && fs.readFileSync('{file}.txt', 'utf8'), 2500);\n"
                            f"    assert.equal(value, '{expected}');\n"
                            "  };\n"
                            f"  await check('present', {json.dumps([key])}, () => assert.ok(fs.existsSync('{file}.txt')));\n"
                            "  await check(' Read ', [], verify);\n"
                            f"  await check('read', {json.dumps([f' {key.upper()} '])}, verify);\n"
                            f"  await check('export', {json.dumps([deferred['tuple_id']] if deferred and file == 'board' else [])}, "
                            "() => assert.equal(fs.readFileSync('export.txt', 'utf8'), 'ready'));\n"
                            "  await check('unscoped', () => assert.ok(true));\n"
                            "  await check('other-scope', ['integrated'], () => assert.ok(true));\n"
                            f"  await check('inconsistent', {json.dumps([key])}, () => assert.ok(true));\n"
                            f"  await check('inconsistent', {json.dumps([key])}, () => check.waitFor(() => false, 100));\n"
                            "  throw new Error('Crash after assertions');\n"
                            "};\n", encoding="utf-8")
                        red = not hunt and file == "board" and len(builds) == 1
                        late = await call("run_check", test_file=script) if mode == "nudge" and red else None
                        expectation = await call("expect_observations", observations={key: expected})
                        expected_ref = expectation["observations"][key]["id"]
                        if planner_observables and row:
                            planned = row["expectedObservation"]
                            assert planned["id"] == expected_ref and planned["surface"] == "state"
                            assert planned["text"] == f"Staff reads {expected} from {file}.txt."
                        result = await call("run_check", test_file=script)
                        assert result["assertions"]["read"]["outcome"] == ("failed" if red else "passed")
                        if deferred and mode == "push" and file == "board":
                            deferred["output_ref"] = result["output_ref"]
                        if red:
                            repro.update(reason="Staff saw 14 instead of 15.", observed="14", severity="Major")
                        args = dict(tuple_id=key, disposition="defect" if red else "pass", test_file=script,
                                    output_ref=result["output_ref"], assertion=" READ ", repro=repro,
                                    expectation_ref=expected_ref)
                        if mode == "nudge" and red and interruption is None:
                            corrections = [
                                ("unknown_id", {"tuple_id": key.split("/")[0][:8]}),
                                ("unbound", {"test_file": "different.cjs"}),
                                ("unknown_assertion", {"assertion": "missing"}),
                                ("disposition_mismatch", {"disposition": "pass"}),
                                ("ambiguous_id", {"assertion": "inconsistent"}),
                                ("unverified", {"output_ref": "", "test_file": ""}),
                                ("out_of_scope", {"tuple_id": "integrated"}),
                                ("expectation_required", {"expectation_ref": "r0"}),
                                ("expectation_unbound", {"output_ref": late["output_ref"]}),
                                ("assertion_out_of_scope", {"assertion": "unscoped", "disposition": "pass"}),
                                ("assertion_out_of_scope", {"assertion": "other-scope", "disposition": "pass"}),
                            ]
                            for reason, change in corrections:
                                rejected = await call("report_result", **{**args, **change})
                                assert not rejected["credited"] and rejected["reason"] == reason and rejected["detail"]
                                if reason == "unknown_id":
                                    assert key in rejected["valid_ids"]
                                if reason == "unknown_assertion":
                                    assert "read" in rejected["available_assertions"]
                                if reason == "assertion_out_of_scope":
                                    assert rejected["available_assertions"] == ["present", "read"]
                            gap = "The file exists. The assertion must read its count."
                            partial = await call("report_result", **{**args, "disposition": "partial",
                                "assertion": "present", "gap": gap, "gap_type": "assertion",
                                "repro": {**repro, "observed": "The file exists."}})
                            amended = await call("report_result", **{**args, "disposition": "pass",
                                "assertion": "present", "gap": gap, "gap_type": "assertion",
                                "repro": {**repro, "observed": "The file exists."}})
                            assert amended["report"] == partial["report"]
                            assert partial["gap"] == gap and partial["expected_observation"]["id"] == expected_ref
                            assert not partial["credited"] and not partial["settled"]
                        if await report(args, red):
                            return True
                    if unexercised:
                        incomplete = await call("finish_batch", batch_id=batch, reason="Staff walked the board.")
                        assert set(incomplete["outstanding"]) == unexercised.keys()
                        if mode == "pull":
                            returned = await call("next")
                            assert returned["batch"] == batch and set(returned["tuples"]) == unexercised.keys()
                        finished = await call("finish_batch", batch_id=batch, reason="Manager was left unverified.",
                                              unexercised=unexercised)
                        assert finished["receipt"]

    class Worker:
        def invoke(self, question, _started):
            kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
            if kind == "LEAD2-ALIGN":
                answer = dict(reason="The count and export are independent.", aligned=True, product_name="Board",
                    size="small", size_reason="Two outputs", idea_sentence=[1],
                    person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager"),
                            *([dict(ref="guest", role="Guest")] if planner_observables else [])],
                    story=[dict(ref="board", story="Read the count", title="Board"),
                           dict(ref="export", story="Read the export status", title="Export")],
                    link=[dict(source="brief", targets=["board", "export"]),
                          dict(source="staff", targets=["board", "export"]),
                          dict(source="manager", targets=["board"]),
                          *([dict(source="guest", targets=["board"])] if planner_observables else [])])
            elif kind == "LEAD2-SPEC":
                answer = plan(facts)
            elif kind == "REVIEW":
                answer = dict(reason="Review the two features.", findings="Two features are covered.")
            elif kind == "LEAD2-LINK-OBSERVABLES":
                observables = {}
                for key, scope in facts["Link IDs"].items():
                    role = facts["Nodes"][scope["role"]]["role"]
                    file, value = counts[facts["Nodes"][scope["promise"]]["result"]]
                    observables[key] = (
                        dict(surface="owner", observable="The manager's phone shows 15.", procedure=owner_procedure)
                        if role == "Manager" else
                        dict(surface="not_applicable", observable="Guests have no board access.", procedure="")
                        if role == "Guest" else
                        dict(surface="state", observable=f"Staff reads {value} from {file}.txt.", procedure=""))
                answer = dict(observables=observables)
            elif kind == "WORK":
                workspace = Path(execution["cwd"])
                if builds:
                    batch, = facts["Repair records"].values()
                    finding, = batch["findings"].values()
                    repro = finding["reproduction"]
                    name, want, actual = (("reopen", "15", "0") if hunt else
                                          ("board", "15", "14") if len(builds) == 1 else
                                          ("export", "ready", "held"))
                    assert repro["file"] == f"checks/walk/{name}.cjs" and repro["suite"]
                    assert repro["assertionOutput"]["outcome"] == "failed"
                    criterion = f"Staff reads {want} from {name}.txt." if planner_observables else want
                    assert repro["expected"] == criterion and repro["observed"] == actual
                    assert repro["actions"] and repro["command"] and repro["checkoutCommand"]
                    cold = gitwork.admit(product, workspace.parent, repro["suite"])
                    try:
                        red = subprocess.run(["node", "checks/kit/walk.cjs", f"{name}.cjs"], cwd=cold,
                                             capture_output=True)
                        assert red.returncode == 1 and b"AssertionError" in red.stderr and actual.encode() in red.stderr
                    finally:
                        gitwork.git(product, "worktree", "remove", "--force", cold)
                builds.append(workspace)
                (workspace / "board.txt").write_text("14" if len(builds) == 1 and not hunt else "15",
                                                      encoding="utf-8")
                if hunt:
                    (workspace / "reopen.txt").write_text("0" if len(builds) == 1 else "15", encoding="utf-8")
                    builder_tests = workspace / "tests"
                    builder_tests.mkdir(exist_ok=True)
                    (builder_tests / "board.cjs").write_text("module.exports = async () => {};", encoding="utf-8")
                (workspace / "export.txt").write_text(
                    "held" if mode == "nudge" and len(builds) == 2 else "ready", encoding="utf-8")
                (workspace / "probe.txt").write_text("ready", encoding="utf-8")
                answer = dict(outcome="done", note="Board and export are ready.", acknowledged=True)
            elif kind == "LEAD2-HUNT":
                assert hunt and len(builds) == 1 and (1, "integrated") in visited
                assert not execution["session"] and "Accepted plan" in facts
                assert not (Path(execution["walk"]) / "tests/board.cjs").exists()
                suite = Path(execution["walk"]) / "checks/walk"
                suite.mkdir(parents=True, exist_ok=True)
                (suite / "reopen.cjs").write_text(
                    "const check = require('../kit/checker-assert.cjs');\n"
                    "const assert = require('node:assert/strict');\n"
                    "const fs = require('node:fs');\n"
                    "module.exports = async () => {\n"
                    "  await check('reopen', () => assert.equal(fs.readFileSync('reopen.txt', 'utf8'), '15'));\n"
                    "  await check('open', () => assert.equal(fs.readFileSync('board.txt', 'utf8'), '15'));\n"
                    "};\n", encoding="utf-8")
                claim = dict(file="reopen.cjs", reason="Reopening loses the visible count.",
                             expected="15", observed="0", actions=["Reopen the board."], severity="Major")
                answer = dict(note="Tried opening and reopening the board.", findings=[
                    dict(claim, assertion="reopen"), dict(claim, assertion="open")])
            elif "Accepted plan" in facts:
                return json.dumps(dict(flows="Open the board as Staff and Manager; open export as Staff.",
                                       bindings=[])), "checker-" + str(len(builds))
            else:
                assert workers > 1 or execution["session"] == "checker-" + str(len(builds))
                if struggle:
                    return json.dumps(dict(note="I could not observe the board.", guide_path="")), execution["session"]
                if asyncio.run(prove(question)):
                    raise Waiting()
                return json.dumps(dict(note="Finished the available flows.", guide_path="")), (
                    execution["session"] or "paired-" + Path(execution["walk"]).name)
            return json.dumps(answer), None

    def user(item):
        nonlocal directions
        if struggle and item["gate"] == "Model setup":
            raise Waiting()
        if struggle and item["gate"] == "Checker direction":
            directions += 1
            options = {row["id"] for row in item["ask"]["groups"][0]["options"]}
            assert ("models" in options) is (directions == 2)
            return dict(request=item["request"], replyId=f"direction-{directions}", selections=[
                dict(groupId="round", optionId="another" if directions == 1 else "models")])
        if item["gate"] == "C":
            raise Waiting()
        assert item["gate"] != "Checker direction", item["ask"]
        if item["gate"] == "B" and planner_observables:
            proposal = item["ask"]["proposal"]
            assert all(text in proposal for text in (owner_procedure, "Staff reads 15 from board.txt.",
                                                     "Guests have no board access."))
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]])

    provider = Worker()
    setup = {}
    if struggle:
        monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
        setup = {"providers": ROLES, "providerCatalog": {"codex": dict(
            installed=True, signedIn=True, version="fake", verified=True, hint="",
            models={"gpt-6.1-sol": ["low", "medium", "high"]})}}
    with closing(Run(product, tmp_path / "workers", "Keep the count and export status visible.",
                     setup, provider, user, mode="lead2")) as run:
        if hunt:
            end = run.run()
            assert end.state == "C", (end.failure, run.store.records("lead2_fault"))
            assert len(builds) == 2
            assert frontdoor.state(product)["waitingFor"]["gate"] == "C"
            assert all(not row["blocked"] for row in frontdoor.state(product)["releaseNotes"]["items"])
            return
        if struggle:
            from seldon.shared import model_settings
            options = model_settings.view(run.store, setup["providerCatalog"])
            model_settings.change(run.store, options["recommended"], options)
            assert run.run().state == "L2-WALK"
            offer = frontdoor.state(product)["waitingFor"]
            assert directions == 2 and offer["gate"] == "Model setup"
            assert "higher effort for the checker" in offer["ask"]["delta"]
            assert len(run.store.records("provider_setup")) == 1
            return
        assert run.run().state == "L2-WALK"
        active = status(run.store)["checker"]
        assert active["counts"] == dict(attempted=workers, witnessed=workers, credited=workers)
        assert interruption["report"] in {row["id"] for row in active["receipts"]}
        events_path = product / ".seldon/tuple-events.jsonl"
        events = [json.loads(line) for line in events_path.read_bytes().splitlines()]
        key = interruption["args"]["tuple_id"]
        related = [event for event in events if event["tuple"] == key]
        assert {"assigned", "attempted", "assertion", "report_sent", "credited"} <= {e["kind"] for e in related}
        assert any(e["kind"] == "assertion" and e["outcome"] == "failed" for e in related)
    with closing(Run.reopen(product, provider, user)) as run:
        end = run.run()
        assert end.state == "C", (end.failure, run.store.records("lead2_fault"))
        assert len(builds) == (3 if mode == "nudge" else 2) and interruption["retried"]
        final = frontdoor.state(str(product))
        assert final["waitingFor"]["gate"] == "C"
        projected = status(run.store)
        if planner_observables:
            from seldon.lead2.pages import walk_page

            digest = projected["proof"]["digest"].removeprefix("walk-digest/")
            _, content = walk_page.digest(run.store, digest + "DIGEST.md")
            assert b"## Coverage" in content and b"## Refusals by reason" in content
            assert b"Slowest recorded steps" in content and b"Provider time and tokens by phase" in content
            assert b"-output.json)" in content and b".cjs)" in content
            _, traced = walk_page.digest(run.store, digest + "tuple-events.jsonl")
            events = [json.loads(line) for line in traced.splitlines()]
            assert any(event["kind"] == "closed" for event in events)
        assert final["releaseNotes"]["checkerCoverage"] == projected["checker"]["counts"]
        unverified = [row for row in final["releaseNotes"]["items"] if row["section"] == "unverified"]
        proposal = final["waitingFor"]["ask"]["proposal"]
        if planner_observables:
            assert not unverified
            field, = final["releaseNotes"]["ownerFieldChecks"].values()
            assert field["procedure"] == owner_procedure and owner_procedure in proposal
            excluded, = final["releaseNotes"]["notApplicableLinks"].values()
            assert excluded["reason"] == "Guests have no board access."
            assert "### Not applicable" in proposal and "Guest · Read Current count — Guests have no board access." in proposal
            assert projected["checker"]["counts"] == dict(attempted=2, witnessed=2, credited=2)
        else:
            assert [row["byRole"] for row in unverified] == [{"Manager": ["Read Current count"]}]
            assert "Manager" in proposal
        board = next(row for row in projected["checker"]["receipts"]
                     if row["tuple"] == interruption["args"]["tuple_id"] and row.get("earlier"))
        assert board["candidate"] == end.candidate and board["credited"]
        assert (1, "delivery-1") in visited and (1, "delivery-2") in visited and (1, "integrated") in visited
        assert visited.count((1, "integrated")) == 1
        if workers > 1:
            assert set(shared_claims.values()) == {"delivery-1", "delivery-2"}
        assert final["releaseNotes"]["works"]
