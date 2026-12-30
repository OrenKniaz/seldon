"""Fixture-only acceptance of the existing-project path through real Git and QA."""

import asyncio
import json
import stat
import subprocess
from pathlib import Path

import pytest

from shared.align_fixture import met
from mcp.server.mcpserver.exceptions import ToolError

from seldon.lead2.pages import status_page
from seldon.shared import frontdoor, gitwork
from seldon.shared.providers import render_question
from seldon.shared.run import Run

DOCS = {
    "CHARTER.md": "# Shift board\nPreserve the displayed count of 15.\n",
    "PLAN.md": "# Shift board plan\nAdd a CSV export for the current count.\n",
    "docs/WP-1.md": "# Export\nUse the same count as the board. Keep the existing command.\n",
    "AGENTS.md": "# Project rules\nWith each delivery update PLAN.md. Keep test_board.cjs passing.\n",
}
BOARD = "console.log(15);\n"
CHECK = """const { execFileSync } = require('node:child_process');
const assert = require('node:assert/strict');
assert.equal(execFileSync(process.execPath, ['board.cjs'], { encoding: 'utf8' }).trim(), '15');
"""
CORRECTION = "Export is just starting. The board must behave exactly as before."


from shared.align_fixture import expanding, expansion, understanding


def fixture(project):
    (project / "docs").mkdir(parents=True)
    (project / "src").mkdir()
    for name, content in {**DOCS, "board.cjs": BOARD, "test_board.cjs": CHECK,
                          "src/display.js": "export const label = 'On shift';"}.items():
        (project / name).write_bytes(content.encode())
    gitwork.git(project, "init", "--quiet")
    gitwork.git(project, "add", "-A")
    gitwork.git(project, "-c", "user.name=Fixture Owner", "-c", "user.email=fixture@example.test",
                "commit", "--quiet", "-m", "Existing shift board")
    return gitwork.git(project, "rev-parse", "HEAD")


