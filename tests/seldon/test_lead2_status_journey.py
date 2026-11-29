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

from seldon import frontdoor
from seldon.lead2 import SpecStore
from seldon.lead2 import status_page
from seldon.run import Run

pytestmark = pytest.mark.fast


@pytest.fixture
def status_process(tmp_path, monkeypatch):
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "home"))
    root = Path(frontdoor.__file__).resolve().parents[1]
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    children = []

    def launch(registry):
        # Run the interpreter directly so the fixture owns the listening PID even on Windows.
        child = subprocess.Popen([sys._base_executable, "-m", "seldon.lead2.status_server", str(registry)],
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


def test_kickoff_page_follows_the_plan_and_keeps_a_replay(tmp_path, monkeypatch, status_process):
    """The same URL shows the revisions through B without exposing a chat mutation route.

    The chat journey alone misses a severed kickoff URL, trace rows on the wrong revision,
    and a waiting label that lingers after the bound B reply.
    """
    product = tmp_path / "door"
    mock = "<h1>15 places</h1><p>Safe handoff</p>"
    idea = "Keep one shared door count while the door lead takes a break."
    monkeypatch.setenv("SELDON_MODE", "lead2")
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
            answer.update(aligned=True, product_name="Door count", size="medium", size_reason="Several doors and handoffs",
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
                          person=[{"ref": "lead", "role": "Door lead"}],
                          story=[{"ref": "handoff", "story": "Take over the live count"},
                                 {"ref": "export", "story": "Download the count"}],
                          link=[{"source": "brief", "targets": ["handoff", "export"]},
                                {"source": "lead", "targets": ["handoff"]}])
        elif question["kind"] == "LEAD2-STACK":
            answer["stack"] = [{"ref": "local", "decision": "Host on the venue laptop",
                                "reason": "Keep the handoff available on the private Wi-Fi", "words": idea}]
        elif question["kind"] == "LEAD2-SPEC":
            stories = {text: next(line.split("]")[0][1:] for line in
                                  question["facts"]["Current proposal"].splitlines() if text in line)
                       for text in ("Take over the live count", "Download the count")}
            locked = next(line.split("]")[0][1:] for line in question["facts"]["Current proposal"].splitlines()
                          if line.startswith("[locked-") and "Keep it visible above the controls." in line)
            answer.update(
                story=[dict(ref=ref, story=text, core_job=must,
                            core_job_why="The live count is needed every shift." if must else "Counting still works.",
                            nice=False, nice_why="The lead depends on this behavior.")
                       for (text, ref), must in zip(stories.items(), (True, False), strict=True)],
                promise=[{"ref": "count", "title": "Keep the door count", "action": "Take over the door",
                          "result": "See the same count",
                          "not_met_if": "The reported count changes"},
                         {"ref": "download", "title": "Export the count", "action": "Download the CSV",
                          "result": "The CSV contains the count", "not_met_if": "The CSV is missing"}],
                design=[{"ref": "ledger", "decision": "ledger.py", "reason": "One count", "words": idea}],
                check=[{"ref": "verify", "action": "Read the live count", "expected": "Both leads see 15"}],
                walk=[{"ref": "swap", "scenario": "Swap leads while the door is busy",
                       "interruption": "Lose Wi-Fi just before the swap"}],
                link=[{"source": locked, "targets": [stories["Take over the live count"]]},
                      {"source": stories["Take over the live count"], "targets": ["count"]},
                      {"source": "count", "targets": ["ledger", "verify", "swap"]},
                      {"source": stories["Download the count"], "targets": ["download"]}],
                build_order=[dict(outcome="Safe handoff", stories=[stories["Take over the live count"]]),
                             dict(outcome="CSV export", stories=[stories["Download the count"]])],
                mockups=[dict(id="quiet", label="Quiet", means="Count first", html="<h1>Door count</h1>"),
                         dict(id="refined", label="Refined", means="Room to read", html="<h1>Handoff</h1>"),
                         dict(id="bold", label="Bold", means="Handoff first",
                              html=mock if redraw else "<h1>Safe handoff</h1>")],
            )
        else:
            answer["findings"] = "The receiving lead sees the original count."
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
    assert "Jo · venue manager" in listing and "Keep its door count separate." in listing
    with urlopen(page, timeout=5) as response:
        assert "Where Seldon is" in response.read().decode()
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
  await page.frameLocator('iframe[title="Quiet"]').getByText('Door count').waitFor();
  await page.frameLocator('iframe[title="Bold"]').getByText('Safe handoff').waitFor();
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
        run.step()
        assert read_status()["mockups"][0]["approved"]
        spec = SpecStore(run.store)
        graph = spec.snapshot().graph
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

    builds, visits, promises = 0, [], {}

    def build_and_walk(question):
        nonlocal builds
        if question["kind"] == "WORK":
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
                return json.dumps(dict(outcome="partial", acknowledged=True,
                                       note="Waiting for Seldon's walk."))
            if builds == 2:
                (workspace / ".gitignore").write_text(".seldon/\n", encoding="utf-8")
                assert "Keep going: return done" in question["prompt"]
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
                batch, = question["facts"]["Repair records"].values()
                findings = list(batch["findings"].values())
                assert any(row.get("wrong_or_lost_result") and "14 places instead of 15" in row["reason"]
                           for row in findings)
                assert any(row["reason"] == "Correction history shows raw timestamps." for row in findings)
            if builds == 4:
                findings, = question["facts"]["Repair records"].values()
                visual, = findings["findings"].values()
                assert visual["reason"] == "The first screen clips the count."
            count = 14 if builds == 2 else 15
            if builds == 5:
                (workspace / "export.csv").write_text("inside\n15\n", encoding="utf-8")
            timestamp = "2026-11-26T18:56:34+02:00" if builds == 2 else "26 Nov, 6:56 pm"
            style = '<style>h1 { min-width: 500px; }</style>' if builds == 3 else ""
            (workspace / "index.html").write_text(
                f"{style}<h1>{count} places</h1><time>{timestamp}</time>", encoding="utf-8")
            (workspace / "ledger.py").write_text(
                "import subprocess, sys\nfrom http.server import HTTPServer, SimpleHTTPRequestHandler\n"
                "subprocess.check_call([sys.executable, '-c', 'import sys; sys.stdout.write(\"Index ready\")'])\n"
                "HTTPServer((sys.argv[1], int(sys.argv[2])), SimpleHTTPRequestHandler).serve_forever()\n",
                encoding="utf-8")
            (workspace / "export.py").write_text("# CSV export entry point\n", encoding="utf-8")
            return json.dumps(dict(outcome="done", acknowledged=True, correction_note="",
                code_map=[dict(promise=promises["See the same count"], modules=["index.html", "ledger.py"], tests=[])] if builds == 3 else [
                    dict(promise=promises["See the same count"], modules=["index.html", "ledger.py"], tests=[]),
                    dict(promise=promises["The CSV contains the count"],
                         modules=["export.py"] + (["export.csv"] if builds == 5 else []), tests=[])]))
        if question["kind"] == "LEAD2-WALK-STEER":
            return json.dumps(dict(notes=[dict(id=ref, sentence=row["reason"],
                is_problem=row["reason"] in ("There is no CSV download.", "The heading could feel warmer.",
                    "Correction history shows raw timestamps.", "The first screen clips the count."),
                is_problem_why="The main checks already show what worked.", surprise_later=False,
                surprise_later_why="The result is visible immediately.")
                for ref, row in question["facts"]["Observations"].items()]))
        assert question["kind"] == "LEAD2-WALK"
        facts = question["facts"]
        by_priority = {row["priority"]: ref for ref, row in facts["Stories to walk"].items()}
        visits.append(set(by_priority))
        assert mock in Path(facts["Approved look"][0]).read_text(encoding="utf-8")
        evidence = question["execution"]["evidence"]
        workspace = question["execution"]["walk"]
        check = '''
const serve = require('./checks/kit/serve.cjs');
const browser = require('./checks/kit/browser.cjs');
serve([process.argv[1], 'ledger.py', '127.0.0.1', '{port}'], url => browser(url.url,
  async ({page, shot}) => {
    await page.getByText(/1[45] places/).waitFor();
    await shot('jo', page);
    if (process.argv[2] !== 'look') {
      const staff = await page.context().browser().newPage({viewport:{width:1280,height:900}});
      await staff.goto(url.url);
      await staff.getByText(/1[45] places/).waitFor();
      await shot('ben', staff);
    }
  }, {viewports:[{width:390,height:844}], silence:10000}), {preview:true})
  .catch(error => {console.error(error);process.exitCode=1;});
'''
        subprocess.run(["node", "-e", check, sys._base_executable, "story" if by_priority else "look"],
                       cwd=workspace, check=True,
                       env={**os.environ, "SELDON_EVIDENCE_DIR": str(Path(evidence) / "screens"),
                            "SELDON_PREVIEW_RECIPE": str(Path(evidence) / "preview-launch.json")})
        for shot in (Path(evidence) / "screens").glob("*.png"):
            shot.rename(Path(evidence) / shot.name)
        if os.name == "nt":
            recipe = Path(evidence) / "preview-launch.json"
            launch = json.loads(recipe.read_text(encoding="utf-8"))
            launch["argv"][0] = "py"
            recipe.write_text(json.dumps(launch), encoding="utf-8")
        if set(by_priority) == {"should"}:
            assert (Path(workspace) / "export.csv").read_text() == "inside\n15\n"
            assert not facts["Notes selected for this fix"]
            return json.dumps(dict(stories=[dict(story=by_priority["should"], outcome="works",
                reason="The CSV contains 15.", screenshot="", defect="", wrong_or_lost_result=False,
                wrong_result_why="The saved count matches the CSV.")], notes=[], guide_path="",
                look_screenshot="jo-390.png", matches_approved_look=True, matches_approved_look_why="Same layout."))
        source = (Path(workspace) / "index.html").read_text()
        selected = facts["Notes selected for this fix"]
        if not by_priority:
            finding, = selected
            assert selected[finding] == "The first screen clips the count." and "min-width" not in source
            assert not (Path(evidence) / "ben-390.png").is_file()
            notes = [dict(kind="visual", stories=[], finding=finding, screenshot="",
                          reason="The count fits at 390px.", wrong_or_lost_result=False,
                          wrong_result_why="The clipping is gone.")]
            return json.dumps(dict(stories=[], notes=notes, guide_path="", look_screenshot="",
                matches_approved_look=True, matches_approved_look_why="The first screen fits."))
        story = by_priority["must"]
        broken = "14 places" in source
        reason = "The count shows 14 places instead of 15." if broken else "Both doors see 15 places."
        results = [dict(story=story, outcome="works", screenshot="jo-390.png", defect="",
                        reason="Both doors can open the count." if broken else reason,
                        wrong_or_lost_result=False, wrong_result_why="The main screen loaded for both roles.")]
        notes = [dict(kind="untested", stories=[story], reason="Venue Wi-Fi was unavailable.", finding="",
                      wrong_or_lost_result=False, wrong_result_why="No venue result was observed.")]
        if broken:
            notes += [dict(kind="rough", stories=[story], reason=reason, finding="", wrong_or_lost_result=True,
                           wrong_result_why="The saved count shown to both people is wrong."),
                      dict(kind="rough", stories=[], reason="The local checks passed.", finding="",
                           wrong_or_lost_result=False, wrong_result_why="This was a test summary."),
                      dict(kind="visual", stories=[story], reason="Correction history shows raw timestamps.",
                           finding="", screenshot="jo-390.png", wrong_or_lost_result=False,
                           wrong_result_why="The right record is shown in an unreadable format."),
                      dict(kind="visual", stories=[story], reason="The main count matches the mock.",
                           finding="", screenshot="jo-390.png", wrong_or_lost_result=False,
                           wrong_result_why="The count fits and matches.")]
        else:
            assert set(selected.values()) == {
                "The count shows 14 places instead of 15.", "Correction history shows raw timestamps."}
            notes += [dict(kind="rough", stories=[story], reason="Both doors agree and dates read well.",
                           finding=ref, screenshot="jo-390.png", wrong_or_lost_result=False,
                           wrong_result_why="Both doors saw 15.") for ref in selected]
            assert "min-width" in source
            notes += [dict(kind="visual", stories=[story], reason="The first screen clips the count.", finding="",
                           screenshot="", wrong_or_lost_result=False, wrong_result_why="The count is correct."),
                      dict(kind="quality", stories=[story], reason="The heading could feel warmer.", finding="",
                           wrong_or_lost_result=False, wrong_result_why="Taste only.")]
        for row in notes:
            row.setdefault("screenshot", "")
        if optional := by_priority.get("should"):
            assert not (Path(workspace) / "export.csv").exists()
            results.append(dict(story=optional, outcome="broken", reason="There is no CSV download.",
                                screenshot="", defect="missing CSV", wrong_or_lost_result=False,
                                wrong_result_why="The live count is still available."))
        return json.dumps(dict(stories=results, notes=notes, guide_path="", look_screenshot="jo-390.png",
            matches_approved_look=True, matches_approved_look_why="Layout and headings match."))

    class Provider:
        def invoke(self, question, _started):
            raw = build_and_walk(question)
            return raw, "builder" if question["kind"] == "WORK" else "independent"

    from seldon.decisions import Waiting

    def wait(_):
        raise Waiting()

    with closing(Run.reopen(product, Provider(), wait)) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        assert builds == 4 and visits == [{"must", "should"}, {"must"}, set()]
        assert not run.store.records("lead2_chunk_review")
        state = tool("state", run=str(product))
        note = state["releaseNotes"]
        assert read_status()["releaseNotes"] == note
        assert note["works"][0]["text"].startswith("Both doors see 15 places.")
        item = next(row for row in note["items"] if row["label"] == "Not tested here")
        assert item["text"] == "Venue Wi-Fi was unavailable."
        assert state["waitingFor"]["subject"]["release"] == note["ref"]
        assert state["waitingFor"]["ask"]["proposal"].count(item["text"]) == 1
        assert "The local checks passed." not in state["waitingFor"]["ask"]["proposal"]
        assert "The heading could feel warmer." in state["waitingFor"]["ask"]["proposal"]
        assert "The count fits at 390px. (no screen proof)" in state["waitingFor"]["ask"]["proposal"]
        assert [o["label"] for o in state["waitingFor"]["ask"]["groups"][0]["options"]] == [
            "Accept as is", "Fix these", "Stop here", "Other"]
        assert read_status()["timeCost"]["phases"]["walk"]["rounds"] == 6
        with urlopen(urljoin(page, "walk"), timeout=5) as reply:
            html = reply.read().decode()
            assert item["text"] in html and "must · Door lead" in html
            assert "Left out of the release notes" in html and "The main checks already show what worked." in html
            assert "The local checks passed." in html
    c = tool("state", run=str(product))
    optional = next(item for item in c["releaseNotes"]["items"] if item["text"] == "There is no CSV download.")
    assert not optional["blocked"]
    tool("answer", run=str(product), request=c["waitingFor"]["request"], replyId="fix-csv",
         words=optional["id"], selections=[{"groupId": "round", "optionId": "revise"}])

    def read_reply(_):
        return frontdoor.read_answer(frontdoor.side(product) / "answer.json")

    with closing(Run.reopen(product, Provider(), read_reply)) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        assert builds == 5 and visits[-1] == {"should"}
        assert {row["text"] for row in tool("state", run=str(product))["releaseNotes"]["works"]} == {
            "Both doors see 15 places. Walked on an earlier build and unaffected by this fix.", "The CSV contains 15."}
        candidate = tool("state", run=str(product))["waitingFor"]["subject"]["candidate"]
        with urlopen(urljoin(page, f"walk-build/{candidate}"), timeout=5) as response:
            with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                assert "index.html" in archive.namelist()
                assert not any(name.startswith(".seldon/") for name in archive.namelist())
    browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
    check = '''
const assert = require('node:assert/strict');
const browser = require(process.argv[1]);
browser(process.argv[2], async ({page}) => {
  await page.getByRole('heading',{name:'Door count',exact:true}).waitFor();
  const story = page.locator('details.story').filter({hasText:'Take over the live count'});
  assert.equal(await story.evaluate(node => node.open), false);
  assert.equal(await page.getByText('What works',{exact:true}).evaluate(node => node.parentNode.open), false);
  await story.locator('summary').click();
  const image = story.getByRole('img');
  await image.waitFor();
  assert.equal(await image.evaluate(async img => { await img.decode(); return img.naturalWidth; }), 390);
  assert.match(await page.locator('body').textContent(), /Venue Wi-Fi was unavailable/);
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
    const running = await page.getByRole('link', {name:'Open in a new tab'}).getAttribute('href');
    await page.getByRole('button', {name:'Stop preview'}).click();
    await page.getByRole('button', {name:'Open this build'}).waitFor();
    await assert.rejects(fetch(running));
  }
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
