"""Run the default QA path against an app with observable state changes."""

import asyncio
import json
from contextlib import closing
from pathlib import Path

from seldon.shared import frontdoor
from seldon.shared.decisions import Waiting
from seldon.shared.run import Run
from seldon.shared.store import Store


def lean_journey(tmp_path, monkeypatch, case):
    monkeypatch.delenv("SELDON_ON", raising=False)
    lean = case
    related = case.startswith("related")
    repair_case = related or case == "unrelated"
    product = tmp_path / "product"
    builds = []
    counts = {"Current count": ("board", "15"), "Export readiness": ("export", "ready")}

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
                    size="small", size_reason="Two outputs", idea_sentence=[1],
                    person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                    story=[dict(ref="board", story="Read the count", title="Board"),
                           dict(ref="export", story="Read the export status", title="Export")],
                    link=[dict(source="brief", targets=["board", "export"]),
                          dict(source="staff", targets=["board", "export"]),
                          dict(source="manager", targets=["board"])])
            elif kind == "LEAD2-SPEC":
                answer = plan(facts)
            elif kind == "REVIEW":
                answer = dict(reason="Review the two features.", findings="Two features are covered.")
            elif kind == "LEAD2-REQUIRED-PROOF":
                answer = dict(required=[ref for ref, row in facts["Promises"].items()
                                        if row["result"] == "Current count"])
            elif kind == "LEAD2-LEAN-CHECK":
                workspace = Path(execution["walk"])
                (ref, promise), = facts["Required promises"].items()
                assert promise["result"] == "Current count"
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
                answer = {ref: dict(reason="Read the current board with a verified fixture.", severity="Major")}
            elif kind == "LEAD2-LEAN-KIT":
                workspace = Path(execution["walk"])
                adapters = workspace / "checks/walk/lean-adapters"
                adapters.mkdir(parents=True, exist_ok=True)
                (adapters / "stale.cjs").write_text(
                    "const app = require('../../../stub-app.cjs');\n"
                    "module.exports = {...app, fixture: async () => ({record: 1, initial: 0, first: 1, second: 2})};\n",
                    encoding="utf-8")
                approved = next(iter(facts["Approved promises and decisions"]))
                (adapters / "repeat.cjs").write_text(
                    "const app = require('../../../direct-action.cjs');\n"
                    "module.exports = {...app, fixture: async () => ({record: 1})};\n", encoding="utf-8")
                (adapters / "blank.cjs").write_text(
                    "const app = require('../../../append-action.cjs');\n"
                    "module.exports = {...app, fixture: async () => ({record: 1})};\n", encoding="utf-8")
                answer = {item: dict(policy="unavailable", approved_id="", reason="No such app capability.",
                                     severity="Minor") for item in ("reload", "back")}
                answer["repeat"] = dict(policy="single-write", approved_id=approved,
                                        reason="A direct action should be recorded once.", severity="Major")
                answer["blank"] = dict(policy="reject", approved_id=approved,
                                       reason="Blank input should add no append-only event.", severity="Major")
                answer["stale"] = dict(policy="preserve-or-warn", approved_id=approved,
                                       reason="A stale edit loses the earlier save.", severity="Major")
            elif kind == "WORK":
                workspace = Path(execution["cwd"])
                if builds:
                    assert execution["session"] is None
                    assert facts["Repair records"]
                builds.append(workspace)
                (workspace / "export.txt").write_text("ready", encoding="utf-8")
                (workspace / "probe.txt").write_text("ready", encoding="utf-8")
                answer = dict(outcome="done", note="Board and export are ready.", acknowledged=True)
                (workspace / "board.txt").write_text("15", encoding="utf-8")
                (workspace / "stub-app.cjs").write_text(
                    "const assert = require('node:assert/strict');\n"
                    "let value = 0; const trace = [];\n"
                    "exports.open = async () => ({initial: value});\n"
                    "exports.read = async session => { trace.push(session.initial); return session.initial; };\n"
                    "exports.edit = async (session, next) => { session.next = next; };\n"
                    "exports.save = async session => {\n"
                    "  assert.deepEqual(trace, [0, 0]);\n"
                    + ("  if (session.initial !== value) return 'conflict';\n" if lean != "fault" else "")
                    + "  value = session.next; return 'saved';\n};\n"
                    "exports.persisted = async () => value;\n", encoding="utf-8")
                (workspace / "direct-action.cjs").write_text(
                    "let committed = 2; let pending;\n"
                    "exports.open = async () => ({});\n"
                    "exports.count = async () => committed;\n"
                    + ("exports.save = async () => { committed++; };\n" if lean == "bad-creation" else
                       "exports.save = () => pending ??= Promise.resolve().then(() => { committed++; });\n"),
                    encoding="utf-8")
                (workspace / "append-action.cjs").write_text(
                    "let committed = 2;\n"
                    "exports.open = async () => ({text: 'new'});\n"
                    "exports.count = async () => committed;\n"
                    "exports.edit = async (session, text) => { session.text = text; };\n"
                    "exports.read = async session => session.text;\n"
                    "exports.save = async session => {\n"
                    + ("  if (!session.text.trim()) return 'required';\n" if lean != "bad-creation" else "")
                    + "  committed++; return 'saved';\n};\n", encoding="utf-8")
                (workspace / "builder-test.cjs").write_text(
                    "require('node:assert/strict').equal(require('node:fs').readFileSync('board.txt','utf8'),'15');",
                    encoding="utf-8")
                answer.update(builder_test=dict(executable="node", arguments=["builder-test.cjs"]),
                              builder_test_files=["builder-test.cjs"],
                              shared_journeys=["Board"] if repair_case else [],
                              product_map=dict(entry_points=["Board"], role_accounts=[], starting_records=[]),
                              code_map=[dict(promise="unknown", modules=[], tests=[])])
                for name in ("reopen", "switch", "resume", "export-again"):
                    (workspace / (name + ".txt")).write_text("0", encoding="utf-8")
                if repair_case:
                    fixed = ("reopen", "switch", "resume", "export-again")[:len(builds)-1]
                    for name in fixed:
                        (workspace / (name + ".txt")).write_text("15", encoding="utf-8")
                return json.dumps(answer), f"builder-{len(builds)}"
            elif kind == "LEAD2-REPAIR-DIRECTION":
                assert facts["Owner's words"] == "Leave this for release notes."
                answer = dict(option="release-notes", reason="The owner wants the known issue disclosed.")
            elif kind == "LEAD2-HUNT":
                workspace = Path(execution["walk"])
                assert not (workspace / "builder-test.cjs").exists()
                assert not (workspace / "checks/kit").exists()
                assert "Accepted plan" not in facts and "Screenshots and artifacts" not in facts
                answer = dict(note="Explored the board.", probes=[],
                              questions=[dict(reason="Should the board retain the last filter?")])
                if repair_case and len(builds) <= (3 if related else 4):
                    name = ("reopen", "switch", "resume", "export-again")[len(builds)-1]
                    script = name + ".js"
                    (workspace / script).write_text(
                        "const fs = require('node:fs');\n"
                        f"const seen = fs.readFileSync('{name}.txt', 'utf8');\n"
                        "console.log(seen); process.exit(seen === '15' ? 0 : 1);\n", encoding="utf-8")
                    earlier = list(facts.get("Earlier findings", {}))
                    for key in earlier:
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
            else:
                raise AssertionError(kind)
            return json.dumps(answer), None

    def user(item):
        if item["gate"] in {"C", "Related findings"}:
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]])

    provider = Worker()
    with closing(Run(product, tmp_path / "workers", "Keep the count and export status visible.",
                     {}, provider, user)) as run:
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        state = frontdoor.state(product)
        offer = state["waitingFor"]
        if related:
            assert end.state == "L2-WALK" and offer["gate"] == "Related findings"
            assert len(builds) == 3
            assert [row["id"] for row in offer["ask"]["groups"][0]["options"]] == [
                "fix-now", "release-notes", "stop", "other"]
        elif case not in {"fault", "bad-creation"}:
            assert end.state == "C"
        else:
            assert end.state == "L2-WALK" and offer["gate"] == "Related findings"
        if offer["gate"] == "Related findings":
            def take_notes(item):
                if item["gate"] == "C":
                    raise Waiting()
                if case == "related-other":
                    return dict(request=item["request"], replyId="prose-notes", words="Leave this for release notes.")
                return dict(request=item["request"], replyId="include-notes",
                            selections=[dict(groupId="round", optionId="release-notes")])
            with closing(Run.reopen(product, provider, take_notes)) as resumed:
                assert resumed.run().state == "C"
        state = frontdoor.state(product)
        notes = state["releaseNotes"]
        required, = notes["requiredPromises"].values()
        assert required["status"] == ("unexercised" if case == "unreachable" else "proven")
        assert required["setupVerified"] == (case != "unreachable")
        assert notes["runnerKit"]["stale"]["status"] == ("failed" if case == "fault" else "proven")
        assert notes["runnerKit"]["repeat"]["status"] == ("failed" if case == "bad-creation" else "proven")
        assert notes["runnerKit"]["blank"]["status"] == ("failed" if case == "bad-creation" else "proven")
        assert notes["builderTest"]["status"] == "proven"
        assert notes["builderTest"]["candidate"] == state["releaseNotes"]["candidate"]
        assert notes["recommendAccept"] == (case in {"good", "unrelated"})
        assert "Should the board retain the last filter?" in state["waitingFor"]["ask"]["proposal"]
        if related:
            assert "Count is lost on resume." in state["waitingFor"]["ask"]["proposal"]
            assert len(builds) == 3

        if case == "unrelated":
            assert len(builds) == 5
            assert [row["outcome"] for _, _, row in run.store.records("lead2_hunt_replay")
                    if row["candidate"] == state["releaseNotes"]["candidate"]] == ["passed"] * 5