def journey(tmp_path, monkeypatch, *, pages=False):
    project = tmp_path / "fixture"
    base = fixture(project)
    shown = {}
    if pages:
        monkeypatch.setenv("SELDON_SPEC_DOCS", "1")
        gitwork.git(project, "config", "user.name", "Fixture Owner")
        gitwork.git(project, "config", "user.email", "fixture@example.test")
        if pages == "edited":
            index = project / "docs/design/README.md"
            index.parent.mkdir()
            index.write_text("# Our hand-maintained board guide")
            gitwork.git(project, "add", "docs/design/README.md")
            gitwork.git(project, "commit", "-m", "Explain the board")
            base = gitwork.git(project, "rev-parse", "HEAD")
    original_rule = (project / "AGENTS.md").read_bytes()
    side = frontdoor.side(project)
    monkeypatch.delenv("SELDON_ON", raising=False)
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    monkeypatch.setattr(status_page, "links", lambda project: {})
    server = frontdoor.server(lambda: {})
    with pytest.raises(ToolError, match="explicitly select"):
        asyncio.run(server.call_tool("start", {"folder": str(project), "dream": "Continue the board"}))
    started = asyncio.run(server.call_tool("start", {"folder": str(project), "existing": True}))
    assert not started.is_error, started
    assert (side / "state.sqlite3").is_file()
    assert gitwork.git(project, "rev-parse", "HEAD") == base
    assert not gitwork.git(project, "status", "--porcelain")
    (project / "draft.txt").write_text("Staged by owner")
    gitwork.git(project, "add", "draft.txt")
    (project / "draft.txt").write_text("Still editing")
    reading = "The count command is implemented and test_board.cjs asserts 15."
    wanted = {"Keep the count at 15": ("board.cjs", "15"), "Export count as CSV": ("export.cjs", "count\n15")}
    development = ["Run the existing count check before changing the board."]
    survey_count = 0

    def provider(question):
        nonlocal survey_count
        kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
        if kind == "LEAD2-EXISTING-PROJECT":
            survey_count += 1
            repo = Path(execution["inspectProject"])
            assert (repo / "board.cjs").read_text(encoding="utf-8") == BOARD
            assert (repo / "test_board.cjs").is_file()
            return dict(macro_paths=list(DOCS), working=[reading], in_progress=["Export status unclear."],
                        decisions=["Confirm whether exporting has started."])
        if kind in {"LEAD2-ALIGN", "LEAD2-SPEC", "REVIEW"}:
            prompt = render_question(question)[0]
            for name, content in DOCS.items():
                blob = gitwork.git(project, "rev-parse", f"{base}:{name}")
                assert blob in prompt and name in prompt
                doc = facts["Existing project source documents (macro input)"][name]
                assert Path(doc["read_only_file"]).read_bytes() == content.encode() and content not in prompt
            assert reading in prompt
        if kind == "LEAD2-ALIGN":
            if expanding(question):
                return expansion()
            if facts.get("Earlier replies"):
                assert CORRECTION in facts["Earlier replies"]
                return understanding(dict(reason="Retain count, start export", product_name="Shift board",
                                          size="small", size_reason="Two local commands", build_work=development))
            return understanding(dict(reason="Keep the count and add CSV", product_name="Shift board", size="small", size_reason="Two local commands",
                        build_work=development,
                        person=[dict(ref="staff", role="Staff")],
                        story=[dict(ref="board", story="Open the board and export its count", title="Shift board")],
                        link=[dict(source=ref, targets=["board"]) for ref in ("brief", "staff")]))
        if kind == "LEAD2-SPEC":
            assert CORRECTION in facts["Earlier replies"]
            assert facts["Development work"] == development
            display = Path(execution["inspectProject"]) / "src/display.js"
            label = display.read_text(encoding="utf-8").split("'")[1]
            assert label == "On shift" and label not in prompt
            return dict(reason=f"Keep the {label} label from src/display.js", build_order=[
                dict(outcome="Keep count and add export", stories=["s1"])],
                promise=[dict(ref=f"command-{i}", action=f"Run {file}", result=label,
                              not_met_if="Output contains C:/private" if pages in ("edited", "private") else "Wrong CLI output")
                         for i, (label, (file, _)) in enumerate(wanted.items())],
                walk=[dict(ref=f"w{i}", scenario=f"Run {file}", interruption="Run again in a new process")
                      for i, (file, _) in enumerate(wanted.values())],
                link=[dict(source=source, targets=[target]) for i in range(len(wanted))
                      for source, target in (("s1", f"command-{i}"), (f"command-{i}", f"w{i}"))])
        if kind == "REVIEW":
            return dict(reason="Review the new and retained behavior", findings="Both commands have checks.")
        if kind == "LEAD2-REQUIRED-PROOF":
            return dict(required=list(facts["Promises"]))
        if kind == "WORK":
            assert facts["Development work"] == development
            workspace = Path(execution["cwd"])
            assert workspace != project and (workspace / "AGENTS.md").read_bytes() == original_rule
            prompt = render_question(question)[0]
            assert "AGENTS.md" in prompt and "update the project's plan documents" in prompt
            assert (workspace / "PLAN.md").read_bytes() == DOCS["PLAN.md"].encode()
            for path, text in shown.items():
                assert (workspace / path).read_bytes() == text.encode()
            subprocess.run(["node", "test_board.cjs"], cwd=workspace, check=True)
            (workspace / "export.cjs").write_text("console.log('count\\n15');\n", encoding="utf-8")
            with (workspace / "PLAN.md").open("a", encoding="utf-8") as plan:
                plan.write("\nDelivered CSV export.\n")
            return dict(outcome="done", outcomes=met(facts, "node test_board.cjs"), summary="Export the displayed count as CSV and update the plan")
        if kind == "LEAD2-W3":
            from shared.w3_fixture import Walker

            walker = Walker(question)
            for ref, row in walker.checklist["nodes"].items():
                if row["kind"] == "promise":
                    file, output = wanted[row["result"]]
                    observed = subprocess.check_output(["node", file], cwd=walker.product, text=True).strip()
                    walker.record(ref, walker.scenarios(ref), observed=observed, expected=output)
                    again = subprocess.check_output(["node", file], cwd=walker.product, text=True).strip()
                    walker.record(ref + "-again", walker.scenarios(ref), observed=again, expected=output,
                                  phase="recovery", modules=[file],
                                  tests=["test_board.cjs"] if file == "board.cjs" else [])
            return walker.save()
        raise AssertionError(kind)

    def drive():
        run = Run.reopen(project, lambda question: json.dumps(provider(question)),
                         lambda request: frontdoor.delivery(project, request))
        try:
            row = run.run()
            assert not row.failure, run.store.records("lead2_fault")
        finally:
            run.close()
        return frontdoor.state(project)["waitingFor"]

    first = drive()
    assert first["gate"] == "A"
    assert "Keep the count and add CSV" in first["ask"]["proposal"]
    frontdoor.relay_answer(project, first["request"], words=CORRECTION, replyId="correct")
    for gate, option in (("A", "confirm"), ("A", "review"), ("A", "approve"), ("B", "approve")):
        offer = drive()
        assert offer["gate"] == gate
        if pages and gate == "B":
            from seldon.shared import owner_card_views

            with frontdoor.opened(project, readonly=True) as store:
                ref = offer["request"]
                card = owner_card_views.offer(store, "board", ref, store.read(ref))
                shown.update((row["title"], row["text"]) for group in card.get("changes", {}).values()
                             for row in group if row.get("markdown"))
            if pages == "edited":
                assert not shown
                assert any("README.md" in n and "Line 1" in n for n in card["notices"])
                assert any("shift-board.md" in n and "private reference on line" in n for n in card["notices"])
            elif pages == "private":
                assert set(shown) == {"docs/design/README.md"}
                assert "Shift board" in shown["docs/design/README.md"]
                assert "shift-board.md" not in shown["docs/design/README.md"]
            else:
                assert "docs/design/README.md" in shown and any("CSV" in text for text in shown.values())
            monkeypatch.delenv("SELDON_SPEC_DOCS")
        frontdoor.relay_answer(project, offer["request"], replyId=offer["request"], selections=[
            {"groupId": "round", "optionId": option}])
    assert drive()["gate"] == "C"
    state = frontdoor.state(project)
    checks = list(state["releaseNotes"]["requiredPromises"].values())
    assert len(checks) == 2 and all(row["status"] == "passed" for row in checks)
    gap, = state["releaseNotes"]["gaps"]
    assert "missing tests" in gap and "modules" not in gap
    assert survey_count == 1
    assert gitwork.git(project, "rev-parse", "HEAD") == base
    assert gitwork.git(project, "status", "--porcelain") == "AM draft.txt"
    assert gitwork.git(project, "show", ":draft.txt") == "Staged by owner"
    assert (project / "draft.txt").read_text() == "Still editing"
    candidate = gitwork.git(project, "rev-parse", "seldon/wave-1")
    assert state["waitingFor"]["subject"]["candidate"] == candidate
    if shown:
        parent = gitwork.git(project, "rev-parse", f"{candidate}^")
        assert gitwork.git(project, "rev-parse", f"{parent}^") == base
        assert set(gitwork.git(project, "diff", "--name-only", base, parent).splitlines()) == shown.keys()
        assert gitwork.git(project, "show", "-s", "--format=%an <%ae>", parent) == "Fixture Owner <fixture@example.test>"
        base = parent
    assert gitwork.git(project, "rev-parse", f"{candidate}^") == base
    assert gitwork.git(project, "diff", "--name-only", base, candidate).splitlines() == ["PLAN.md", "export.cjs"]
    assert gitwork.git(project, "show", "-s", "--format=%s", candidate) == (
        "Export the displayed count as CSV and update the plan")
    assert (project / "AGENTS.md").read_bytes() == original_rule
    assert not (project / ".seldon").exists()


