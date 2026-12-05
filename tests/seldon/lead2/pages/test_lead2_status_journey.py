"""Fresh Lead chat-to-browser journey through the actual kickoff URL and run database."""

import asyncio
import io
import json
import os
import subprocess
import sys
import zipfile
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import pytest

from seldon.shared import frontdoor, providers
from seldon.lead2.store import SpecStore
from seldon.lead2.pages import status_page
from seldon.shared.run import Run
from seldon.shared.store import Store

pytestmark = pytest.mark.fast


@pytest.fixture
def status_process(tmp_path, monkeypatch):
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "home"))
    root = Path(frontdoor.__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    children = []

    def launch(registry):
        # Run the interpreter directly so the fixture owns the listening PID even on Windows.
        child = subprocess.Popen([sys._base_executable, "-m", "seldon.lead2.pages.status_server", str(registry)],
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        children.append(child)
        return child

    def stop():
        child = children[-1]
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)

    monkeypatch.setattr(status_page, "_launch", launch)
    yield stop
    if children:
        stop()


def test_status_page_before_any_walk(tmp_path, monkeypatch, status_process):
    """The kickoff URL can show a new run and a state introduced by a newer writer."""
    monkeypatch.setenv("SELDON_MODE", "lead2")
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    product = tmp_path / "product"
    app = frontdoor.server(lambda: {})
    result = asyncio.run(app.call_tool("start", {"dream": "Keep the doors in sync.", "folder": str(product)}))
    assert not result.is_error, result
    page = json.loads(result.content[0].text)["statusPage"]
    with urlopen(page + "walk", timeout=5) as response:
        assert "The independent walk has yet to start." in response.read().decode()
    with urlopen(page + "state.json", timeout=5) as response:
        assert json.load(response)["releaseNotes"] is None

    with closing(Store(product)) as store, store.transaction():
        store.record("transition", {"input": store.cursor().state, "next": "L2-FUTURE", "unit": None})
    with urlopen(page + "state.json", timeout=5) as response:
        state = json.load(response)
    future = next(frame for frame in state["frames"] if frame["activity"] == "L2-FUTURE")
    assert "deliveryTrace" not in future
    assert state["proof"] is None


def test_kickoff_page_follows_the_plan_and_keeps_a_replay(tmp_path, monkeypatch, status_process):
    """The same URL shows the revisions through B without exposing a chat mutation route.

    The chat journey alone misses a severed kickoff URL, trace rows on the wrong revision,
    and a waiting label that lingers after the bound B reply.
    """
    product = tmp_path / "door"
    mock = "<h1>15 places</h1><p>Safe handoff</p>"
    idea = "# Keep one shared door count while the door\n\nMara here. Keep one shared door count. I want either door to take over safely."
    monkeypatch.setenv("SELDON_MODE", "lead2")
    monkeypatch.setenv("SELDON_ON", "checkerDiagnostics")
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)  # Drive the controller in-process.
    app = frontdoor.server(lambda: {})

    def tool(name, **args):
        result = asyncio.run(app.call_tool(name, args))
        assert not result.is_error, result
        return json.loads(result.content[0].text)

    def provider(question):
        answer = {"reason": "Keep handoffs safe"}
        redraw = "Mockups shown, to redraw with the owner's reply" in question["facts"]
        if redraw:
            assert "Like Bold with the count first" in question["facts"]["Owner's look reply"]
        if question["kind"] == "LEAD2-ALIGN":
            answer.update(aligned=True, product_name="Door count", idea_sentence=[3], size="medium", size_reason="Several doors and handoffs",
                          questions=[dict(question="Who can close the shift?", default="Either lead",
                              recommended_means="Either lead can close.", alternative="The current lead",
                              alternative_means="Only the current lead can close.", her_words_quote=" ",
                              bet_why="Either lead seems likely.", would_bet_she_picks_default=True,
                              wrong_costly_why="This changes who can close.",
                              wrong_costly=True),
                              dict(question="Where should the count be shown?", default="At the top",
                              recommended_means="Keep it visible above the controls.", alternative="Below the controls",
                              alternative_means="Show controls before the count.", her_words_quote="",
                              bet_why="No location was chosen.", would_bet_she_picks_default=True,
                              wrong_costly_why="Only presentation changes.",
                              wrong_costly=False)],
                          owner_person="lead",
                          person=[{"ref": "recipient", "name": "Jo", "role": "Receives Mara's reports without signing in"},
                                  {"ref": "lead", "name": "Mara", "role": "Door lead"}],
                          story=[{"ref": "handoff", "story": "Take over the live count"},
                                 {"ref": "export", "story": "Download the count"},
                                 {"ref": "poster", "story": "Print a wall poster"}],
                          link=[{"source": "brief", "targets": ["handoff", "export", "poster"]},
                                {"source": "lead", "targets": ["handoff", "export"]}])
        elif question["kind"] == "LEAD2-STACK":
            answer["stack"] = [{"ref": "local", "decision": "Host on the venue laptop",
                                "reason": "Keep the handoff available on the private Wi-Fi", "words": idea}]
        elif question["kind"] == "LEAD2-SPEC":
            stories = {text: next(line.split("]")[0][1:] for line in
                                  question["facts"]["Current proposal"].splitlines() if text in line)
                       for text in ("Take over the live count", "Download the count", "Print a wall poster")}
            locked = next(line.split("]")[0][1:] for line in question["facts"]["Current proposal"].splitlines()
                          if line.startswith("[locked-") and "Keep it visible above the controls." in line)
            answer.update(
                story=[dict(ref=ref, story=text, core_job=must,
                            core_job_why="The live count is needed every shift." if must else "Counting still works.",
                            nice=False, nice_why="The lead depends on this behavior.")
                       for (text, ref), must in zip(stories.items(), (True, False, False), strict=True)],
                promise=[{"ref": "count", "title": "Keep the door count", "action": "Take over the door",
                          "result": "See the same count",
                          "not_met_if": "The reported count changes"},
                         {"ref": "download", "title": "Export the count", "action": "Download the CSV",
                          "result": "The CSV contains the count", "not_met_if": "The CSV is missing"}],
                design=[{"ref": "ledger", "decision": "ledger.py", "reason": "One count", "words": idea}],
                check=[{"ref": "verify", "action": "Read the live count", "expected": "Both leads see 15"}],
                walk=[{"ref": "swap", "scenario": "Swap leads while the door is busy",
                       "interruption": "Lose Wi-Fi just before the swap"},
                      {"ref": "csv", "scenario": "Export the closed night", "interruption": "Reopen the report"}],
                link=[{"source": locked, "targets": [stories["Take over the live count"]]},
                      {"source": stories["Take over the live count"], "targets": ["count"]},
                      {"source": "count", "targets": ["ledger", "verify", "swap"]},
                      {"source": stories["Download the count"], "targets": ["download"]},
                      {"source": "download", "targets": ["csv"]}],
                build_order=[dict(outcome="Safe handoff", stories=[stories["Take over the live count"]]),
                             dict(outcome="CSV export", stories=[stories["Download the count"],
                                                                 stories["Print a wall poster"]])],
                mock_content=mock if redraw else "<h1>Safe handoff</h1>",
                mockups=[dict(id="quiet", label="Quiet", means="Count first", css="h1{color:black}"),
                         dict(id="refined", label="Refined", means="Room to read", css="h1{color:navy}"),
                         dict(id="bold", label="Bold", means="Handoff first",
                              css="h1{color:maroon}")],
            )
            if not redraw:
                draft, asked = tmp_path / "draft.json", tmp_path / "question.json"
                asked.write_text(json.dumps(question), encoding="utf-8")
                cli = [sys.executable, "-m", "seldon.shared.frontdoor", "check-answer", str(draft),
                       "--question", str(asked)]
                draft.write_text(json.dumps({"answer": answer}), encoding="utf-8")
                assert subprocess.run(cli, capture_output=True, text=True).returncode == 0
                retired = json.dumps({"answer": {**answer, "retire": [stories["Download the count"]]}})
                draft.write_text(retired, encoding="utf-8")
                rejected = subprocess.run(cli, capture_output=True, text=True)
                assert rejected.returncode == 1 and "Ask the owner to choose" in rejected.stdout
                assert draft.read_text(encoding="utf-8") == retired
        else:
            poster = next(line.split("]")[0][1:] for line in question["facts"]["Current proposal"].splitlines()
                          if "Print a wall poster" in line)
            answer.update(findings="The receiving lead sees the original count.", retire=[poster],
                          access=[dict(need="Walk the real venue Wi-Fi.", supplier="Venue lead", deferred=False),
                                  dict(id="field-managed-login", need="Sign in with the venue identity provider.",
                                       supplier="a venue identity-provider tenant and test accounts",
                                       stand_in="Switch between seeded local logins.", deferred=True)],
                          option_retire=[dict(option_id="drop", ref=poster)],
                          questions=[dict(id="poster", recommended_id="keep", alternative_id="drop",
                              question="Do you still want the wall poster?", recommended="Keep the poster",
                              recommended_means="Print it when needed.", alternative="Drop the poster",
                              alternative_means="Skip printing and use the CSV.")])
        return json.dumps({"answer": answer})

    launched = tool("start", dream=idea, folder=str(product))
    page = launched["statusPage"]
    home = launched["statusHome"]
    second = frontdoor.server(lambda: {})
    result = asyncio.run(second.call_tool("start", {
        "dream": "# Another venue\n\n# Venue note\n\nI'm Jo, a venue manager. Keep its door count separate.",
        "folder": str(tmp_path / "other"),
    }))
    opened = json.loads(result.content[0].text)
    assert opened["statusHome"] == home
    assert opened["statusPage"] != page

    def read_home():
        with urlopen(home, timeout=5) as response:
            return response.read().decode()

    def sidebar_links(url):
        class Sidebar(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "a" and "plan" in attrs.get("class", "").split():
                    links.append((attrs["href"], attrs["aria-label"], attrs.get("aria-current")))

        links = []
        with urlopen(url, timeout=5) as response:
            Sidebar().feed(response.read().decode())
        return links

    listing = read_home()
    assert "Another venue" in listing and "Keep one shared door count" in listing
    assert '<span>you</span>' in listing and "Keep its door count separate." in listing
    with urlopen(page, timeout=5) as response:
        assert "The Plan" in response.read().decode()
    endpoint = page + "state.json"
    with pytest.raises(HTTPError) as error:
        urlopen(Request(endpoint, data=b"approve"), timeout=5)
    assert error.value.code == 501
    with pytest.raises(HTTPError) as error:
        urlopen(Request(home, headers={"Host": "other.example"}), timeout=5)
    assert error.value.code == 404

    def read_status():
        with urlopen(endpoint, timeout=5) as response:
            return json.load(response)

    def revision():
        with urlopen(page + "revision", timeout=5) as response:
            return response.read()

    def reply(group="round", option="approve", extra=()):
        decision = tool("state", run=str(product))["waitingFor"]
        tool("answer", run=str(product), request=decision["request"], replyId=decision["gate"],
             selections=[{"groupId": group, "optionId": option}, *extra])

    with closing(Run.reopen(product, provider, lambda _: frontdoor.read_answer(
        frontdoor.side(product) / "answer.json",
    ))) as run:
        with urlopen(page, timeout=5) as response:
            assert 'href="walk"' in response.read().decode()
        with urlopen(urljoin(page, "walk"), timeout=5) as response:
            assert "The independent walk has yet to start." in response.read().decode()
        assert read_status()["idea"]["text"] == idea
        assert read_status()["idea"]["label"] == "Keep one shared door count while the door"
        initial = revision()
        assert revision() == initial
        run.step()
        align = read_status()
        assert revision() != initial
        assert align["frames"][-1]["activity"] == "Waiting on you"
        assert align["trace"][str(align["frames"][-1]["revision"])] == []
        now = read_home().split('id="now"', 1)[1].split('id="earlier"', 1)[0]
        assert now.index("Keep one shared door count") < now.index("Another venue")
        assert "Waiting on you" in now and "Align the idea" in now
        current, other = sidebar_links(page)
        assert current == (f'../{page.rstrip("/").split("/")[-1]}/',
                           "Door count · Waiting on you", "page")
        assert other[1:] == ("Another venue · Planning", None)
        linked = urljoin(page, other[0])
        assert linked == opened["statusPage"]
        assert sidebar_links(linked)[1] == (*other[:2], "page")
        assert "Where should the count be shown?" not in [
            g["question"] for g in tool("state", run=str(product))["waitingFor"]["ask"]["groups"]]
        reply(extra=[{"groupId": "q1", "optionId": "o2"}])
        run.step()
        run.step()
        stack = read_status()["frames"][-1]
        assert stack["stage"] == 2 and stack["activity"] == "Waiting on you" and stack["detail"] == "Stack"
        assert read_status()["waiting"]["gate"] == "Stack"
        reply()
        run.step()
        run.step()
        browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
        subprocess.run(["node", "-e", """
require(process.argv[1])(process.argv[2], async ({page}) => {
  const assert = require('node:assert/strict');
  for (const [label, color] of [
    ['Quiet', 'rgb(0, 0, 0)'], ['Refined', 'rgb(0, 0, 128)'], ['Bold', 'rgb(128, 0, 0)']
  ]) {
    const heading = page.frameLocator(`iframe[title="${label}"]`).getByText('Safe handoff', {exact:true});
    await heading.waitFor();
    assert.equal(await heading.evaluate(node => getComputedStyle(node).color), color);
  }
  await page.waitForFunction(() => document.querySelector('#title').textContent === 'Door count');
  await page.goto(new URL('?layout=tiles', page.url()).href);  // The one-glance shape for big plans.
  await page.locator('.att', {hasText: 'Waiting on you'}).waitFor();
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), page], check=True)
        request = tool("state", run=str(product))["waitingFor"]["request"]
        tool("answer", run=str(product), request=request, replyId="warm",
             selections=[{"groupId": "mockup", "optionId": "other", "text": "Like Bold with the count first"}])
        run.step()
        run.step()
        state = tool("state", run=str(product))
        assert state["waitingFor"]["gate"] == "Mockups"  # Redrawn and shown again; only her pick approves.
        assert [o["id"] for o in state["waitingFor"]["ask"]["groups"][0]["options"]][-2:] == ["choose", "other"]
        tool("answer", run=str(product), request=state["waitingFor"]["request"], replyId="pick",
             selections=[{"groupId": "mockup", "optionId": "bold"}])
        run.step()
        run.step()
        state = tool("state", run=str(product))
        assert state["waitingFor"]["gate"] == "Review choices"
        tool("answer", run=str(product), request=state["waitingFor"]["request"], replyId="remove-poster",
             selections=[{"groupId": "poster", "optionId": "drop"}])
        run.step()
        run.step()
        assert read_status()["mockups"][0]["approved"]
        spec = SpecStore(run.store)
        graph = spec.snapshot().graph
        assert all(node.get("story") != "Print a wall poster" for node in graph.nodes.values())
        story = next(ref for ref, row in graph.nodes.items() if row.get("story") == "Take over the live count")
        section = spec.read_slice(story)[1]
        promises = {b for a, b in section.links if a == story and section.nodes[b]["kind"] == "promise"}
        assert any(a in promises and "Keep it visible above the controls." in section.nodes[b].get("words", "")
                   for a, b in section.links)
        offered = read_status()
        frames = offered["frames"]
        assert {0, 1, 3, 4, 5} <= {frame["stage"] for frame in frames}
        assert frames[-1]["activity"] == "Waiting on you" and frames[-1]["detail"] == "Approve the plan at B"
        assert "Keep it visible above the controls." in tool("state", run=str(product))["waitingFor"]["ask"]["proposal"]
        assert offered["trace"]["0"] == []
        assert any(frame["stage"] == 3 and offered["trace"][str(frame["revision"])] for frame in frames)
        row = next(r for r in offered["trace"][str(frames[-1]["revision"])]
                   if r["feature"]["label"] == "Keep the door count")
        assert row["feature"] == {
            "label": "Keep the door count",
            "text": "See the same count\n\nTake over the door\n\nThe reported count changes",
        }
        assert row["stories"][0]["label"] == "Take over the live count"
        assert row["stories"][0]["priority"] == "must"
        assert "ledger.py" in [module["label"] for module in row["modules"]]
        walk = row["walks"][0]
        assert walk["text"] == "Swap leads while the door is busy\n\nLose Wi-Fi just before the swap"
        assert row["status"] == "planned"
        reply()
        run.step()
        approved, build = read_status()["frames"][-2:]
        assert approved["activity"] == "Plan approved at B" and approved["stage"] == 5
        assert build["activity"] == "Ready to build" and build["chunk"] == "Safe handoff"
        assert any(label.endswith(" · Building") and active == "page"
                   for _, label, active in sidebar_links(page))
        now, earlier = read_home().split('id="earlier"', 1)
        assert "Keep one shared door count" in now and "Keep one shared door count" not in earlier
        assert 'class="chip build">Building<' in now and "Build · Safe handoff" in now
        assert 'class="seg done" title="You approve"' in now and 'class="seg cur" title="Build"' in now

    (tmp_path / "other").rename(tmp_path / "moved")
    status_process()
    reopened = tool("state", run=str(product))
    assert reopened["statusPage"] == page and reopened["statusHome"] == home
    assert read_status()["frames"][-1] == build
    earlier = read_home().split('id="earlier"', 1)[1]
    assert "Another venue" in earlier and "Missing" in earlier
    assert all("Another venue" not in label for _, label, _ in sidebar_links(page))

    builds, visits, promises, repair_batch = 0, [], {}, None

    def build_and_walk(question):
        nonlocal builds, repair_batch
        if question["kind"] == "WORK":
            if builds == 2 and repair_batch is None:
                repair_batch, = question["facts"]["Repair records"].values()
            builds += 1
            workspace = Path(question["execution"]["cwd"])
            assert mock in (workspace / ".seldon/design/approved-mock.html").read_text(encoding="utf-8")
            assert (workspace / ".seldon/design/approved-mock-390.png").read_bytes().startswith(b"\x89PNG")
            assert question["execution"]["session"] == ("builder" if builds > 1 else None)
            if builds == 1:
                assert "Keep it visible above the controls." in question["prompt"]
                assert "Only the current lead can close." in question["prompt"]
                hard_checks = question["prompt"].split("Test these yourself", 1)[1].split("Design and stack", 1)[0]
                assert "Lose Wi-Fi just before the swap" in hard_checks and "Both leads see 15" in hard_checks
                for line in question["prompt"].splitlines():
                    ref, _, result = line.partition(": ")
                    if result in ("See the same count", "The CSV contains the count"):
                        promises[result] = ref
                return json.dumps(dict(outcome="partial", acknowledged=True, note="The fixture is ready.",
                                       fixes=[dict(finding="r9999")],
                                       remaining=[dict(id="work-restore", check="Prove the restored count locally.")]))
            if builds == 2:
                (workspace / ".gitignore").write_text(".seldon/\n.runtime/\n", encoding="utf-8")
                (workspace / "checks/setup.cjs").write_text(
                    "const fs = require('node:fs');\n"
                    "module.exports = () => {\n"
                    "  fs.mkdirSync('.runtime', {recursive: true});\n"
                    "  fs.writeFileSync('.runtime/seed.txt', '15');\n"
                    "};\n", encoding="utf-8")
                assert question["facts"]["Local work to finish"] == "work-restore: Prove the restored count locally."
                assert not run.store.records("lead2_build_direction")
                live = read_status()
                assert live["timeCost"]["active"] == "build" and live["timeCost"]["activeStartedAt"]
                assert ("Safe handoff", "building") in [tuple(x) for x in live["frames"][-1]["features"]]
                assert "building" in live["frames"][-1]["deliveryTrace"].values()
                browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
                subprocess.run(["node", "-e", """
const assert = require('node:assert/strict');
require(process.argv[1])(process.argv[2], async ({page}) => {
  await page.locator('.stemhead .badge').filter({hasText:'Building'}).first().waitFor();
  assert.equal(await page.getByText('Walking now',{exact:true}).count(), 0);
}).catch(error => {console.error(error);process.exitCode=1;});
""", str(browser), page], check=True)
            if builds == 3:
                batch = repair_batch
                rendered, _ = providers.render_question(question)
                assert all(key in rendered for key in batch["findings"])
                findings = list(batch["findings"].values())
                assert any(row.get("wrong_or_lost_result") and "14 places instead of 15" in row["reason"]
                           for row in findings)
                assert any(row["reason"] == "Correction history shows raw timestamps." for row in findings)
            count = 14 if builds == 2 else 15
            if builds == 4:
                (workspace / "export-settings.csv").write_text("inside\n15\n", encoding="utf-8")
            timestamp = "2026-11-26T18:56:34+02:00" if builds == 2 else "26 Nov, 6:56 pm"
            (workspace / "index.html").write_text(
                f"<h1>{count} places</h1><time>{timestamp}</time>", encoding="utf-8")
            (workspace / "ledger.py").write_text(
                "import subprocess, sys\nfrom http.server import HTTPServer, SimpleHTTPRequestHandler\n"
                "subprocess.check_call([sys.executable, '-c', 'import sys; sys.stdout.write(\"Index ready\")'])\n"
                "HTTPServer((sys.argv[1], int(sys.argv[2])), SimpleHTTPRequestHandler).serve_forever()\n",
                encoding="utf-8")
            (workspace / "export.py").write_text("# CSV export entry point\n", encoding="utf-8")
            return json.dumps(dict(outcome="done", acknowledged=True,
                field_checks=[dict(id="field-router", check="Check the venue router on two real phones.",
                    why="Only the venue has that router.")] if builds in (2, 3) else [], correction_note="",
                fixes=[dict(finding=key, cause="index.html", modules=["index.html"], tests=[])
                       for key in [*batch["findings"], "r9999"]] if builds == 3 else [],
                code_map=[
                    dict(promise=promises["See the same count"], modules=["index.html", "ledger.py"], tests=[]),
                    dict(promise=promises["The CSV contains the count"],
                         modules=["export.py"] + (["export-settings.csv"] if builds == 4 else []), tests=[])]))
        assert question["kind"] == "LEAD2-WALK"
        facts = question["facts"]
        by_priority = {row["priority"]: ref for ref, row in facts["Stories to walk"].items()}
        visits.append(set(by_priority))
        assert mock in Path(facts["Approved look"][0]).read_text(encoding="utf-8")
        evidence = question["execution"]["evidence"]
        workspace = question["execution"]["walk"]
        if builds > 2:
            csv = Path(workspace) / "export-settings.csv"
            available = csv.is_file()
            if available:
                assert csv.read_text() == "inside\n15\n"
            assert not facts["Notes selected for this fix"]
            assert any(row["diagnostic"] == "No saved script for this observation."
                       for row in facts["Saved checks needing independent diagnosis or replacement"].values())
            results = [dict(story=by_priority["should"],
                outcome="works" if available else "broken",
                reason="The CSV contains 15." if available else "There is no CSV download.",
                screenshot="", wrong_or_lost_result=False,
                script="",
                coverage=[dict(**target, owner_path=True)
                          for target in facts["Coverage to check"][by_priority["should"]]] if available else [],
                wrong_result_why="The independently checked export is optional.")]
            # The older scripts never observed the handoff after an interrupted connection.
            assert facts["Coverage to check"][by_priority["must"]]
            assert "<h1>15 places</h1>" in (Path(workspace) / "index.html").read_text()
            results.append(dict(story=by_priority["must"], outcome="works",
                reason="The count shows 15 places before the swap.", screenshot="", script="", coverage=[],
                wrong_or_lost_result=False, wrong_result_why="Only the starting count was observed."))
            return json.dumps(dict(stories=results, notes=[], guide_path=""))
        source = (Path(workspace) / "index.html").read_text()
        selected = facts["Notes selected for this fix"]
        story = by_priority["must"]
        broken = "14 places" in source
        reason = "The count shows 14 places instead of 15." if broken else "Both doors see 15 places."
        results = [dict(story=story, outcome="works", screenshot="jo-390.png",
                        reason="Both doors can open the count." if broken else reason,
                        wrong_or_lost_result=False, wrong_result_why="The main screen loaded for both roles.")]
        notes = [dict(kind="untested", stories=[story], reason="Venue Wi-Fi was unavailable.", finding="field-1",
                      wrong_or_lost_result=False, wrong_result_why="No venue result was observed.")]
        notes.append({**notes[0], "finding": "field-router", "reason": "The actual router needs two real phones."})
        notes.append({**notes[0], "finding": "", "reason": "Two simultaneous handoffs were not exercised."})
        assert broken
        suite = Path(workspace) / "checks/walk"
        suite.mkdir()
        (suite / "open-count.cjs").write_text("""
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const session = require('../kit/session.cjs');
module.exports = async () => {
  let first;
  await session([process.env.SELDON_TEST_PYTHON || 'python', 'ledger.py', '127.0.0.1', '{port}'], {
    name: 'jo', preview: true,
    seed: data => fs.copyFileSync('.runtime/seed.txt', path.join(data, 'count.txt')),
    populate: async ({page, url}) => {
      first = url;
      assert.match(await page.locator('h1').innerText(), /places/);
    },
    check: async ({dataDir}) => {
      const proof = path.join(process.env.SELDON_EVIDENCE_DIR, 'jo-390.png');
      await fs.promises.access(proof);
      fs.appendFileSync(path.join(dataDir, 'count.txt'), ' confirmed');
    },
    afterRestart: async ({page, dataDir}) => {
      await assert.rejects(fetch(first));
      assert.match(await page.locator('h1').innerText(), /places/);
      assert.equal(fs.readFileSync(path.join(dataDir, 'count.txt'), 'utf8'), '15 confirmed');
    },
    restore: async ({dataDir, restored}) => {
      assert.notEqual(dataDir, restored);
      fs.copyFileSync(path.join(dataDir, 'count.txt'), path.join(restored, 'count.txt'));
    },
    afterRestore: async ({page, dataDir}) => {
      assert.match(await page.locator('h1').innerText(), /places/);
      assert.equal(fs.readFileSync(path.join(dataDir, 'count.txt'), 'utf8'), '15 confirmed');
    }
  });
};
""", encoding="utf-8")
        checks = {
            "saved-count.cjs": "assert.equal(await page.locator('h1').innerText(), '15 places');",
            "saved-time.cjs": "assert.equal(await page.locator('time').innerText(), '26 Nov, 6:56 pm');",
        }
        for name, assertion in checks.items():
            (suite / name).write_text(
                "const assert = require('node:assert/strict');\n"
                "const serve = require('../kit/serve.cjs');\n"
                "const browser = require('../kit/browser.cjs');\n"
                "module.exports = () => serve([process.env.SELDON_TEST_PYTHON || 'python', "
                "'ledger.py', '127.0.0.1', '{port}'], ({url}) => browser(url, async ({page, shot}) => {"
                + assertion + "}, {viewports: [{width: 390, height: 844}]}), {preview: true});\n",
                encoding="utf-8")
        completed = subprocess.run(["node", "checks/kit/walk.cjs", "open-count.cjs", *checks], cwd=workspace,
                                   env={**os.environ, "SELDON_EVIDENCE_DIR": str(evidence)})
        assert completed.returncode == 1
        if os.name == "nt":
            recipe = Path(evidence) / "preview-launch.json"
            launch = json.loads(recipe.read_text(encoding="utf-8"))
            launch["argv"][0] = "py"
            recipe.write_text(json.dumps(launch), encoding="utf-8")
        scope = [dict(**target, owner_path=False) for target in facts["Coverage to check"][story]]
        results[0].update(coverage=scope, script="open-count.cjs")
        notes += [dict(kind="rough", outcome="broken", stories=[story], reason=reason, finding="",
                       wrong_or_lost_result=True, wrong_result_why="The saved count is wrong.",
                       coverage=scope, script="saved-count.cjs"),
                  dict(kind="rough", outcome="broken", stories=[story],
                       reason="Correction history shows raw timestamps.", finding="",
                       wrong_or_lost_result=True, wrong_result_why="The saved time is wrong.",
                       coverage=scope, script="saved-time.cjs"),
                  dict(kind="visual", outcome="broken", stories=[story], reason="The heading could feel warmer.",
                       finding="", wrong_or_lost_result=False, wrong_result_why="The count is correct.")]
        for row in notes:
            row.setdefault("screenshot", "")
            row.setdefault("script", "")
            row.setdefault("outcome", "can't-test-here")
        if optional := by_priority.get("should"):
            assert not (Path(workspace) / "export-settings.csv").exists()
            results.append(dict(story=optional, outcome="broken", reason="There is no CSV download.",
                                screenshot="", wrong_or_lost_result=False, script="",
                                wrong_result_why="The live count is still available."))
        for row in results + notes:
            row.setdefault("coverage", [])
        return json.dumps(dict(stories=results, notes=notes, guide_path=""))

    class Provider:
        interruptions = 0

        def invoke(self, question, _started):
            if question["kind"] == "WORK" and builds == 2 and self.interruptions < 2:
                assert question["facts"]["Repair records"]
                self.interruptions += 1
                raise providers.Frozen("The repair provider stopped.", True, True, session="builder")
            if question["kind"] == "LEAD2-STEER":
                assert builds == 2 and self.interruptions == 2
                assert question["facts"]["Builder report"] == "The repair provider stopped."
                return json.dumps(dict(disposition="continue")), "steerer"
            raw = build_and_walk(question)
            if question["kind"] == "LEAD2-WALK" and len(visits) == 1:
                folder = tmp_path / "reconnected-walk"
                folder.mkdir()
                with monkeypatch.context() as patch:
                    transport = providers.Provider(tmp_path / "native", {})
                    patch.setattr(transport, "prepare", lambda _: (folder, {
                        "provider": {"provider": "codex"}, "command": [], "cwd": folder,
                        "timeout": 30, "role": "judge", "silenceWindow": 180}))
                    patch.setattr(providers, "execute", lambda *_args, **_kw: {
                        "cleanupVerified": True, "timedOut": True, "exitCode": None,
                        "stdout": "\n".join(map(json.dumps, [
                            {"type": "thread.started", "thread_id": "independent"},
                            {"type": "turn.started"}, {"type": "error", "message": "Reconnecting (request timed out)"},
                            {"type": "item.completed", "item": {"type": "agent_message", "text": raw}},
                            {"type": "turn.completed"},
                        ])).encode(), "stderr": b""})
                    return transport.invoke(question, _started)
            return raw, "builder" if question["kind"] == "WORK" else "independent"

    from seldon.shared.decisions import Waiting

    def wait(request):
        if request["gate"] == "Build question":
            assert builds == 2 and visits == [{"must", "should"}]
            returned = run.store.read(request["subject"]["source"])
            assert returned["outcome"] == "blocked" and returned["feedback"] == []
            group, = request["ask"]["groups"]
            return dict(request=request["request"], replyId="resume-repair",
                        selections=[dict(groupId=group["id"], optionId="continue")])
        raise Waiting()

    with closing(Run.reopen(product, Provider(), wait)) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        assert repair_batch and builds == 3 and visits == [{"must", "should"}, {"must", "should"}]
        replay, = run.store.records("lead2_replay")
        assert replay[2]["passed"] and len(replay[2]["observations"]) == 3
        proof = read_status()["proof"]
        repaired = [records for records in proof["defects"].values() if len(records) == 2
                    and records[-1]["outcome"] == "works"]
        assert {records[0]["test"] for records in repaired} == {"saved-count.cjs", "saved-time.cjs"}
        assert all(a["id"] == b["id"] and a["ref"] != b["ref"] and a["candidate"] != b["candidate"]
                   and (a["outcome"], b["outcome"]) == ("broken", "works") for a, b in repaired)
        assert proof["gaps"]
        assert not run.store.records("lead2_chunk_review")
        state = tool("state", run=str(product))
        note = state["releaseNotes"]
        assert read_status()["releaseNotes"] == note
        proposal = state["waitingFor"]["ask"]["proposal"]
        assert state["waitingFor"]["recordedProposal"] == proposal
        earlier = repaired[0][0]["candidate"]
        current = state["waitingFor"]["subject"]["candidate"]
        current_text, history = proposal.split("### Earlier evidence", 1)
        assert current in current_text and earlier != current
        for text in ("The heading could feel warmer.", "Two simultaneous handoffs were not exercised."):
            assert text not in current_text and any(text in line and earlier in line for line in history.splitlines())
            row = next(row for row in note["items"] if row["text"] == text)
            assert row["section"] == "history" and row["candidate"] == earlier
        assert not note["works"]
        assert "Missing proof links" in state["waitingFor"]["ask"]["proposal"]
        assert "### Not tested here" in state["waitingFor"]["ask"]["proposal"]
        assert "field-router · Check the venue router on two real phones. — Only the venue has that router." in state["waitingFor"]["ask"]["proposal"]
        assert "The actual router needs two real phones." not in state["waitingFor"]["ask"]["proposal"]
        hosted = next(row for row in note["items"] if row["id"] == "field-managed-login")
        assert hosted["label"] == "Not tested here" and not hosted["blocked"] and not hosted["fixable"]
        assert "a venue identity-provider tenant and test accounts" in hosted["text"]
        item = next(row for row in note["items"] if row["label"] == "Not tested here")
        assert item["id"] == "field-1" and item["text"] == "Venue Wi-Fi was unavailable."
        assert state["waitingFor"]["subject"]["release"] == note["ref"]
        assert state["waitingFor"]["ask"]["proposal"].count(item["text"]) == 1
        assert hosted["section"] == "untested" and hosted["candidate"] == current
        assert [o["label"] for o in state["waitingFor"]["ask"]["groups"][0]["options"]] == [
            "Accept this build", "Change the app", "Fix these findings", "Stop here", "Other"]
        assert read_status()["timeCost"]["phases"]["walk"]["rounds"] == 2
    def read_reply(_):
        return frontdoor.read_answer(frontdoor.side(product) / "answer.json")

    waiting = state["waitingFor"]
    with closing(Store(product)) as store:
        walk = waiting["subject"]["walk"]
        saved_walk = store.read(walk)
        saved_offer = store.read(waiting["request"])
        # Model a retained walk without optional presentation fields in the disposable journey database.
        legacy_walk = {key: value for key, value in saved_walk.items() if key not in {"launch", "guide_text"}}
        update_walk = "UPDATE record SET body = ? WHERE id = ?"
        with store.transaction():
            store.db.execute(update_walk, (json.dumps(legacy_walk), int(walk[1:])))
        try:
            c = tool("state", run=str(product))
            reopened = c["waitingFor"]
            assert reopened["request"] == waiting["request"] and reopened["subject"] == waiting["subject"]
            assert reopened["recordedProposal"] == saved_offer["ask"]["proposal"]
            assert "Open the build and walk" in reopened["recordedProposal"]
            refreshed = reopened["ask"]["proposal"]
            assert "Open the build and walk" not in refreshed
            assert "### Earlier evidence" in refreshed and "### Not tested here" in refreshed
            optional = next(
                item for item in c["releaseNotes"]["items"] if item["text"] == "There is no CSV download."
            )
            assert not optional["blocked"] and optional["section"] == "weaker" and optional["fixable"]
            tool("answer", run=str(product), request=reopened["request"], replyId="fix-csv",
                 words=optional["id"], selections=[{"groupId": "round", "optionId": "revise"}])
            with closing(Run.reopen(product, Provider(), read_reply)) as run:
                assert run.step() == "L2-READY"
                reply, = [row for _, _, row in run.store.records("user_words") if row.get("replyId") == "fix-csv"]
                assert reply["request"] == waiting["request"] and not reply.get("rejected")
            assert store.read(waiting["request"]) == saved_offer
        finally:
            with store.transaction():
                store.db.execute(update_walk, (json.dumps(saved_walk), int(walk[1:])))

    with closing(Run.reopen(product, Provider(), read_reply)) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        assert builds == 4 and visits[-1] == {"must", "should"}
        assert "saved-count.cjs · passed" in read_status()["proof"]["replay"]
        digest = read_status()["proof"]["digest"]
        with urlopen(urljoin(page, digest), timeout=5) as response:
            assert "Walk digest" in response.read().decode()
        with urlopen(urljoin(page, digest + "DIGEST.md"), timeout=5) as response:
            assert "Provider time and tokens by phase" in response.read().decode()
        state = tool("state", run=str(product))
        candidate = state["waitingFor"]["subject"]["candidate"]
        csv, = state["releaseNotes"]["works"]
        assert csv["text"] == "The CSV contains 15." and csv["candidate"] == candidate
        assert "Door lead · Export the closed night" in csv["citation"]
        assert csv["id"] in state["waitingFor"]["ask"]["proposal"]
        with urlopen(urljoin(page, f"walk-build/{candidate}"), timeout=5) as response:
            with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                assert "index.html" in archive.namelist()
                assert {"checks/walk/saved-count.cjs", "checks/walk/saved-time.cjs"} <= set(archive.namelist())
                clean = tmp_path / "download"
                archive.extractall(clean)
        ci_environment = dict(os.environ, SELDON_TEST_PYTHON=sys._base_executable)
        ci_environment.pop("SELDON_EVIDENCE_DIR", None)
        subprocess.run(["node", "checks/kit/walk.cjs"], cwd=clean, check=True, env=ci_environment)
    browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
    check = r'''
const assert = require('node:assert/strict');
const browser = require(process.argv[1]);
browser(process.argv[2], async ({page}) => {
  await page.getByRole('heading',{name:'Door count, walked',exact:true}).waitFor();
  const mock = page.locator('.device.mock').filter({hasText:'approved look, not the app'});
  await mock.waitFor();
  assert.equal(await mock.evaluate(el => getComputedStyle(el).borderTopStyle), 'dashed');
  assert.equal(await mock.getByRole('img').evaluate(async img => { await img.decode(); return img.naturalWidth; }), 390);
  await page.locator('#look').getByText('Approved by Mara', {exact:false}).waitFor();
  const story = page.locator('details.story').filter({hasText:'Take over the live count'});
  assert.equal(await story.evaluate(node => node.open), false);
  assert.equal(await page.getByText('What works',{exact:true}).evaluate(node => node.parentNode.open), false);
  const unverified = page.locator('#walkOffer details.rn').filter({hasText:'Unverified here'});
  await unverified.locator(':scope > summary').click();
  const handoff = unverified.locator('details.unverifiedStory').filter({hasText:'Take over the live count'});
  await handoff.locator('summary').click();
  await handoff.locator('dt').filter({hasText:/^Mara$/}).waitFor();
  await handoff.locator('dd').filter({hasText:/^Swap leads while the door is busy$/}).waitFor();
  await story.locator('summary').click();
  const image = story.getByRole('img');
  await image.waitFor();
  assert.match(await story.locator('figure figcaption').innerText(), /Door count · the app Seldon built · build [a-f0-9]{8}/);
  assert.equal(await image.evaluate(async img => { await img.decode(); return img.naturalWidth; }), 390);
  assert.match(await page.locator('body').textContent(), /Venue Wi-Fi was unavailable/);
  const earlier = page.locator('#walkOffer details').filter({hasText:'Earlier evidence'});
  await earlier.locator('summary').click();
  await earlier.getByText('The heading could feel warmer.', {exact:false}).waitFor();
  assert.doesNotMatch(await page.locator('#walkOffer details').filter({hasText:'What’s weaker'}).textContent(),
    /The heading could feel warmer/);
  for (const theme of ['light', 'dark']) {
    if (await page.locator('html').getAttribute('data-theme') !== theme)
      await page.getByRole('button', {name: 'Switch to ' + theme + ' theme'}).click();
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme);
    const link = await page.getByRole('link', {name: 'Download a clean copy'}).getAttribute('href');
    const zip = await page.request.get(new URL(link, page.url()).href);
    assert.ok(zip.ok());
    assert.equal((await zip.body()).subarray(0, 2).toString(), 'PK');
    const [opened] = await Promise.all([
      page.waitForResponse(response => response.request().method() === 'POST'),
      page.getByRole('button', {name:'Open this build'}).click()
    ]);
    assert.equal(opened.status(), 303, await opened.text().catch(() => ''));
    const frame = page.frameLocator('iframe[title="Running build"]');
    await frame.getByText('15 places').waitFor();
    const device = page.locator('figure').filter({has:page.locator('iframe[title="Running build"]')});
    assert.match(await device.locator('figcaption').innerText(), /Door count · the app Seldon built · build [a-f0-9]{8}/);
    const running = await device.locator('iframe').getAttribute('src');
    await page.getByRole('button', {name:'Stop preview'}).click();
    await page.getByRole('button', {name:'Open this build'}).waitFor();
    await assert.rejects(fetch(running));
  }
  await page.getByRole('link', {name:'The Plan',exact:true}).click();
  await page.getByText('I want either door to take over safely.',{exact:true}).waitFor();
  assert.match(await page.locator('#sub').textContent(), /^For Mara ·/);
  await page.getByRole('button', {name:'Jump to build'}).click();
  await page.getByRole('button', {name:'Stop replay'}).waitFor();
  assert.ok(Number(await page.getByRole('slider', {name:'Replay position'}).inputValue()) > 0);
  await page.getByRole('navigation', {name:'Plan views'}).getByRole('link', {name:'The Proof',exact:true}).click();
  await page.getByText('Rechecked · works').first().waitFor();
  await page.getByLabel(/Walked \d+ of \d+/).waitFor();
}).catch(error => {console.error(error);process.exitCode=1;});
'''
    subprocess.run(["node", "-e", check, str(browser), urljoin(page, "walk")], check=True)
    request = tool("state", run=str(product))["waitingFor"]["request"]
    tool("answer", run=str(product), request=request, replyId="person-tried-the-build",
         selections=[{"groupId": "round", "optionId": "approve"}])
    with closing(Run.reopen(product, Provider(), lambda _: frontdoor.read_answer(
            frontdoor.side(product) / "answer.json"))) as run:
        assert run.run().state == "ACCEPTED"
    assert tool("state", run=str(product))["outcome"]["acceptedByPerson"] is True
