"""A real WORK command with a local Python stub. No CLI, account, or network required."""

import json
import os
import re
import sys
from contextlib import closing
from pathlib import Path

SECTION = "## Second pass\nUse the recorded reading.\n"
GUIDE = "# Reader\n" + "Old reading.\n" * 15400 + SECTION + "## Later\nFuture reading."
ROWS = [f"row{i}" for i in range(84)]
LIMIT = "Keep the meter offline. Use only the local reader."


def history(i):
    return "Preserve this row. " * 790 + f"Exact reading {i}"


def worker():
    def send(kind, **data):
        print(json.dumps(dict(type=kind, data=data)), flush=True)

    turn = int(sys.argv[1])
    resume = "--resume" in sys.argv
    session = sys.argv[sys.argv.index("--resume" if resume else "--session-id") + 1]
    assert Path(sys.argv[sys.argv.index("-C") + 1]) == Path.cwd()
    send("session.resume" if resume else "session.start", sessionId=session)
    raw = sys.stdin.buffer.read()
    if len(raw) >= 40000:
        # No generation or tools, no answer. The native adapter saves stdout and a cleanup receipt.
        send("session.error", message=sys.argv[2])
        sys.exit(1)
    send("model.call_start", model="stub")
    prompt = raw.decode().replace("\r\n", "\n")
    location = re.search(r"SELDON_EVIDENCE_DIR/\S*assignment.json", prompt.splitlines()[0])[0]
    directory = Path(location.replace("SELDON_EVIDENCE_DIR", os.environ["SELDON_EVIDENCE_DIR"])).resolve().parent
    assert str(directory) in prompt and all(not f.stat().st_mode & 0o222 for f in directory.iterdir())

    def load(name):
        return json.loads((directory / name).read_bytes())

    assignment = load("assignment.json")
    due = assignment["Remaining outcomes"]
    reports = [dict(id=k, status="met", evidence="Read rows.json") for k in due]
    if turn == 1:
        values = {"row0": "Exact reading 0"}
        (Path.cwd() / "TRY.md").write_text(GUIDE)
        next(r for r in reports if due[r["id"]] == "row1").update(status="blocked", owner_need="Real meter")
    else:
        assert SECTION in prompt and "Old reading." not in prompt and "Future reading." not in prompt
        assert LIMIT in prompt and "meter" in assignment["Verification on hold"]
        assert "meter" in prompt.partition("Verification on hold")[2]
        assert ("Continue." in prompt.splitlines()) == (turn >= 4)
        handle = re.search(r"^(d\d+) Keep rule 63\?.* \d{4}-\d\d-\d\d$", prompt, re.M)[1]
        assert history(63) not in prompt
        del prompt, raw
        assert len(load("references.json")) >= 170 and len(load("tests.json")) == len(ROWS)
        assert len(load("spec.json")["outcomes"]) >= 86
        assert (directory / load("last-demo.json")["guide"]).read_text() == GUIDE
        receipt = load("decisions.json")[handle]
        assert history(63) in receipt
        values = {k: "Exact reading " + k[3:] for k in ROWS if k != "row63"}
        if turn == 3:
            next(r for r in reports if due[r["id"]] == "row63").update(status="not_yet", advanced=True)
        elif turn == 4:
            send("session.error", message="Interrupted after starting work")
            sys.exit(1)
        else:
            assert set(due.values()) == {"row63"} and "row63" not in json.loads(Path("rows.json").read_bytes())
            values["row63"] = receipt.rpartition("row. ")[2]
    Path("rows.json").write_text(json.dumps(values))
    send("assistant.message", content=json.dumps(dict(outcome="done", outcomes=reports,
         launch_recipe="Read rows.json", fresh_copy_guide="TRY.md#second-pass")))


if __name__ == "__main__":
    worker()
    sys.exit(0)