def cited_revision(tmp_path, monkeypatch):
    from contextlib import closing

    from test_journey import _align3_enter_expand, _align3_offer, _align3_reply

    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    project = tmp_path / "board"
    base = fixture(project)

    def blob(path, data):
        return path, "100644", gitwork.git(project, "hash-object", "-w", "--stdin", data=data)

    old, tagged, tip, private = gitwork.import_commits(project, base, [
        [blob("count.txt", b"12")], [blob("count.txt", b"14")],
        [blob("count.txt", b"17"), blob("src/tally.js", b"export const tally = 17;"),
         blob("sealed/example", b"excluded")], [blob("unrequested", b"other work")]])
    gitwork.git(project, "branch", "team/tally", tip)
    gitwork.git(project, "branch", "team/tally-next", private)
    gitwork.git(project, "-c", "user.name=Owner", "-c", "user.email=owner@example.test",
                "tag", "-a", "counts.1", "-m", "Previous counts", tagged)
    note = f"Compare team/tally with {old[:9]}."
    terms = 'Keep the "closing count checks" against the branch output.'
    builds = []

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-EXISTING-PROJECT":
            view = facts["Project inspection"]["Cited revisions"]["refs/tags/counts.1"]
            assert (Path(view["Read-only project directory"]) / "count.txt").read_bytes() == b"14"
            assert not list(Path(q["execution"]["inspectProject"]).rglob("tally.js"))
            return json.dumps(dict(macro_paths=["PLAN.md"], working=[], in_progress=[], decisions=[]))
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Keep the board", product_name="Board", size="small", size_reason="Two commands"))
        elif kind == "REVIEW":
            answer = dict(reason="Review counts", findings="Ready")
        elif kind == "WORK":
            builds.append(facts["Approved spec"])
            work = Path(q["execution"]["cwd"])
            (work / "docs/open.md").write_text("Launch board --today")
            (work / "docs/verify.cjs").write_text("check(17)")
            (work / "PLAN.md").write_text("See docs/open.md")
            answer = dict(outcome="done", outcomes=met(facts, "Opened board"))
        elif "Rejected draft addresses" in facts:
            assert "docs/verify.cjs" in render_question(q, "copilot")[0]
            assert "conflict" in q["prompt"].lower() and "result" in q["prompt"] and "promise" in q["prompt"]
            return json.dumps(dict(changes=[dict(field="promise", id="promise:2", value=None)], correction_note=""))
        elif "Proposed build order" not in facts:
            answer = dict(reason="Board then report", owner_staged=True,
                          story=[dict(ref=s, story=s, title=s, core_job=True, core_job_why=s)
                                 for s in ("Open", "Tally", "Report")],
                          build_order=[dict(outcome="Board", stories=["Open", "Tally"], demo="Open"),
                                       dict(outcome="Report", stories=["Report"], demo="Report")])
        else:
            assert kind == "LEAD2-SPEC"
            prompt = render_question(q)[0]
            root = Path(q["execution"]["inspectProject"])
            assert not (root / "src/tally.js").exists()
            assert "team/tally-next" in prompt and not list(root.rglob("unrequested"))
            views = facts["Project inspection"]["Cited revisions"]
            output = []
            for ref in ("refs/tags/counts.1", old[:9], "refs/heads/team/tally"):
                folder = Path(views[ref]["Read-only project directory"])
                assert folder.is_relative_to(root) and not (folder / ".git").exists()
                output.append((folder / "count.txt").read_text())
            assert output == ["14", "12", "17"]
            assert not (folder / "sealed/example").exists()
            assert not (folder / "src/tally.js").stat().st_mode & stat.S_IWUSR
            code = (folder / "src/tally.js").read_text()
            assert code == "export const tally = 17;" and code not in prompt
            assert note in prompt and terms in prompt
            if builds:
                candidate = gitwork.git(project, "rev-parse", "seldon/wave-1")
                index = root / f"tracked-{candidate}.json"
                assert index.name in prompt and "docs/open.md" in json.loads(index.read_text())
                guide = root / "docs/open.md"
                assert not guide.stat().st_mode & stat.S_IWUSR
                plan = facts["Existing project source documents (macro input)"]["PLAN.md"]
                assert Path(plan["read_only_file"]).read_bytes() == (root / "PLAN.md").read_bytes()
                story, = facts["Proposed build order"][0]["stories"]
                assert "docs/verify.cjs" in render_question(q, "copilot")[0]
                paths = facts["Project inspection"]["Current tracked paths"]
                assert set(paths) == set(gitwork.paths(project, candidate))
                script, = [root / path for path in paths if path.endswith("verify.cjs")]
                guide_check = dict(ref=story, action="Follow docs/open.md",
                                   result=guide.read_text() + " and " + script.read_text(), not_met_if="Fails")
                return json.dumps(dict(reason="Use the delivered command", story_edits=[
                    dict(ref=story, acceptance=[story])], promise=[guide_check, dict(guide_check, result="Skip")]))
            term = prompt.split('Keep the "')[1].split('"')[0]
            key, = facts["Owner notes"]
            tally = facts["Proposed build order"][0]["stories"][1]
            answer = dict(reason="Preserve the tally", story_edits=[
                dict(request=key, ref=tally, wave=2, acceptance=["count"])],
                promise=[dict(ref="count", action="Run tally",
                              result=f"{term} match {code.split()[-1].strip(';')} from src/tally.js",
                              not_met_if="Count differs")])
        return json.dumps(answer)

    def add(text):
        saved = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(project), words=text, now=True)))
        assert saved.structured_content["saved"]

    approve = ("round", "approve")
    with closing(Run(project, tmp_path / "work", "Retain counts.1", {}, provider, None,
                     existing_candidate=base)) as run:
        run.step()
        add(note)
        add(terms)
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        tally = next(r["id"] for r in _align3_offer(run)["ask"]["priorities"] if r["story"] == "Tally")
        assert _align3_reply(run, ("delivery-1", "show"), approve) == "L2-READY"
        add("Move Tally to wave 2 with its regression.")
        run.step()
        proposal = _align3_offer(run)["ask"]["proposal"]
        assert "closing count checks match 17 from src/tally.js" in proposal and "missing" not in proposal.lower()
        _align3_reply(run, approve)
    with closing(Run.reopen(project, provider, None)) as run:
        first, second = run.store.read(run.store.cursor().leadPlan)["build_order"]
        assert tally in second["stories"] and tally not in first["stories"]
        run.step()
        assert tally not in builds[0]["outcomes"]
    add("Check the opening guide shipped with the board.")
    with closing(Run.reopen(project, provider, None)) as run:
        run.step()
        assert "Launch board --today and check(17)" in _align3_offer(run)["ask"]["proposal"]
    assert gitwork.git(project, "rev-parse", "HEAD") == base and not (project / "src/tally.js").exists()
    assert not (project / "docs/open.md").exists()


