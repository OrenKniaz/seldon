"""A merged foundation or stale green receipt must never release a consumer, even across reconnect."""

import json
import asyncio
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Barrier, Event, Thread

from seldon.shared import desktop, frontdoor, gitwork
from seldon.shared.providers import ProviderFailure
from seldon.shared.run import Run
from shared.align_fixture import expanding, expansion, understanding, met
from shared.w3_fixture import Walker


def interrupt(product):
    # Real lease and process loss. A later sibling has finished. Only the first WORK needs reissuing.
    script = """
import sys, threading, json
from pathlib import Path
from seldon.shared.run import Run
def worker(q):
    if q["facts"]["Mission"]["bead"] == "Board":
        print("Board", flush=True)
        threading.Event().wait()
    root = Path(q["execution"]["cwd"])
    (root / "Export.txt").write_text("ready")
    flag = str(Path(sys.argv[1]).parent / "resumed")
    (root / "Export.py").write_text("from pathlib import Path\\nimport time\\n"
        f"for _ in range(400):\\n    if Path({flag!r}).exists(): break\\n    time.sleep(.05)\\n"
        "assert Path('Export.txt').read_text()=='ready'")

    return json.dumps(dict(outcome="done", check_file="Export.py", outcomes=[dict(id=k, status="met", evidence="read ready")
                      for k in q["facts"]["Remaining outcomes"]]))
Run.reopen(sys.argv[1], worker, None).run()
"""
    with subprocess.Popen([sys._base_executable, "-c", script, str(product)], stdout=subprocess.PIPE,
                          text=True, env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))) as child:
        try:
            assert child.stdout.readline().strip() == "Board"
            deadline = time.monotonic() + 20
            while not frontdoor.state(product)["build"].get("beads", {}).get("Export"):
                assert child.poll() is None and time.monotonic() < deadline
                time.sleep(.05)
            assert frontdoor.state(product)["build"]["beads"]["Export"]["status"] == "merged-checks-pending"
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
    assert frontdoor.state(product)["controllerLost"]
    (product.parent / "resumed").touch()