def journey(tmp_path, message, restart):
    from seldon.shared import gitwork, owner_cards, providers
    from seldon.shared.run import Run
    from shared.align_fixture import expanding, expansion, understanding
    from shared.w3_fixture import Walker

    project = tmp_path / "reader"
    roles = providers.roles()
    roles["build"].update(provider="copilot", model="fusion:balance")
    setup = dict(providers=roles, scriptedUser=True)
    native = providers.Provider(tmp_path / "calls", setup)
    calls = []

    def answer(q):
        kind = q["kind"]
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(q) else understanding(dict(
                reason="Keep readings.", product_name="Reader", size="medium", size_reason="Two stages",
                questions=[dict(id=f"q-{i}", question=f"Keep rule {i}?", recommended="Yes",
                                recommended_means=history(i), alternative="No", alternative_means="Discard")
                           for i in range(81)]))
        if kind == "LEAD2-STACK":
            return dict(reason="Local data", stack=[dict(ref="files", decision="Text", reason="Portable", words="Read")])
        if kind == "LEAD2-SPEC":
            return dict(reason="Read the first rows before the rest.",
                        story=[dict(ref=k, title=k, story=k, core_job=True, core_job_why="Read",
                                    nice=False, nice_why="") for k in ("First", "Rest")],
                        promise=[dict(ref=k, action=k, result=k, not_met_if="Wrong reading") for k in ROWS],
                        walk=[dict(ref="read-"+k, scenario=k, interruption="Reopen") for k in ROWS],
                        link=[dict(source="brief", targets=["First", "Rest"]),
                              dict(source="First", targets=ROWS[:2]), dict(source="Rest", targets=ROWS[2:]),
                              *(dict(source=k, targets=["read-"+k]) for k in ROWS)],
                        access=[dict(id="meter", need="Real meter", supplier="Owner", promises=["row1"], deferred=False)],
                        build_order=[dict(outcome=k, stories=[k], demo=k, access=["meter"] if k == "First" else [])
                                     for k in ("First", "Rest")])
        if kind == "REVIEW":
            return dict(reason="Two reads", findings="Every row checked.")
        if kind == "LEAD2-ACCESS-CHANGE":
            return dict(reason="Meter not provided.", remaining="", decision="new")
        assert kind == "LEAD2-W3"
        walker = Walker(q)
        expected = ["Exact reading " + n["scenario"][3:] for n in walker.nodes.values()]
        for phase in ("ordinary", "recovery"):
            values = json.loads((walker.product / "rows.json").read_bytes())
            walker.record(phase, list(walker.nodes), phase=phase, expected=expected,
                          observed=[values[n["scenario"]] for n in walker.nodes.values()])
        return walker.save()

    def owner(item):
        gate = item["gate"]
        if gate == "Walk decision":
            ref, = [ref for ref, _, row in run.store.records("decision_request") if row["gate"] == "Enable verification"]
            owner_cards.submit(run.store, ref, LIMIT, "skip", [dict(groupId="round", optionId="field")], None, ValueError)
        return dict(request=item["request"], replyId=item["request"], selections=[
            dict(groupId=g["id"], optionId="show" if g["id"].startswith("delivery-") else
                 {"Walk decision": "continue", "C": "approve"}.get(gate, g["default"]))
            for g in item["ask"]["groups"] if gate != "A" or g["id"] == "round" or g["id"].startswith("q-")])

    class Script:
        def invoke(self, q, started):
            if q["kind"] != "WORK":
                return json.dumps(answer(q)), None
            turn = len(calls) + 1
            assert turn <= 5
            setup["copilotCommand"] = [sys.executable, __file__, str(turn)]
            if turn == 2:
                setup["copilotCommand"].append(message)
                q = dict(q, renderContext=dict(lead2=True, flatAnswer=True))  # Previous release sent every fact.

            def capture(folder):
                started(folder)
                calls.append(folder)

            return native.invoke(q, capture)

    def command(n):
        return json.loads((calls[n-1] / "invocation.json").read_bytes())["command"]

    def flag(n, key):
        argv = command(n)
        return argv[argv.index(key)+1]

    with closing(Run(project, tmp_path / "work", "Read rows. Demo both.", setup, Script(), owner)) as run:
        assert run.run().failure and len(calls) == 2, run.store.records("lead2_fault")
        failure, = run.store.records("provider_failure")
        assert failure[2]["cleanupVerified"] and failure[2]["session"] == flag(1, "--session-id") == flag(2, "--resume")
        assert not any(row["attempt"] == failure[2]["attempt"] for _, _, row in run.store.records("provider_reply"))
        assert b"session.error" in (calls[1] / "stdout.bin").read_bytes()
        assert b"model.call_start" not in (calls[1] / "stdout.bin").read_bytes()
    with closing(Run.reopen(project, Script(), owner)) as run:
        end = run.run()
        if restart:
            assert "--resume" not in command(3)
            session = flag(3, "--session-id")
            assert session != flag(2, "--resume")
        else:
            assert "--session-id" not in command(3)
            session = flag(2, "--resume")
            assert flag(3, "--resume") == session
        assert end.failure and len(calls) == 4, run.store.records("lead2_fault")
    with closing(Run.reopen(project, Script(), owner)) as run:
        end = run.run()
        assert end.state == "SCRIPTED_C", (end.state, run.store.records("lead2_fault"))
        assert flag(4, "--resume") == flag(5, "--resume") == session
        assert len({flag(i, "-C") for i in range(1, 6)}) == 1
        before, after = [json.loads((folder / "question.json").read_bytes()) for folder in calls[1:3]]
        assert before["execution"]["mission"] == after["execution"]["mission"]
        assert before["facts"]["Verification on hold"] == after["facts"]["Verification on hold"]
        sizes = [(folder / "prompt.txt").stat().st_size for folder in calls]
        print("WORK bytes", sizes)
        assert sizes[1] > 1_400_000 and max(sizes[2:]) < 40_000
        assert json.loads(gitwork.git(project, "show", f"{end.candidate}:rows.json"))["row63"] == "Exact reading 63"