def approved_output(tmp_path, monkeypatch, choice):
    from contextlib import closing

    from seldon.lead2.store import SpecStore
    from seldon.shared import owner_card_views as cards
    from test_journey import _align3_enter_expand, _align3_offer, _align3_reply

    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    project = tmp_path / "board"
    base = fixture(project)
    approved = "Track the compiled board in public/board.js"
    rule = "Packaging policy requires source-only releases"
    work, alignment = [], []

    class Builder:
        def invoke(self, q, started):
            return json.dumps(answer(q)), "board-session" if q["kind"] == "WORK" else None

    provider = Builder()

    def answer(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-EXISTING-PROJECT":
            return dict(macro_paths=["PLAN.md"], working=[], in_progress=[], decisions=[])
        if kind == "LEAD2-ALIGN":
            alignment.append(render_question(q)[0])
            return expansion() if expanding(q) else understanding(dict(
                reason="Agents use the board", product_name="Board", size="small", size_reason="One view"))
        if kind == "REVIEW":
            if "Conflicts" in facts:
                prior = facts["Settled rules"]
                decision = next(iter(prior)) if prior else "new"
                return dict(reason=rule, decisions={key: dict(decision=decision, check="", owner_try="")
                                                   for key in facts["Conflicts"]})
            return dict(reason="Review board", findings="Ready")
        if kind == "LEAD2-SPEC":
            if "Owner notes" not in facts:
                return dict(reason="Board", story=[dict(ref="open", story="Open board", core_job=True,
                            core_job_why="Read count")], build_order=[dict(outcome="Board", stories=["open"])])
            if work:
                assert rule in str(facts["Owner notes"])
                ref, = [line.split("]")[0][1:] for line in facts["Current proposal"].splitlines()
                        if line.startswith("[v")]
                return dict(reason="Change packaging", story_edits=[dict(ref=ref, result="Build from source")])
            story, = facts["Proposed build order"][0]["stories"]
            return dict(reason="Ship compiled output", promise=[dict(ref="asset", action="Open board",
                        result=approved, not_met_if="File absent")],
                        story_edits=[dict(ref=story, acceptance=["asset"])])
        assert kind == "WORK"
        work.append(render_question(q))
        reports = met(facts, "Read count")
        if len(work) == 1:
            row, = [r for r in reports if facts["Remaining outcomes"][r["id"]] == approved]
            row.update(status="blocked", conflicting_rule=rule, owner_need="Check packaging")
            if choice == "rule":
                note = dict(run=str(project), words="Describe the board colours too.", now=True)
                assert asyncio.run(frontdoor.server().call_tool("note", note)).structured_content["saved"]
            return dict(outcomes=reports, deviations=["Asset omitted"])
        assert list(facts["Remaining outcomes"].values()) == [approved]
        assert approved in facts["Owner's direction"] and rule in facts["Owner's direction"]
        assert q["execution"]["session"] == "board-session"
        assert "approved scope overrides" in work[-1][0] and approved in work[-1][0]
        if choice == "growing":
            # The same policy is now reported against the parent story too.
            return dict(outcome="blocked", outcomes=[
                dict(id=key, status="blocked", conflicting_rule="Only source may ship")
                for key in facts["Previous progress"]])
        folder = Path(q["execution"]["cwd"])
        (folder / ".gitignore").write_text("public/\n")
        file = folder / "public/board.js"
        file.parent.mkdir()
        file.write_text("show(15)")
        gitwork.git(folder, "add", "-f", "public/board.js")
        return dict(outcomes=reports, outcome="done")

    approve = ("round", "approve")
    with closing(Run(project, tmp_path / "work", "An agent reads the board.", {}, provider, None,
                     existing_candidate=base)) as run:
        run.step()
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_reply(run, approve) == "L2-READY"
        saved = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(project), words=approved, now=True)))
        assert saved.structured_content["saved"]
        run.step()
        assert approved in _align3_offer(run)["ask"]["proposal"]
        _align3_reply(run, approve)
        run.step()
    with closing(Run.reopen(project, provider, None)) as run:
        if not run.store.cursor().decision:
            run.step()
        ref = run.store.cursor().decision
        assert ref and len(work) == 1
        group, = frontdoor.state(project)["waitingFor"]["ask"]["groups"]
        assert [opt["id"] for opt in group["options"]] == ["scope", "rule", "other"]
        card = cards.offer(run.store, "board", ref, _align3_offer(run))
        text = cards.describe(cards.compact(card))
        assert card["gate"] == "Build blocker" and approved in text and rule in text
        assert "Other" in text and "Go to QA" not in text
        assert "independent agent" in alignment[0] and "usage guide" in alignment[0]
        prompt, instructions = work[0]
        assert "approved scope overrides" in prompt and "conflicting_rule" in prompt
        assert "Keep generated files out of Git." not in instructions
        before = SpecStore(run.store).snapshot()
        _align3_reply(run, ("round", "scope" if choice == "growing" else choice))
    with closing(Run.reopen(project, provider, None)) as run:
        run.step()
        if choice == "growing":
            assert run.step() == "L2-WALK"
            assert len(work) == 2 and not run.store.cursor().decision
            return
        if choice == "rule":
            offer = _align3_offer(run)
            assert offer["gate"] == "scope" and "Build from source" in offer["ask"]["proposal"]
            assert SpecStore(run.store).snapshot() == before and len(work) == 1
        else:
            candidate = run.store.cursor().candidate
            assert gitwork.git(project, "show", f"{candidate}:public/board.js") == "show(15)"
            assert gitwork.git(project, "rev-parse", "HEAD") == base
