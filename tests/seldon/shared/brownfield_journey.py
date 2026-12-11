"""Fixture-only acceptance of the existing-project path through real Git and QA."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from seldon.lead2.pages import status_page
from seldon.shared import frontdoor, gitwork
from seldon.shared.decisions import Waiting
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
    for name, content in {**DOCS, "board.cjs": BOARD, "test_board.cjs": CHECK}.items():
        (project / name).write_bytes(content.encode())
    gitwork.git(project, "init", "--quiet")
    gitwork.git(project, "add", "-A")
    gitwork.git(project, "-c", "user.name=Fixture Owner", "-c", "user.email=fixture@example.test",
                "commit", "--quiet", "-m", "Existing shift board")
    return gitwork.git(project, "rev-parse", "HEAD")


def journey(tmp_path, monkeypatch):
    project = tmp_path / "fixture"
    base = fixture(project)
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
                assert facts["Existing project source documents (macro input)"][name]["content"] == content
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
            return dict(reason="Extend the existing command set", build_order=[
                dict(outcome="Keep count and add export", stories=["s1"])],
                promise=[dict(ref=f"command-{i}", action=f"Run {file}", result=label, not_met_if="Wrong CLI output")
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
            assert workspace == project and (workspace / "AGENTS.md").read_bytes() == original_rule
            prompt = render_question(question)[0]
            assert "AGENTS.md" in prompt and "update the project's plan documents" in prompt
            assert (workspace / "PLAN.md").read_bytes() == DOCS["PLAN.md"].encode()
            subprocess.run(["node", "test_board.cjs"], cwd=workspace, check=True)
            (workspace / "export.cjs").write_text("console.log('count\\n15');\n", encoding="utf-8")
            with (workspace / "PLAN.md").open("a", encoding="utf-8") as plan:
                plan.write("\nDelivered CSV export.\n")
            return dict(outcome="done", note="CSV delivered and project plan updated.")
        if kind == "LEAD2-LEAN-CHECK":
            suite = Path(execution["walk"]) / "checks/walk"
            suite.mkdir(parents=True, exist_ok=True)
            answer = {}
            for ref, row in facts["Required promises"].items():
                file, output = wanted[row["result"]]
                (suite / row["file"]).write_text(
                    "const { execFileSync } = require('node:child_process');\n"
                    "const check = require('../kit/checker-assert.cjs');\n"
                    "module.exports = async () => {\n"
                    "  await check('setup', () => require('node:fs').accessSync('test_board.cjs'));\n"
                    "  await check('result', () => require('node:assert/strict').equal("
                    f"execFileSync(process.execPath, [{json.dumps(file)}], {{encoding:'utf8'}}).trim(),"
                    f" {json.dumps(output)}));\n}};\n", encoding="utf-8")
                answer[ref] = dict(reason="Exercise the actual CLI.", severity="Critical", scenario_ids=list(row["scenarios"]))
            return answer
        if kind == "LEAD2-HUNT":
            return dict(note="Checked the command-line entry points.", probes=[], questions=[])
        raise AssertionError(kind)

    def owner(item):
        reply = frontdoor.read_answer(side / "answer.json")
        if reply and reply["request"] == item["request"]:
            return reply
        raise Waiting()

    def drive():
        run = Run.reopen(project, lambda question: json.dumps(provider(question)), owner)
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
        frontdoor.relay_answer(project, offer["request"], replyId=offer["request"], selections=[
            {"groupId": "round", "optionId": option}])
    assert drive()["gate"] == "C"
    state = frontdoor.state(project)
    checks = list(state["releaseNotes"]["requiredPromises"].values())
    assert len(checks) == 2 and all(row["status"] == "passed" for row in checks)
    assert survey_count == 1
    candidate = gitwork.git(project, "rev-parse", "HEAD")
    assert gitwork.git(project, "rev-parse", f"{candidate}^") == base
    assert gitwork.git(project, "diff", "--name-only", base, candidate).splitlines() == ["PLAN.md", "export.cjs"]
    assert gitwork.git(project, "show", "-s", "--format=%B", candidate) == "Seldon candidate"
    assert (project / "AGENTS.md").read_bytes() == original_rule
    assert not (project / ".seldon").exists()
