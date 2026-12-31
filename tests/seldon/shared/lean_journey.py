"""Run the default QA path against an app with observable state changes."""

import json
import shlex
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

from seldon.shared import desktop, frontdoor, gitwork
from seldon.shared.decisions import Waiting
from seldon.shared.run import Run


from shared.align_fixture import expanding, expansion, understanding, met


def _build_board(workspace, ready):
    """The old data URL still worked when a clean checkout lost the entire UI."""
    (workspace / ".gitignore").write_text("dist/\n")
    (workspace / "build.cjs").write_text("""
        const fs = require('node:fs');
        const read = name => fs.readFileSync(name + '.txt', 'utf8');
        fs.mkdirSync('dist');
        fs.writeFileSync('dist/index.html', `<button>${read('board')}</button> <span>${read('export')}</span>`);
    """)
    (workspace / "board.cjs").write_text("""
        const file = require('node:path').join(process.env.SELDON_PREPARED_DIR, 'index.html');
        console.log(require('node:url').pathToFileURL(file).href);
    """)
    subprocess.run([desktop.NODE, "build.cjs"], cwd=workspace, check=True)
    shutil.copytree(workspace / "dist", ready)


def _read_board(workspace, recipe, env):
    url = subprocess.check_output(shlex.split(recipe), cwd=workspace, env=env, text=True).strip()
    script = """require(process.env.SELDON_WALK_KIT + '/browser.cjs')(process.argv[1], async ({page}) => {
        const read = async () => console.log(await page.getByRole('button').innerText(),
                                             await page.locator('span').innerText());
        await read();
        await page.reload();
        await read();
    })"""
    return subprocess.check_output(["node", "-e", script, url], env=env, text=True, timeout=90).splitlines()