def journey(tmp_path, monkeypatch, case, width=2):
    n = {"baseline": 0, "one": 1, "three": 3}.get(case, width)
    decisive = case in ("baseline", "one", "combined")
    data = tmp_path / "input.txt"
    if decisive:
        data.write_text("count")
    steer = case in ("correct", "reject", "late")
    expected = {"Board": "15", "Export": "ready", "Receipt": "printed"}
    scopes = []
    corrected = "Use CSV instead of JSON. Keep the other edit."
    change = "Change the board to JSON and mark receipts paid."
    request_sent = Event()

    def note():
        app = frontdoor.server()
        result = asyncio.run(app.call_tool("note", dict(run=str(product), words=change, now=True)))
        assert not result.is_error
        request_sent.set()

    def during_check():
        deadline = time.monotonic() + 25
        while not (tmp_path / "checking").exists():
            if time.monotonic() >= deadline:
                return
            time.sleep(.05)
        assert frontdoor.state(product)["build"]["beads"]["Board"]["status"] == "merged-checks-pending"
        note()
        (tmp_path / "release").touch()

    if n:
        monkeypatch.setenv("SELDON_CONCURRENT", str(n))
    else:
        monkeypatch.delenv("SELDON_CONCURRENT", raising=False)
    monkeypatch.setenv("SELDON_OFF", "other, concurrent" if case == "off" else "")
    if case == "helper":
        monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    overlap, started = Barrier(min(n, 2) if decisive and n else max(n, 1), timeout=15), Event()
    calls, walks = [], []
    labels = {"Board": "15", "Export": "ready", "Receipt": "printed"}
    if case == "three":
        labels["Clock"] = "12:30"
    serial = case in {"cycle", "unknown", "off", "baseline"}
    conflict = case == "conflict"

    def invoke(q):
        facts, kind = q["facts"], q["kind"]
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(q) else understanding(dict(
                reason="Report the count", product_name="Desk", size="small", size_reason="Small files",
                story=[dict(ref=k, story="Read " + k, title=k) for k in labels],
                link=[dict(source="brief", targets=list(labels))]))
        if kind == "LEAD2-SPEC" and "Build in progress" in facts:
            rows = {json.loads(row.split("] ", 1)[1])["action"]: row[1:].split("]")[0]
                    for row in facts["Current proposal"].splitlines() if row.startswith("[v")}
            if corrected in facts["Owner notes"].values():
                assert "paid" in facts["Current proposal"] and "JSON" in facts["Current proposal"]
                edits = [dict(ref=rows["Open Board"], result="CSV")]
            else:
                assert change in facts["Owner notes"].values()
                edits = [dict(ref=rows["Open Board"], result="JSON"),
                         dict(ref=rows["Open Receipt"], result="paid")]
            return dict(reason="Revise only the named formats", story_edits=edits, build_action="build")
        if kind == "LEAD2-SPEC":
            stories = {json.loads(row.split("] ", 1)[1])["title"]: row[1:].split("]")[0]
                       for row in facts["Current proposal"].splitlines() if row.startswith("[s")}
            beads = [dict(id=k, outcomes=[stories[k], "$value" + k], area=k + ".txt", after=[]) for k in labels]
            beads[2]["after"] = ["Board", "Export"] if conflict else ["Board"]
            if case in ("cycle", "unknown"):
                beads[0]["after"] = ["Receipt" if case == "cycle" else "Ghost"]
            links = [link for k in labels for link in (
                dict(source=stories[k], targets=["value" + k]),
                dict(source="value" + k, targets=["read" + k]))]
            if case == "contract":
                for row in beads[:2]:
                    row["contracts"] = ["record-format"]
            if case == "three":
                links.append(dict(source=stories["Clock"], targets=["valueBoard"]))
            return dict(reason="One delivery", **({"beads": beads} if n else {}), link=links,
                        promise=[dict(ref="value" + k, action="Open " + k, result=v, not_met_if="Wrong reading")
                                 for k, v in labels.items()],
                        walk=[dict(ref="read" + k, scenario="Read " + k, interruption="Reopen") for k in labels])
        if kind == "LEAD2-SCOPE-DIRECTION":
            assert facts["Owner's words"] == corrected
            return dict(option="revise", reason="Narrow correction before approval")
        if kind == "REVIEW":
            return dict(reason="All covered", findings="Ready")
        if kind == "LEAD2-W3":
            walker = Walker(q)
            walks.append(walker.product)
            for k, v in (expected if steer else labels).items():
                file = "both.txt" if conflict and k != "Receipt" else k + ".txt"
                assert v in (walker.product / file).read_text().splitlines()
            if decisive:
                assert (walker.product / "encoding.txt").read_text() == "decimal"
                # Reading the product files alone misses missing dependencies and lost read-only inputs.
                env = desktop.environment(q["execution"]["runtimeEnvironment"])
                assert walker.checklist["Local runner"]["startRecipe"] == "python show.py"
                value = subprocess.check_output([sys.executable, "-I", "show.py"], cwd=walker.product, env=env)
                assert value.strip() == b"count 15 decimal printed"
                assert list((tmp_path / "work" / "runtimes").iterdir()) == [Path(env["SELDON_RUNTIME_DIR"])]
            for phase in ("ordinary", "recovery"):
                walker.record(phase, list(walker.nodes), observed="all readings", expected="all readings", phase=phase)
            return walker.save()
        assert kind == "WORK"
        root = Path(q["execution"]["cwd"])
        # A sibling can integrate while this worker waits. Its file must describe this checkout alone.
        file = Path(q["execution"]["evidence"]).with_name("context") / "assignment.json"
        assignment = json.loads(file.read_bytes())
        assert assignment["candidate"] == gitwork.git(root, "rev-parse", "HEAD")
        due = assignment["Remaining outcomes"]
        assert due == facts["Remaining outcomes"]
        names = [k for k in labels if "Read " + k in due.values()]
        key = names[0]
        turn = 1 + sum(ks == names for ks, _, _ in calls)
        calls.append((names, root, assignment["candidate"]))
        if serial:
            assert len(due) == 6 and len(calls) == 1
            if case in ("cycle", "unknown"):
                coaching = facts["Bead feedback"]
                assert ("Ghost" if case == "unknown" else "Receipt") in coaching and "after" in coaching
        elif conflict and (root / "both.txt").exists() and "<<<<<<<" in (root / "both.txt").read_text():
            assert {"15", "ready"} <= set((root / "both.txt").read_text().splitlines())
            (root / "both.txt").write_text("15\nready\n")
            gitwork.git(root, "add", "both.txt")
            return dict(outcome="done", check_file=key + ".py", outcomes=met(facts, "Read both lines"))
        else:
            k, = names
            assert len(due) == 2 and "Read " + k in due.values()
            if k == "Receipt":
                assert (root / ("both.txt" if conflict else "Board.txt")).read_text() == (
                    "15\nready\n" if conflict else expected["Board"])
                if steer:
                    assert scopes and expected[k] in due.values()
                assert frontdoor.state(product)["build"]["beads"]["Board"]["status"] == "checked"
                started.set()
            elif case == "loss":
                assert k == "Board" and (root / "Export.txt").read_text() == "ready"
            elif case == "contract":
                if k == "Export":
                    assert (root / "Board.txt").read_text() == "15"
            elif turn == 1:
                assert k + ".txt" in str(facts["Mission"])
                overlap.wait()
                if k == "Export" and not conflict and not steer and n > 1 and case != "stalled":
                    assert started.wait(20), "Receipt waited for unrelated Export"
                    if case == "death":
                        (root / "partial.txt").write_text("unfinished")
                        raise ProviderFailure("Export worker exited 17", False, True)
                if k == "Board" and steer and case != "late":
                    note()
                if k == "Board" and decisive:
                    (root / "Board.txt").write_text("foundation")
                    return dict(outcome="blocked", outcomes=[dict(id=k, status="not_yet", advanced=True,
                                progress="Foundation only") for k in due])
            elif case == "death":
                assert not (root / "partial.txt").exists() and (root / "Receipt.txt").read_text() == "printed"
                for ref in due:
                    old = facts["Previous progress"][ref]
                    assert old["status"] == "not_yet" and "exited 17" in old["progress"]
            elif case in ("missing", "repairs", "stalled"):
                assert not started.is_set() and facts["Integration repair"]
                if case != "missing":
                    assert k == "Board" and turn <= 3
                    reason = facts["Integration repair"]["reason"]
                    assert f"ValueError: bad reading {turn - 1}" in reason and "./Board.py" in reason
            elif steer:
                assert k == "Board" and turn == 2 and expected[k] in due.values()
            elif facts.get("Integration repair"):
                assert case == "combined" and k == "Board" and turn == 3
                (root / "encoding.txt").write_text("decimal")
                assert "Board" in str(facts["Integration repair"]) and "Export" in str(facts["Integration repair"])
            else:
                assert decisive and turn == 2 and not started.is_set()
        for k in names:
            file = "both.txt" if conflict and k != "Receipt" else k + ".txt"
            value = expected[k] if steer else labels[k]
            (root / file).write_text(value)
            script = f"from pathlib import Path\nassert {value!r} in Path({file!r}).read_text().splitlines()\n"
            if decisive and k == "Board":
                script += """import os
if Path('encoding.txt').exists():
    assert Path('encoding.txt').read_text() == 'decimal'
if os.getenv('SELDON_PREPARED_DIR'):
    runtime = Path(os.environ['SELDON_RUNTIME_DIR'])
    runtime.mkdir(parents=True)
    (runtime / 'format').write_text(Path('format.lock').read_text())
"""
                (root / "show.py").write_text("""import json, os
from pathlib import Path
manifest = json.loads((Path(os.environ['SELDON_PREPARED_DIR']) / 'manifest.json').read_text())
runtime = Path(os.environ['SELDON_RUNTIME_DIR'])
assert str(runtime) == manifest['runtime'] and runtime.name == manifest['hash']
assert Path('format.lock').read_text() == (runtime / 'format').read_text()
print(Path(manifest['readOnlyData'][0]).read_text(), Path('Board.txt').read_text(),
      (runtime / 'format').read_text(), Path('Receipt.txt').read_text())
""")
            if decisive and k == "Export":
                (root / "format.lock").write_text("decimal")
                (root / "encoding.txt").write_text("decimal" if (root / "Board.txt").exists() else "hex")
            if case == "late" and k == "Board" and turn == 1:
                script += (f"import time\nbase = Path({str(tmp_path)!r})\n(base/'checking').touch()\n"
                           "for _ in range(300):\n    if (base/'release').exists(): break\n    time.sleep(.05)\n")
            if k == "Board" and (case == "stalled" or case == "repairs" and turn < 3):
                script += f"raise ValueError('bad reading {turn}')\n"
            (root / (k + ".py")).write_text(script)
        check = "" if case == "missing" and key == "Board" and turn == 1 else key + ".py"
        if case == "helper" and key == "Board":
            # Top-level standalone scripts miss a sibling import lost only on integrated replay.
            (root / "Board.py").rename(root / "checks" / "reading.py")
            check = "checks/read board.py"
            (root / check).write_text("import reading, site, sys\n"
                                      f"assert {str(tmp_path)!r} not in sys.path\n"
                                      "assert site.getusersitepackages() not in sys.path\n")
            argv = [arg.replace("<file>", check) for arg in facts["Replay argv"][".py"]]
            subprocess.check_call(argv, cwd=root)
        answer = dict(outcome="done", outcomes=met(facts, "Read the file"))
        if case == "stalled" and key == "Board" and turn > 1:
            # A partial edit can reset the attempt count even while the same check keeps failing.
            return dict(outcome="blocked", outcomes=[dict(id=k, status="not_yet", advanced=True,
                        progress="Changed the reader") for k in due])
        if decisive and "Board" in names:
            answer.update(launch_recipe="python show.py", data_paths=[str(data)])
        if not serial:
            answer["check_file"] = check
        if decisive:
            settings = {}
            if case == "baseline":
                runtime = subprocess.check_output(facts["Runtime"]["refresh"], cwd=root, text=True).strip()
                settings.update(SELDON_RUNTIME_DIR=runtime, SELDON_PREPARED_DIR=q["execution"]["prepared"])
            env = desktop.environment(settings)
            for name in names:
                subprocess.check_call([sys.executable, "-I", name + ".py"], cwd=root, env=env)
        return answer

    def user(item):
        if item["gate"] == "scope":
            assert steer and request_sent.is_set()
            scopes.append(item)
            assert "paid" in item["ask"]["proposal"]
            if len(scopes) == 1:
                assert "JSON" in item["ask"]["proposal"]
                return dict(request=item["request"], replyId="narrow", words=corrected)
            assert len(scopes) == 2 and "CSV" in item["ask"]["proposal"]
            if case != "reject":
                expected.update(Board="CSV", Receipt="paid")
            return dict(request=item["request"], replyId="decision", selections=[
                dict(groupId="round", optionId="revise" if case == "reject" else "approve")])

        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=g["id"], optionId=g["default"]) for g in item["ask"]["groups"]
            if item["gate"] != "A" or g["id"] == "round"])

    product = tmp_path / "desk"

    def provider(q):
        return json.dumps(invoke(q))

    run = Run(product, tmp_path / "work", "Read the board and export.", {}, provider, user)
    if steer:
        if case == "late":
            Thread(target=during_check, daemon=True).start()
        with closing(run):
            while len(scopes) < 1:
                run.step()
            assert not started.is_set()
        run = Run.reopen(product, provider, user)
    if case == "loss":
        with closing(run):
            while run.store.cursor().state != "L2-READY":
                run.step()
        interrupt(product)
        run = Run.reopen(product, provider, user)
    with closing(run):
        while run.store.cursor().state != "C":
            run.step()
            if case == "stalled" and calls and run.store.cursor().decision:
                state = frontdoor.state(product)
                assert state["waitingFor"]["gate"] == "Build blocker"
                assert sum(names == ["Board"] for names, _, _ in calls) == 3
                assert state["build"]["beads"]["Export"]["status"] == "checked"
                return
        assert case != "stalled"
        assert len(walks) == 1
        assert all(row["status"] == "met" for row in run.store.read(run.store.cursor().leadReturn)["outcomes"].values())
        if not serial:
            proof = frontdoor.state(product)["build"]["beads"]
            assert all(proof[k]["status"] == "independently-verified" for k in labels), proof
        if steer:
            assert len(scopes) == 2
            assert sum(names == ["Board"] for names, _, _ in calls) == (1 if case == "reject" else 2)
            assert sum(names == ["Export"] for names, _, _ in calls) == 1
        elif case == "loss":
            assert [names for names, _, _ in calls] == [["Board"], ["Receipt"]]
            assert sum(row["integrated"] == "Export" for _, _, row in run.store.records("lead2_bead_merge")) == 1
        elif serial:
            assert len(calls) == 1
        else:
            assert len(calls) == len(labels) + {"one": 1, "combined": 2, "missing": 1, "repairs": 2,
                                                "conflict": 1, "death": 1}.get(case, 0)
            if case == "repairs":
                # Export waits for Receipt, so the second Board repair must run beside it.
                assert [names for names, _, _ in calls[2:]] == [["Board"], ["Board"], ["Receipt"]]
            if case == "contract":
                return
            initial = calls[:overlap.parties]
            assert len({root for _, root, _ in initial}) == len(initial) and len({base for _, _, base in initial}) == 1