def _interrupt_work(product, monkeypatch, capsys):
    import asyncio
    import os
    import sys
    import time
    from types import SimpleNamespace

    from seldon.shared import cli

    script = """
import sys
from pathlib import Path
from seldon.shared.run import Run

class Worker:
    def invoke(self, question, started):
        assert question["kind"] == "WORK"
        folder = Path(sys.argv[1]).parent / "interrupted"
        folder.mkdir()
        started(folder)
        path = Path(question["execution"]["cwd"]) / "feature-4.txt"
        with path.open("a") as file:
            file.write("Saved once")
        print(path.parent, flush=True)
        sys.stdin.read()

Run.reopen(sys.argv[1], Worker(), None).run()
"""
    side = frontdoor.side(product)
    side.mkdir(exist_ok=True)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    with subprocess.Popen([sys._base_executable, "-c", script, str(product)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, env=env) as child:
        try:
            (side / "controller.json").write_text(json.dumps({"pid": child.pid}))
            workspace = Path(child.stdout.readline().strip())
            live = frontdoor.state(product)
            assert live["attempt"]["role"] == "builder"

            def interrupt(seconds):
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                else:
                    time.sleep(seconds)

            with monkeypatch.context() as patch:
                patch.setattr(cli, "time", SimpleNamespace(monotonic=time.monotonic, sleep=interrupt))
                code = cli.wait(product, 3)
            line = capsys.readouterr().out
        finally:
            if child.poll() is None:
                child.kill()
    stopped = frontdoor.state(product)
    with monkeypatch.context() as patch:
        patch.setenv("SELDON_ON", "cards")
        reply = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
    living = reply.structured_content["living"]
    reason = stopped["reason"]
    assert stopped["status"] == "PAUSED" and "attempt" not in stopped
    assert "build stopped" in reason.lower() and "process ended" in reason and "build step" in reason
    assert f"revision {live['build']['acceptedRevision']}" in reason and "resume the run" in reason
    assert living["needsOwner"] and reason in living["now"]
    assert code == 0 and reason in line
    return workspace


def lean_journey(tmp_path, monkeypatch, case, capsys=None):
    monkeypatch.delenv("SELDON_ON", raising=False)
    legacy = case == "legacy-qa"
    during = case.startswith("note-")
    change = {"note-export": "Dated export", "note-replace": "Live count",
              "note-retire": "Remove the count"}.get(case)
    planning, assignments = [], []
    operator = case == "qa-operator"
    mixed = case == "qa-reach" or operator
    fault = case.startswith("walker-")
    kit = case.startswith("kit-")
    prep = None
    if case == "runtime-upgrade":
        from shared.runtime_journey import LegacyBoard

        prep = LegacyBoard(tmp_path)
    elif case.startswith("runtime-"):
        from shared.runtime_journey import Rounds

        prep = Rounds(tmp_path, case == "runtime-missing")
    if fault:
        from shared.walk_stall_journey import walker_fault

        native = walker_fault(tmp_path, case)
    saved_events, walks, builds, build_prompts, owner_questions, primary_blocker = [], [], [], [], [], []
    required = []
    product = tmp_path / "product"
    env_step = "Read the count on the venue display."
    recipe = "node board.cjs" if kit else "Run node board.cjs. Seeded demo: staff@example.test."
    counts = {"Current count": ("board", "15"), "Export readiness": ("export", "ready")}
    environment_need = "Read the shared count to check the display."
    probe = 'Get-Command board-reader; winget list board-reader; Test-Path "$env:ProgramFiles\\Board Reader"'
    environment_case = case.startswith("environment-")
    printing = case in ("planned-limit", "tool-limit")
    manual = "Open Print and cancel the native dialog."
    minor = "The count appears twice."
    seen = "You can read the current count on the board."
    limits_summary = "Saving files away from the venue still needs a try."
    reopen_action = "Close the board, reopen it and compare the count."
    interrupted = "A second reading could not be confirmed."
    print_ids = []
    partial = case == "environment-partial"
    ready = case == "environment-ready" or partial
    shared_count = tmp_path / "shared-count.txt"
    limits = "Read only the shared count once."
    early = case == "design-id-grant"
    stopping = case == "design-id-stop"
    steering = case == "design-id-steer"
    advice = "Read the local counter directly."
    note = "End this run." if stopping else "Please independently review the build as it stands."
    plan_blocker_case = case.startswith("design-id-")
    if case == "one-read":
        from seldon.lead2.walk.step_log import W3StepLog

        append = W3StepLog.append

        def fail_once(path, lines):
            if not saved_events:
                saved_events.append(path)
                raise PermissionError("Injected one denied append")
            append(path, lines)

        monkeypatch.setattr(W3StepLog, "append", staticmethod(fail_once))

    def handles(facts, prefix, field):
        result = {}
        for line in facts["Current proposal"].splitlines():
            if line.startswith("[" + prefix):
                alias, _, body = line.partition("] ")
                result[json.loads(body)[field]] = alias[1:]
        return result

    def plan(facts):
        by_title = handles(facts, "s", "title")
        story = {"board": by_title["Board"], "export": by_title["Export"]}
        answer = dict(reason="Use a board and an export.",
            build_order=[dict(outcome=label, stories=[story[file]]) for label, (file, _) in counts.items()],
            promise=[dict(ref=file, action="Open " + label, result=label, not_met_if="The value differs")
                     for label, (file, _) in counts.items()],
            walk=[dict(ref=f"walk-{file}", scenario="Read " + label, interruption="Reopen the file")
                  for label, (file, _) in counts.items()],
            link=[entry for file, _ in counts.values() for entry in
                  (dict(source=story[file], targets=[file]), dict(source=file, targets=[f"walk-{file}"]))])
        if mixed:
            answer["access"] = [dict(id="venue", need=env_step, supplier="Operator",
                                     stand_in="Use the local board.", deferred=True)]
        if environment_case:
            answer["access"] = [dict(id="source", need=environment_need, supplier="Owner",
                                     deferred=False, promises=["board"])]
            if partial:
                answer["access"].append(dict(id="reference", need="Supply a reference reading.",
                                             supplier="Owner", deferred=False, promises=["board"]))
            answer["build_order"][0]["access"] = [item["id"] for item in answer["access"]]
        if case in ("one-read", "go-on"):
            answer["link"].append(dict(source="export", targets=["walk-board"]))
        if case == "go-on":
            answer["link"].extend(dict(source=person, targets=["walk-board"])
                                  for person in handles(facts, "p", "role").values())
        if printing:
            check = dict(ref="paper", action="Print the count", expected="PDF shows the saved count")
            if case == "planned-limit":
                check.update(owner_try=manual)
            answer["check"] = [check]
            answer["link"].append(dict(source="board", targets=["paper"]))
        if plan_blocker_case:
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
                    size="small", size_reason="Two outputs",
                    person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                    story=[dict(ref="board", story="Read the count", title="Board"),
                           dict(ref="export", story="Read the export status", title="Export")],
                    link=[dict(source="brief", targets=["board", "export"]),
                          dict(source="staff", targets=["board", "export"]),
                          dict(source="manager", targets=["board"])]))
            elif kind == "LEAD2-SPEC" and "Build in progress" in facts:
                if during:
                    planning.append(facts)
                    request, = facts["Owner notes"]
                    ids = handles(facts, "v", "result")
                    old = ids["Current count"]
                    if case == "note-replace":
                        story = handles(facts, "s", "title")["Board"]
                        answer = dict(reason=change, retire=[old],
                                      replaces=[dict(source=old, targets=["live"])],
                                      promise=[dict(ref="live", action="Read board", result=change,
                                                    not_met_if="Stale count")],
                                      story_edits=[dict(ref=story, request=request, acceptance=["live"])])
                    elif case == "note-retire":
                        answer = dict(reason=change, story_edits=[dict(ref=old, request=request, remove=True)])
                    else:
                        answer = dict(reason=change, story_edits=[
                            dict(ref=ids["Export readiness"], request=request, result=change)])
                elif steering:
                    assert advice in str(facts["Owner notes"])
                    answer = dict(reason=advice, build_action="build")
                else:
                    assert note in facts["Owner notes"].values()
                    answer = dict(reason=note, build_action="stop" if stopping else "qa")
            elif kind == "LEAD2-ACCESS-CHANGE":
                assert "approved_waves" in str(facts["Owner decisions"])
                remaining = "Connect the venue display." if early else ""
                if early:
                    assert "reconfirm" in facts["Requested action"]
                answer = dict(decision="new", remaining=remaining, reason="Still needs access.")
            elif kind == "LEAD2-SPEC":
                answer = plan(facts)
            elif kind == "REVIEW":
                if "Conflicts" in facts:
                    return json.dumps(dict(reason="Only the browser dialog needs a person.", decisions={
                        key: dict(decision="tool", check=print_ids[0], owner_try=manual)
                        for key in facts["Conflicts"]})), None
                answer = dict(reason="Review the two features.", findings="Two features are covered.")
            elif kind == "LEAD2-W3":
                from shared.w3_fixture import Walker

                # Other scripted walks have no further observations for the same target.
                if not fault and case != "go-on" and walks and (
                        walks[-1]["execution"]["walkTarget"] == execution["walkTarget"]):
                    if printing:
                        assert print_ids[0] not in Walker(question).nodes
                    return json.dumps(self.first_guide if printing or case == "one-read" else {}), None
                walks.append(question)
                if fault:
                    return native.invoke(question, _started)
                walker = Walker(question)
                if case == "go-on" and len(walks) > 1:
                    assert execution["session"] == "reader"
                    walker.ledger = json.loads((walker.target / "findings/findings.json").read_bytes())
                    if len(walks) == 3:
                        assert walker.steps.keys() == set(walker.ledger["ownerQuestions"][0]["evidenceIds"])
                        return json.dumps(walker.save()), None
                    first, step, *_ = walker.steps.values()
                    assert first["scenario"] == step["scenario"] in self.board_scenarios
                    assert [first["phase"], step["phase"]] == ["ordinary", "recovery"]
                    assert len(walker.steps) == 4
                    walker.ledger.pop("notTried")
                    assert (walker.product / "board.txt").read_text() == "15"
                    walker.record("reopened", [step["scenario"]], phase="recovery", expected="15",
                                  observed=(walker.product / "board.txt").read_text())
                    return json.dumps(walker.save()), None
                if during and len(walks) == 1:
                    import asyncio

                    saved = asyncio.run(frontdoor.server().call_tool(
                        "note", dict(run=str(product), words=change, now=case == "note-replace")))
                    assert saved.structured_content["saved"]
                if during and len(walks) > 1:
                    for key, step in walker.steps.items():
                        board = step["promise"] == required[0]
                        if board and case == "note-export" and len(walks) == 2:
                            continue  # A new build walked only for export cannot clear the count.
                        path = walker.product / ("board.txt" if board else "export.txt")
                        walker.record(key, [step["scenario"]], phase=step["phase"], observed=path.read_text(),
                                      expected="15" if board else "ready",
                                      rechecked=["w3:board-count"] if board else [])
                    return json.dumps(walker.save()), None
                if prep:
                    prep.launch(walker, execution, walker.checklist["Local runner"]["startRecipe"])
                    return json.dumps(walker.save()), None
                if kit:
                    handoff = walker.checklist["Local runner"]
                    guide = handoff["freshCopyGuide"]
                    assert handoff["startRecipe"] == recipe and guide["source"] == "docs/start.md"
                    assert "fresh board" in (walker.target / guide["path"]).read_text()
                    assert handoff["demoUsers"] == "Demo staff"
                    assert ("Skip UI" in handoff["browser"]) == (case == "kit-skip")
                    if case != "kit-skip":
                        assert walker.product != builds[-1] and not (walker.product / "dist").exists()
                        readings = _read_board(walker.product, handoff["startRecipe"],
                                               desktop.environment(execution["runtimeEnvironment"]))
                        scenarios = list(walker.nodes)
                        for phase, observed in zip(("ordinary", "recovery"), readings, strict=True):
                            walker.record(phase, scenarios, phase=phase, observed=observed, expected="15 ready")
                        return json.dumps(walker.save()), None
                if case == "repeat":
                    guide = walker.checklist["Local runner"]["freshCopyGuide"]
                    assert guide["source"] == "TRY.md" and (walker.target / guide["path"]).read_text() == recipe
                (promise,) = required
                scenarios = walker.scenarios(promise)
                main = [ref for ref in scenarios if walker.nodes[ref]["kind"] == "walk"]
                board = (walker.product / "board.txt").read_text(encoding="utf-8")
                if printing:
                    assert print_ids[0] in scenarios
                    script = """require(process.argv[1])(process.argv[2], async ({page}) => {
                        await page.evaluate(() => localStorage.count = '15');
                        await page.reload();
                        await page.emulateMedia({media: 'print'});
                        const count = await page.locator('output').innerText();
                        const pdf = await page.pdf();
                        await page.reload();
                        const saved = await page.evaluate(() => localStorage.count);
                        console.log(count, pdf.subarray(0,4).toString(), saved);
                    }, {deadline: 1})"""  # W3 supervises this script directly, outside walk.cjs.
                    env = desktop.environment(execution["runtimeEnvironment"])
                    kit_path = str(Path(env["SELDON_WALK_KIT"]) / "browser.cjs")
                    url = (walker.product / "board.html").as_uri()
                    result = subprocess.check_output([desktop.NODE, "-e", script, kit_path, url],
                                                     text=True, env=env, timeout=90).strip()
                    walker.record("print", print_ids, observed=result, expected="15 %PDF 15")
                    walker.record("duplicate", main, observed=board.count("15"), expected=1, failure=minor)
                    walker.ledger["findings"][-1].update(severity="Minor", mustFix=False)
                    printing_step = dict(action="Print the count.", evidenceIds=walker.evidence(print_ids))
                    guide = dict(mainStory="worked",
                                 owner=manual, steps=[printing_step])
                    self.first_guide = walker.save() | dict(tryIt=guide)
                    return json.dumps(self.first_guide), None
                if mixed:
                    exported = (walker.product / "export.txt").read_text().splitlines()
                    assert exported == list("1234567"[:len(builds)])
                    if len(builds) < 7 and not operator:
                        target = run.store.read(execution["walkTarget"])
                        assert target["interim"] and target["instruction"]["only"] == [promise]
                        assert {(s["promise"], s["phase"]) for s in walker.steps.values()} == {
                            (promise, "ordinary"), (promise, "recovery")}
                        assert "Export readiness" not in str(walker.checklist)
                    if len(builds) == 7:
                        export = set(walker.nodes) - set(main)
                        for phase in ("ordinary", "recovery"):
                            walker.record("export-" + phase, list(export), phase=phase, expected=list("1234567"),
                                          observed=(walker.product / "export.txt").read_text().splitlines())
                if ready:
                    # A granted check adds evidence without rebuilding the candidate.
                    staged = Path(execution["runtimeEnvironment"]["SELDON_PREPARED_DIR"])
                    assert (staged / "export.txt").read_text() == board
                if legacy:
                    main = []
                script = "findings/read-count.cjs"
                (walker.target / script).write_text(
                    "console.log(require('node:fs').readFileSync('board.txt','utf8'));", encoding="utf-8")
                walker.record("board-count", main, observed=board, expected="15", replay=script,
                              failure="The board displays 14 instead of 15.")
                if case == "go-on":
                    self.board_scenarios = main
                    walker.ledger["notTried"].append(dict(evidenceIds=walker.evidence(main) + walker.evidence(main, "recovery"),
                                                        reason="Still need a second reader and a restart"))
                    walker.ledger["ownerQuestions"].append(dict(question="Which export destination?",
                        evidenceIds=[k for k, s in walker.steps.items() if s["scenario"] not in main]))
                    return json.dumps(walker.save()), "reader"
                if during:
                    walker.ledger["findings"][0].update(modules=["board.txt"], tests=["board.cjs"])
                if case == "one-read":
                    claim = walker.ledger["positiveProofClaims"][0]
                    claim["evidenceIds"] = [key for key in claim["evidenceIds"]
                                            if walker.steps[key]["promise"] == promise]
                    claim["evidenceIds"].append("unapproved-step")
                    walker.ledger["positiveProofClaims"].append(dict(
                        claim, claim="Restarted and read 15.", evidenceIds=walker.evidence(main, "recovery")))
                    walker.ledger["notTried"] = ["Offline export", "USB export"]
                    walker.ledger["ownerQuestions"].append(dict(question="Should the board retain the last filter?"))
                elif board == "15":
                    walker.record("reopened", main, phase="recovery", expected="15",
                                  observed=(walker.product / "board.txt").read_text(),
                                  modules=["board.cjs", "imaginary.cjs"], tests=["absent.cjs"])
                if case == "repeat" and len(builds) >= 4:
                    walker.record("export", list(set(walker.nodes) - set(main)),
                                  observed=(walker.product / "export.txt").read_text(),
                                  expected="ready", replay=script, failure="The export is unavailable.")
                answer = walker.save()
                if case == "one-read":
                    answer["tryIt"] = dict(mainStory="unproven",
                        steps=[dict(action=reopen_action, evidenceIds=walker.evidence(main))],
                        obstacle=interrupted, working=seen, untested=limits_summary)
                    self.first_guide = answer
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
                    required.append(count_id)
                    assert "Read Current count" in prompt
                    assert "Read Export readiness" in prompt
                    assert "Test these yourself before you return done" in prompt
                    if case != "one-read":
                        (workspace / "TRY.md").write_text(recipe)
                    (workspace / "board.cjs").write_text("console.log('15');", encoding="utf-8")
                elif during:
                    if case == "note-export" and turn == 3:
                        notes = frontdoor.state(product)["releaseNotes"]
                        assert notes["repairs"]["w3:board-count"]["status"] == "unverified"
                        earlier, = [item for item in notes["items"] if item["id"] == "w3:board-count"]
                        assert earlier["section"] == "history" and not earlier.get("mustFix")
                        assert not notes["recommendAccept"]
                    folder = Path(question["renderContext"]["folder"])
                    assignments.append((json.loads((folder / "assignment.json").read_bytes()), execution))
                    if case == "note-replace":
                        required[0], = [key for key, label in references.items() if label == change]
                elif execution["session"] is None:
                    assert facts["Repair records"]
                reports = met(facts, "Read board.txt and export.txt")
                answer = dict(outcome="done", launch_recipe=recipe, outcomes=reports)
                if printing:
                    assert turn == 1
                    print_ids.extend(k for k in references if references[k] == "PDF shows the saved count")
                    (workspace / "board.html").write_text(
                        "<output></output><script>document.querySelector('output').value="
                        "localStorage.count</script>")
                    (workspace / "board.txt").write_text("15 15")
                    if case == "tool-limit":
                        answer["outcome"] = "blocked"
                        for row in reports:
                            if row["id"] == count_id:
                                row.update(status="blocked", conflicting_rule="Preview needs a window")
                            elif facts["Remaining outcomes"][row["id"]] == "Read the count":
                                row.update(status="not_yet", progress="Only the same preview remains.")
                        mark(question, print_ids[0], workspace)
                    return json.dumps(answer), "builder"
                if mixed:
                    assert turn <= (4 if operator else 3) or walks, "Ready board never reached independent QA"
                    assert turn <= 7 and "Export readiness" in facts["Remaining outcomes"].values()
                    if turn == 1:
                        (workspace / "board.txt").write_text("14")
                    if walks and (workspace / "board.txt").read_text() == "14":
                        assert "The board displays 14 instead of 15" in prompt
                        (workspace / "board.txt").write_text("15")
                    with (workspace / "export.txt").open("a") as output:
                        output.write(f"{turn}\n")
                    if turn < 7:
                        # At turns two and three no one claims readiness or advancement.
                        active = not operator or turn not in (2, 3)
                        answer["outcome"] = "done" if operator and active else "blocked"
                        for row in reports:
                            if references[row["id"]] == "Export readiness":
                                row.update(status="not_yet", advanced=active, progress=f"Export row {turn}")
                            elif operator:
                                row.update(status="not_yet", progress="Waiting for a second reader")
                    else:
                        assert len(walks) == 2, "Recheck the repair once while export work continues"
                    return json.dumps(answer), "builder"
                if prep:
                    prep.build(workspace, execution, facts, prompt, answer)
                    return json.dumps(answer), "builder"
                if kit:
                    if turn == 1:
                        return json.dumps(dict(outcome="blocked", outcomes=[
                            dict(id=count_id, status="not_yet", progress="Setup is incomplete.")])), "builder"
                    assert turn == 2 and "Setup is incomplete" in prompt
                    assert not frontdoor.state(product)["pendingRequests"]
                    (workspace / "docs").mkdir()
                    (workspace / "docs/start.md").write_text("Start a fresh board.")
                    answer.update(fresh_copy_guide="docs/start.md", demo_users="Demo staff", browser_checks=True)
                if environment_case and turn == 3:
                    assert ready and limits in prompt and environment_need in prompt
                    if partial:
                        assert count_id in facts["Verification on hold"]
                        assert count_id not in facts["Remaining outcomes"]
                    actual = shared_count.read_text()
                    path = Path(execution["evidence"]) / "reading.txt"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(actual)
                    answer["real_checks"] = [dict(id="source", passed=actual == (workspace / "board.txt").read_text(),
                                                  observed=actual, file=path.name)]
                    return json.dumps(answer), "builder"
                if environment_case or plan_blocker_case:
                    (workspace / "board.txt").write_text("15", encoding="utf-8")
                    (workspace / "export.txt").write_text("ready", encoding="utf-8")
                    (workspace / "probe.txt").write_text("ready", encoding="utf-8")
                    (workspace / f"feature-{turn}.txt").write_text("Local work", encoding="utf-8")
                    if turn == 1:
                        primary_blocker.append(count_id)
                    export = next(ref for ref, label in references.items() if label == "Export readiness")
                    if environment_case:
                        if turn == 1:
                            for row in reports:
                                if row["id"] == count_id:
                                    row.update(status="blocked", owner_need=environment_need,
                                               environment_check=probe)
                                if row["id"] == export:
                                    row.update(status="not_yet", advanced=True, progress="Export started")
                            return json.dumps(dict(answer, outcome="blocked")), "builder"
                        assert turn == 2 and execution["session"] == "builder"
                        assert "Export started" in prompt and environment_need in prompt
                        assert not frontdoor.state(product)["pendingRequests"] and not shared_count.exists()
                        (workspace / "export.txt").write_text((workspace / "board.txt").read_text())
                        if ready:
                            staged = Path(execution["prepared"])
                            staged.mkdir(parents=True)
                            shutil.copyfile(workspace / "export.txt", staged / "export.txt")
                        reports[0].update(status="blocked", owner_need="The export needs the same source.")
                        return json.dumps(dict(answer, dependencies=[
                            dict(access="$source", promises=[export])])), "builder"
                    if early and "Granted checks" in facts:
                        assert len(walks) == 1 and "digest" in status(run.store)["proof"]
                        # A real check does not resolve the builder's stalled outcome.
                        key, = facts["Granted checks"]
                        proof = Path(execution["evidence"]) / "venue.txt"
                        proof.parent.mkdir(parents=True, exist_ok=True)
                        proof.write_text((workspace / "board.txt").read_text())
                        return json.dumps(dict(answer, outcomes=[], real_checks=[
                            dict(id=key, observed=proof.read_text(), passed=True, file=proof.name)])), "builder"
                    # Changing files must not reset the count for an unrelated stalled outcome.
                    assert turn <= (8 if steering else 5)
                    if steering and turn == 6:
                        assert advice in prompt
                    for row in reports:
                        if row["id"] == count_id:
                            # Even a met claim without evidence stays open. A later omission cannot erase it.
                            row.update(status="met" if turn == 3 else "not_yet", evidence="",
                                       advanced=turn == 2, progress="Display wired" if turn == 2 else "")
                    if turn == 4:
                        reports.clear()
                    if (early or stopping) and turn == 2:
                        import asyncio
                        saved = asyncio.run(frontdoor.server().call_tool(
                            "note", dict(run=str(product), words=note, now=True)))
                        assert saved.structured_content["saved"]
                        if early:
                            mark(question, export, workspace)
                    if turn == 5:
                        mark(question, export, workspace)
                        answer["deviations"] = ["The display still uses a local counter."]
                    return json.dumps(dict(answer, outcome="blocked")), "builder"
                if turn > 1 and not kit and not during:
                    repair = [finding for batch in facts["Repair records"].values()
                              for finding in batch["findings"].values()]
                    for finding in repair:
                        proof = finding["reproduction"]
                        assert proof["file"].startswith("findings/")
                        if "displays 14" in finding["reason"]:
                            assert proof["expected"] == "15" and finding["promises"]
                board = "14" if case == "repeat" or during and turn == 1 else "15"
                (workspace / "board.txt").write_text(board, encoding="utf-8")
                (workspace / "saved.txt").write_text("15", encoding="utf-8")
                export = "offline" if case == "repeat" and turn == 4 else "ready"
                (workspace / "export.txt").write_text(export, encoding="utf-8")
                if kit and case != "kit-skip":
                    _build_board(workspace, execution["prepared"])
                    env = desktop.environment(dict(SELDON_PREPARED_DIR=execution["prepared"],
                                                   SELDON_WALK_KIT=str(Path(facts["Headless helper"]).parent)))
                    assert _read_board(workspace, recipe, env) == ["15 ready", "15 ready"]
                (workspace / f"return-{turn}.txt").write_text("Candidate return", encoding="utf-8")
                return json.dumps(answer), f"builder-{turn}"
            else:
                raise AssertionError(kind)
            return json.dumps(answer), None

    def mark(question, key, workspace):
        from seldon.lead2.common.work_marks import launcher

        # Exercise the real worker command against the active run from the worker's checkout.
        script = launcher(tmp_path, question["execution"]["markTool"])
        if printing:
            subprocess.run([*script, key, "env", "--missing", manual], cwd=workspace, check=True)
            return
        subprocess.run([*script, key, "env", "--missing", "Venue access is unavailable.",
                        "--enable", "Connect the venue display." + (" Also reconfirm wave one." if early else ""), "--check", shlex.join(["node", "board.cjs"]),
                        "--observable", env_step], cwd=workspace, check=True, capture_output=True, text=True)

    def user(item):
        assert item["gate"] != "Build progress"
        if item["gate"] == "Build blocker":
            assert plan_blocker_case and not early and not stopping
            owner_questions.append(item)
            assert len(builds) == 5
            from seldon.shared.owner_card_views import compact, offer, short_description

            card = compact(offer(run.store, "board", item["request"], item))
            shown = short_description(card)
            assert "Display wired" in shown and "Current count" in shown
            assert "3 attempts" in shown and primary_blocker[0] in item["subject"]["blockers"]
            assert "The display still uses a local counter." in item["ask"]["notices"]
            assert [row["id"] for row in card["groups"][0]["options"]] == ["qa", "stop", "other"]
            if steering:
                # Repeated unchanged work after a specific intervention used to re-offer the same card.
                return dict(request=item["request"], replyId="advice", words=advice)
            return dict(request=item["request"], replyId="qa-now", selections=[
                dict(groupId="round", optionId="qa")])
        if item["gate"] in {"C", "Related findings", "Repeated work"}:
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]
            if item["gate"] != "A" or group["id"] == "round"])

    provider = Worker()
    words = "Keep the count and export status visible."
    if environment_case:
        words += " Use the local board file as the stand-in while the shared count is unavailable."
    if legacy:
        from seldon.lead2.pages.status_proof import read_proof
        from seldon.lead2.store import SpecStore
        from shared.w3_legacy import checkpoint

        with closing(Run(product, tmp_path / "workers", words, {}, provider, user)) as initial:
            while initial.store.cursor().state != "L2-WALK":
                initial.step()
            checkpoint(initial.store, required[0])
            candidate = initial.store.cursor().candidate
            spec = SpecStore(initial.store, readonly=True)
            proof = read_proof(initial.store, spec, spec.snapshot().revision, None)
            assert not proof["current"] and not proof["checks"]
            assert not any(story["walked"] for story in proof["stories"].values())
        pending = frontdoor.state(product)
        assert pending["waitingFor"] is None and pending["releaseNotes"] is None
        run = Run.reopen(product, provider, user)
    else:
        run = Run(product, tmp_path / "workers", words, {}, provider, user)
    if printing:
        with closing(run):
            while not run.store.records("lead2_walk"):
                run.step()
        frontdoor.pause(product)
        run = Run.reopen(product, provider, user)
    if during:
        with closing(run):
            while not walks:
                run.step()
        frontdoor.pause(product)
        with closing(Run.reopen(product, provider, user)) as run:
            while not run.store.cursor().decision:
                run.step()
            assert frontdoor.state(product)["waitingFor"]["gate"] == "scope"
        run = Run.reopen(product, provider, user)
    if mixed:
        with closing(run):
            while not run.store.records("lead2_walk") and not run.store.cursor().failure:
                run.step()
            assert walks, run.store.cursor().failure
            notes = frontdoor.state(product)["releaseNotes"]
            assert notes["ownerFieldChecks"]["venue"]["observable"] == env_step
            assert notes["requiredPromises"][required[0]]["status"] == "failed"
        run = Run.reopen(product, provider, user)
    if case == "runtime-upgrade":
        with closing(run):
            while not run.store.cursor().leadReturn:
                run.step()
            prep.checkpoint(run.store)
        run = Run.reopen(product, provider, user)
    elif prep and prep.missing:
        with closing(run):
            while run.store.cursor().state != "L2-WALK":
                run.step()
            prep.delete_runtime()
        run = Run.reopen(product, provider, user)
    if case == "design-id-loss":
        with closing(run):
            while len(builds) < 3:
                run.step()
        builds.append(_interrupt_work(product, monkeypatch, capsys))

        def restart(path):
            nonlocal run
            run = Run.reopen(path, provider, user)
            return frontdoor.state(path)

        with monkeypatch.context() as patch:
            patch.setattr(frontdoor, "spawn", restart)
            frontdoor.resume_run(product)
    if kit or case in {"walker-silent", "walker-ceiling"}:
        from shared.walk_stall_journey import resolve_walk
        with closing(run):
            resolve_walk(run, product, walks, case, monkeypatch, tmp_path)
        run = Run.reopen(product, provider, user)
    if stopping:
        with closing(run):
            assert run.run().state == "STOPPED" and len(builds) == 2 and not walks
            return
    if early:
        # The access answer can arrive before the first walk finishes (or during restart).
        from seldon.lead2.pages.status_read import status
        with closing(run):
            while run.store.cursor().state != "L2-WALK":
                run.step()
            assert len(builds) == 2
            access, = frontdoor.state(product)["pendingRequests"]
            assert "Requested independent QA" in str(access)
            assert "reconfirm" not in str(access) and "Connect the venue display." in str(access)
            frontdoor.relay_answer(product, access["request"], replyId="venue", selections=[
                dict(groupId="round", optionId="enabled")])
        run = Run.reopen(product, provider, user)
    elif environment_case or plan_blocker_case:
        from mcp.server import MCPServer
        from seldon.lead2.pages.status_read import status
        from seldon.shared.owner_card_views import Views

        monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
        with closing(run):
            while not run.store.records("lead2_walk"):
                run.step()
            state = frontdoor.state(product)
            assert state["waitingFor"] is None, state["reason"]
            if environment_case:
                assert not walks and state["releaseNotes"]["allHeld"]
            else:
                assert len(walks) == 1
            (access,) = state["pendingRequests"]
            assert status(run.store)["waiting"]["gate"] == access["gate"]
            views = Views(MCPServer("Access"), frontdoor.opened, frontdoor.Refusal)
            view = views.state(str(product), None, None)
            assert view["living"]["needsOwner"] and view["card"]["request"] == access["request"]
            assert [o["label"] for o in view["card"]["groups"][0]["options"]] == [
                "Make it available", "Skip for now", "Other"]
            if partial:
                assert set(state["releaseNotes"]["ownerFieldChecks"]) == {"source", "reference"}
            elif environment_case:
                assert access["subject"]["id"] == "source"
                assert access["subject"]["environment_check"] == probe and probe in access["ask"]["proposal"]
                assert environment_need in view["card"]["proposal"] and probe in view["card"]["proposal"]
                assert gitwork.git(product, "show", f"{run.store.cursor().candidate}:export.txt") == "15"
                assert state["releaseNotes"]["requiredPromises"][required[0]]["status"] == "unexercised"
            else:
                assert "node board.cjs" in view["card"]["proposal"]
            if environment_case:
                assert run.run().state == "C"
                assert frontdoor.state(product)["waitingFor"]["ask"]["groups"][0]["options"]
        if ready:
            shared_count.write_text("15")
        needs = access["subject"].get("needs") or {"round": access["subject"]}
        picks = [dict(groupId=group, optionId="enabled" if ready and need["id"] == "source" else "field")
                 for group, need in needs.items()]
        frontdoor.relay_answer(product, access["request"], limits if ready else None, replyId="access",
                               selections=picks)
        if plan_blocker_case:
            # Queued between leases. A controller-only test misses the idle widget and status page.
            assert not frontdoor.state(product)["pendingRequests"]
            saved = views.state(str(product), access["request"], "access")
            assert "card" not in saved and not saved["living"]["needsOwner"]
            assert "processing" in saved["living"]["now"].lower()
        run = Run.reopen(product, provider, user)
        if plan_blocker_case:
            from seldon.shared import cli
            from types import SimpleNamespace
            import time

            assert not status(run.store)["waiting"]
            # Advance real records between CLI polls. An unrelated commit must not wake the host.
            ticks = iter([lambda: run.store.record("diagnostic", {}), run.step])
            with monkeypatch.context() as patch:
                patch.setattr(cli, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda _: next(ticks)()))
                assert cli.wait(product, None) == 0
            assert next(ticks, None) is None
        else:
            run.step()
        owed = frontdoor.state(product)["releaseNotes"]["ownerFieldChecks"]
        assert ("source" if partial else access["subject"]["id"]) in owed
    with closing(run):
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        state = frontdoor.state(product, full_spec=True)
        offer = state["waitingFor"]
        if case == "repeat":
            assert offer["gate"] == "Related findings"
            assert len(builds) == 5
            assert "The board displays 14 instead of 15." in offer["ask"]["proposal"]
            assert "Attempt 3" in offer["ask"]["proposal"]
            assert offer["subject"]["repairIds"] == ["w3:board-count"]
            def carry(item):
                if item["request"] != offer["request"]:
                    raise Waiting()
                return dict(request=item["request"], replyId="carry", selections=[
                    dict(groupId="round", optionId="release-notes")])

            with closing(Run.reopen(product, provider, carry)) as resumed:
                assert resumed.run().state == "C"
                release = frontdoor.state(product)
                notes = release["releaseNotes"]
                problem = next(i for i in notes["items"] if i["id"] == "w3:board-count")
                assert problem["symptom"] in release["waitingFor"]["ask"]["proposal"].splitlines()[0]
                assert any(row.get("resolution") == "owner-deferred" and not row["repair"]
                           for row in notes["items"] if row["id"] == "w3:board-count")
                assert not notes["recommendAccept"]
            return
        assert end.state == offer["gate"] == "C"
        notes = state["releaseNotes"]
        if case == "go-on":
            assert len(walks) == 3
            assert notes["requiredPromises"][required[0]]["status"] == "passed"
            assert "Which export destination?" in offer["ask"]["proposal"]
            return
        if printing:
            assert not state["pendingRequests"] and not notes["recommendAccept"]
            assert notes["ownerFieldChecks"][print_ids[0]]["observable"] == manual
            checks = notes["requiredPromises"][required[0]]["scenarios"].values()
            printed, = [row for row in checks if row["scenario"] == print_ids[0]]
            assert printed["status"] == "open" and printed["receipt"]
            assert not notes["mainStoryProven"]
            assert offer["ask"]["groups"][0]["default"] == "change"
            assert any(row["id"] == "w3:duplicate" and row["fixable"] and not row["repair"]
                       for row in notes["items"])
            assert manual in offer["ask"]["proposal"] and minor in offer["ask"]["proposal"]
            notices = "\n".join(offer["ask"]["notices"])
            assert notices.count(manual) == 1 and minor in notices
            assert {"approve", "revise"} <= {o["id"] for o in offer["ask"]["groups"][0]["options"]}
            with closing(Run.reopen(product, provider, user)) as resumed:
                assert resumed.run().decision == offer["request"]
            assert len(builds) == len(walks) == 1
            return
        if during:
            facts, execution = assignments[0]
            key = "w3:board-count"
            if case == "note-retire":
                assert required[0] not in facts["Remaining outcomes"]
                assert key not in execution["repairIds"]
                item, = [row for row in notes["items"] if row["id"] == key]
                assert item["resolution"] == "promise-retired" and not item["fixable"]
            else:
                assert change in facts["Remaining outcomes"].values()
                assert key in execution["repairIds"] and execution["feedback"], execution["repairIds"]
                if case == "note-export":
                    assert len(assignments) == 2 and key in assignments[1][1]["repairIds"]
                batch, = facts["Repair records"].values()
                assert required[0] in batch["expected"]
                finding = batch["findings"][key]
                assert finding["modules"] == ["board.txt"] and finding["tests"] == ["board.cjs"]
                proof = finding["reproduction"]
                assert Path(proof["evidenceDir"]) / proof["file"] == (
                    Path(walks[0]["execution"]["walk"]) / "findings/read-count.cjs")
                assert notes["requiredPromises"][required[0]]["status"] == "passed"
            planner = planning[0]
            count = handles(planner, "v", "result")["Current count"]
            assert planner["Open QA findings"][key]["promises"] == [count]
            assert notes["recommendAccept"]
            return
        if prep:
            assert notes["recommendAccept"]
            if case == "runtime-upgrade":
                return prep.reopen(run.store)
            return prep.verify(product, state)
        if fault:
            from shared.walk_stall_journey import assert_walker_fault

            assert_walker_fault(run.store, notes, offer, walks, case)
            with closing(Run.reopen(product, provider, user)) as reopened:
                assert reopened.run().decision == offer["request"]
            assert frontdoor.state(product)["releaseNotes"] == notes
            return
        if kit:
            assert len(walks) == 1 and not state["pendingRequests"]
            assert "Setup is incomplete" not in str(notes)
            assert ("Skip UI" in str(notes)) == (case == "kit-skip")
            if case != "kit-skip":
                checks = notes["requiredPromises"].values()
                assert len(checks) == 2 and all(c["status"] == "passed" and c["receipt"] for c in checks)
            return
        if legacy:
            assert end.candidate == candidate and len(walks) == len(builds) == 1
            check = notes["requiredPromises"][required[0]]
            assert check["status"] == "unexercised" and check["receipt"] is None
            assert "Q observed a stale display." in offer["ask"]["proposal"]
            assert not any(item["fixable"] for item in notes["items"] if item["section"] == "history")
            return
        if case == "one-read":
            assert notes["recommendAccept"] is False
            assert not notes["mainStoryProven"]
            assert offer["ask"]["groups"][0]["default"] == "change"
            short = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
            proven = next(step for check in notes["requiredPromises"].values()
                          for step in check["scenarios"].values() if step["status"] == "proven")
            assert short.index(seen) < short.index(limits_summary)
            assert proven["reason"] not in short and proven["reason"] in offer["ask"]["proposal"]
            assert short.index(interrupted) < short.index(reopen_action)
            assert "Restarted and read 15." not in short
            for gap in ("Offline export", "USB export"):
                assert gap not in short and gap in offer["ask"]["proposal"]
            assert next(o["label"] for o in offer["ask"]["groups"][0]["options"]
                        if o["id"] == "approve") == "Accept anyway"
            (step_log,) = saved_events
            assert recipe == json.loads((step_log.parent / "checklist.json").read_bytes())["Local runner"]["startRecipe"]
            for gap in ("unexercised", "Reopen the file", "Should the board retain", "Offline export", "setup guide"):
                assert gap in offer["ask"]["proposal"]
            steps = [json.loads(line)["step"] for line in step_log.read_text().splitlines()]
            assert steps == ["walker-start", "walker-returned"] * 2 + ["result"]
            assert notes["requiredPromises"][required[0]]["status"] == "partly evidenced"
            other, = [row for ref, row in notes["requiredPromises"].items() if ref != required[0]]
            assert other["status"] == "partly evidenced" and other["receipt"] == proven["receipt"]
            assert all(not s["receipt"] for s in other["scenarios"].values() if s["phase"] == "recovery")
            return
        check = notes["requiredPromises"][required[0]]
        if mixed:
            assert check["status"] == "passed" and check["receipt"]
            assert notes["candidate"] == end.candidate == walks[-1]["facts"]["Candidate"]
            # A passed interim board can mask reusing old evidence on the last candidate.
            final = json.loads((Path(walks[-1]["execution"]["walk"]) / "checklist.json").read_bytes())
            assert final["candidate"] == end.candidate and len(final["steps"]) == 4
            for prior in walks[:-1]:
                earlier = json.loads((Path(prior["execution"]["walk"]) / "checklist.json").read_bytes())
                assert earlier["candidate"] != end.candidate and final["steps"].keys().isdisjoint(earlier["steps"])
            checks = notes["requiredPromises"]
            assert {s["promise"] for s in final["steps"].values()} == checks.keys() and len(checks) == 2
            for key, step in final["steps"].items():
                receipt = run.store.read(checks[step["promise"]]["scenarios"][key]["receipt"])
                assert receipt["candidate"] == end.candidate and receipt["target"] == final["target"]
                assert receipt["evidenceIds"] == [key] and not receipt["failed"]
            assert notes["ownerFieldChecks"]["venue"]["observable"] == env_step
            assert not notes["recommendAccept"] and not state["pendingRequests"]
            assert gitwork.git(product, "show", f"{end.candidate}:export.txt").splitlines() == list("1234567")
            return
        if environment_case:
            assert not notes["recommendAccept"]
            assert len(builds) == 2 + ready and not owner_questions and not state["pendingRequests"]
            assert not any(item["attempted"] for _, _, row in run.store.records("lead2_loop_attempt")
                           for key, item in row["items"].items() if key in notes["requiredPromises"])
            if ready:
                proof = notes["environmentChecks"]["source"]
                assert proof["request"] == access["request"] and proof["revision"] == notes["revision"]
                assert proof["candidate"] == end.candidate and Path(proof["file"]).read_text() == "15"
                if partial:
                    assert set(notes["ownerFieldChecks"]) == {"reference"}
                    assert check["status"] == "unexercised" and not check["receipt"]
                    return
                assert not notes["ownerFieldChecks"] and len(walks) == 1
                assert check["status"] == "passed" and check["receipt"]
                return
            field = notes["ownerFieldChecks"]["source"]
            assert field["observable"] == environment_need
            assert offer["ask"]["proposal"].count(environment_need) == 1
            assert (check["status"], check["receipt"]) == ("unexercised", None)
            assert gitwork.git(product, "show", f"{end.candidate}:feature-2.txt") == "Local work"
        elif early:
            assert not owner_questions and len(walks) == 2
            assert status(run.store)["proof"]["walk"] == offer["subject"]["walk"]
            assert notes["environmentChecks"] and not notes["recommendAccept"]
        elif plan_blocker_case:
            assert len(owner_questions) == 1 and len(builds) == (8 if steering else 5)
            if case == "design-id-loss":
                assert gitwork.git(product, "show", f"{end.candidate}:feature-4.txt") == "Saved once"
            assert all(session == "builder" and "Continue." in prompt.splitlines() and "assignment.json" in prompt
                       for session, prompt in build_prompts[1:])
            assert check["status"] == "passed"
            assert any("Connect the venue display." in item["procedure"]
                       for item in notes["ownerFieldChecks"].values())
