"""Fresh Lead chat-to-browser journey through the actual kickoff URL and run database."""

import asyncio
import io
import json
import subprocess
import sys
import zipfile
from contextlib import closing
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import pytest

from shared.align_fixture import met

from seldon.shared import desktop, frontdoor
from seldon.lead2.store import SpecStore
from seldon.shared.run import Run
from seldon.shared.store import Store

pytestmark = pytest.mark.fast


from shared.align_fixture import approve_alignment, expanding, expansion, understanding


def test_kickoff_page_follows_the_plan_and_keeps_a_replay(tmp_path, monkeypatch, status_process):
    """The same URL shows the revisions through B without exposing a chat mutation route.

    The chat journey alone misses stale evidence in the browser: a repaired check
    can show an old failure or disappear from the story and result links.
    """
    product = tmp_path / "door"
    mock = "<main><h1>15 places</h1><p>Safe handoff</p></main>"
    idea = "# Keep one shared door count while the door\n\nMara here. Keep one shared door count. I want either door to take over safely."
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)  # Drive the controller in-process.
    app = frontdoor.server(lambda: {})

    def tool(name, **args):
        result = asyncio.run(app.call_tool(name, args))
        assert not result.is_error, result
        return result.structured_content or json.loads(result.content[0].text)

    def provider(question):
        if question["kind"] == "LEAD2-REQUIRED-PROOF":
            return json.dumps(dict(required=list(question["facts"]["Promises"])))
        answer = {"reason": "Keep handoffs safe"}
        redraw = "Mockups shown, to redraw with the owner's reply" in question["facts"]
        if redraw:
            assert "Like Bold with the count first" in question["facts"]["Owner's look reply"]
        if question["kind"] == "LEAD2-ALIGN":
            if expanding(question):
                return json.dumps({"answer": expansion()})
            revised = "The current lead" in str(question["facts"].get("Recorded product answers", {}))
            lead = question["facts"]["Product understanding"]["walks"]["roles"][0]["id"] if revised else "lead"
            answer.update(product_name="Door count", idea_headline="I want either door to take over safely.",
                          size="medium", size_reason="Several doors and handoffs",
                          questions=[] if revised else [dict(
                              question="Who can close the shift?", recommended="Either lead",
                              recommended_means="Either lead can close.", alternative="The current lead",
                              alternative_means="Only the current lead can close.")],
                          in_scope=["Share the live count"], owner_person=lead)
            if not revised:
                answer.update(
                    person=[{"ref": "recipient", "name": "Jo", "role": "Receives Mara's reports without signing in"},
                            {"ref": "lead", "name": "Mara", "role": "Door lead"}],
                    story=[{"ref": "handoff", "story": "Take over the live count"},
                           {"ref": "export", "story": "Download the count"},
                           {"ref": "poster", "story": "Print a wall poster"}],
                    link=[{"source": "brief", "targets": ["handoff", "export", "poster"]},
                          {"source": "lead", "targets": ["handoff", "export"]}])
            mapped = dict(roles=[dict(id=lead, label="Door lead")], moments=[],
                          tiles=[dict(id="count", role=lead, moment="normal",
                                      label="Take over from the other door and read the shared count")],
                          links=[], gaps=[], outOfScope=[])
            answer = understanding(answer, mapped=mapped)
        elif question["kind"] == "LEAD2-STACK":
            answer["stack"] = [{"ref": "local", "decision": "Host on the venue laptop",
                                "reason": "Keep the handoff available on the private Wi-Fi", "words": idea}]
        elif question["kind"] == "LEAD2-SPEC":
            stories = {text: next(line.split("]")[0][1:] for line in
                                  question["facts"]["Current proposal"].splitlines() if text in line)
                       for text in ("Take over the live count", "Download the count", "Print a wall poster")}
            assert any("The current lead" in row for row in question["facts"]["Owner-settled choices"])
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
                link=[{"source": stories["Take over the live count"], "targets": ["count"]},
                      {"source": "count", "targets": ["ledger", "verify", "swap"]},
                      {"source": stories["Download the count"], "targets": ["download"]},
                      {"source": "download", "targets": ["csv"]}],
                build_order=[dict(outcome="Safe handoff", stories=[stories["Take over the live count"]]),
                             dict(outcome="CSV export", stories=[stories["Download the count"],
                                                                 stories["Print a wall poster"]])],
                screens=[dict(id="main", stories=[stories["Take over the live count"]],
                              html=mock if redraw else "<main><h1>Safe handoff</h1><p>15 places</p></main>")],
                screen_css="h1{color:var(--ink)}",
                mockups=[dict(id="quiet", label="Quiet", means="Count first", css="--ink:black;"),
                         dict(id="refined", label="Refined", means="Room to read", css="--ink:navy;"),
                         dict(id="bold", label="Bold", means="Handoff first",
                              css="--ink:maroon;")],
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

    # A saved vision from an older planner can have a null name. Keep both projects accessible.
    with closing(Store(tmp_path / "other")) as store, store.transaction():
        vision = store.record("vision", {"answer": {"product_name": None}})
        store.cursor(replace(store.cursor(), vision=vision))
    listing = read_home()
    assert "Another venue" in listing and "Keep one shared door count" in listing
    assert '<span>you</span>' in listing and "Keep its door count separate." in listing
    with urlopen(page, timeout=5) as response:
        assert 'href="proof"' in response.read().decode()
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
        tool("answer", run=str(product), request=decision["request"], replyId=decision["request"],
             selections=[{"groupId": group, "optionId": option}, *extra])

    with closing(Run.reopen(product, provider, lambda request: frontdoor.delivery(product, request))) as run:
        with urlopen(page, timeout=5) as response:
            assert 'href="walk"' in response.read().decode()
        with urlopen(urljoin(page, "walk"), timeout=5) as response:
            assert 'href="proof"' in response.read().decode()
        assert read_status()["idea"]["text"] == idea
        assert read_status()["idea"]["label"] == "Keep one shared door count while the door"
        initial = revision()
        assert revision() == initial
        run.step()
        align = read_status()
        with urlopen(page, timeout=5) as response:
            heading = response.read().decode().split("<h1", 1)[1].split("</h1>", 1)[0]
            assert align["idea"]["label"] in heading
        assert revision() != initial
        assert align["frames"][-1]["activity"] == "Waiting on you"
        assert align["trace"][str(align["frames"][-1]["revision"])] == []
        now = read_home().split('id="now"', 1)[1].split('id="earlier"', 1)[0]
        assert now.index("Keep one shared door count") < now.index("Another venue")
        assert now.index('class="featured"') < now.index('class="project"')
        current, other = sidebar_links(page)
        assert current == (f'../{page.rstrip("/").split("/")[-1]}/',
                           "Door count · Waiting on you", "page")
        assert other[1:] == ("Another venue · Planning", None)
        linked = urljoin(page, other[0])
        assert linked == opened["statusPage"]
        assert sidebar_links(linked)[1] == (*other[:2], "page")
        assert "Where should the count be shown?" not in [
            g["question"] for g in tool("state", run=str(product))["waitingFor"]["ask"]["groups"]]
        browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
        subprocess.run(["node", "-e", """
require(process.argv[1])(process.argv[2], async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  const assert = require('node:assert/strict');
  const state = await page.request.get(process.argv[2]+"state.json").then(r=>r.json());
  const frame = state.frames.at(-1);
  const ids = state.stories[frame.revision].map(s=>s.id).sort();
  await page.locator('[data-map=ring]').press('Enter');
  await page.locator('#map .node').first().press('Enter');
  assert.ok(await page.locator('dialog').isVisible());
  await page.locator('dialog summary').first().press('Enter');
  const selected = await page.locator('dialog [data-proof]:visible').getAttribute('data-proof');
  await page.locator('dialog [data-proof]:visible').press('Enter');
  assert.equal(await page.locator('[data-story][open]').getAttribute('data-story'),selected);
  assert.equal(await page.locator('path.hot').getAttribute('data-arc'),selected);
  assert.deepEqual(await page.locator('[data-story]').evaluateAll(rows=>rows.map(r=>r.dataset.story).sort()),ids);
  await page.locator('.logo').click();
  await page.locator('.featured path').first().waitFor();
  assert.deepEqual(await page.locator('.featured path').evaluateAll(rows=>rows.map(r=>r.dataset.arc).sort()),ids);
  await page.locator('.featured').press('Enter');
  assert.equal(page.url(),process.argv[2]);
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), page], check=True, timeout=90)
        reply("q1", "o2")
        assert run.step() == "ALIGN"
        working = read_status()
        assert not working["waiting"] and working["frames"][-1]["activity"].startswith("Planning round")
        assert run.step() == "A"
        approve_alignment(run, lambda option: reply(option=option))
        run.step()
        run.step()
        stack = read_status()["frames"][-1]
        assert stack["stage"] == 2 and stack["activity"] == "Waiting on you" and stack["detail"] == "Stack"
        assert read_status()["waiting"]["gate"] == "Stack"
        reply()
        run.step()
        run.step()
        subprocess.run(["node", "-e", """
require(process.argv[1])(process.argv[2], async ({page}) => {
  const assert = require('node:assert/strict');
  for (const [label, color] of [
    ['Quiet', 'rgb(0, 0, 0)'], ['Refined', 'rgb(0, 0, 128)'], ['Bold', 'rgb(128, 0, 0)']
  ]) {
    const heading = page.frameLocator(`iframe[title="${label} · Door count"]`).getByText('Safe handoff', {exact:true});
    await heading.waitFor();
    assert.equal(await heading.evaluate(node => getComputedStyle(node).color), color);
  }
  await page.getByRole('checkbox', {name:'Refined'}).uncheck();
  const pair = page.locator('#mockOptions iframe:visible');
  assert.equal(await pair.count(), 2);
  const [left, right] = await Promise.all([pair.first().boundingBox(), pair.last().boundingBox()]);
  assert.ok(left.x < right.x && left.y === right.y);
  const opened = page.waitForEvent('popup');
  await page.getByRole('link', {name: 'Open full size Bold · Door count'}).click();
  const tab = await opened;
  const title = tab.frameLocator('iframe').getByText('Safe handoff', {exact:true});
  await title.waitFor();
  assert.deepEqual(await title.evaluate(el => {
    const win = el.ownerDocument.defaultView;
    return [win.innerWidth, win.innerHeight, win.getComputedStyle(el).color];
  }), [1440, 900, 'rgb(128, 0, 0)']);
  await tab.close();
  assert.equal(await page.locator('#mockOptions iframe:not([sandbox])').count(),0);
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), page], check=True, timeout=90)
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
        assert len(promises) == 1  # A visual revision cannot add a second copy of the promise.
        offered = read_status()
        frames = offered["frames"]
        assert {0, 1, 3, 4, 5} <= {frame["stage"] for frame in frames}
        assert frames[-1]["activity"] == "Waiting on you" and frames[-1]["detail"] == "Approve the plan at B"
        assert any("The current lead" in row for row in offered["understanding"]["settled"])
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
        reply(extra=[{"groupId": "delivery-1", "optionId": "show"}])
        run.step()
        approved, build = read_status()["frames"][-2:]
        assert approved["activity"] == "Plan approved at B" and approved["stage"] == 5
        assert build["activity"] == "Ready to build" and build["chunk"] == "Wave 1 · Safe handoff"
        assert any(label.endswith(" · Building") and active == "page"
                   for _, label, active in sidebar_links(page))
        now, _, earlier = read_home().partition('id="earlier"')
        assert "Keep one shared door count" in now and "Keep one shared door count" not in earlier
        assert 'class="featured"' in now and build["chunk"] in now

    # Checking links alone misses a disabled Missing card still occupying the sidebar.
    (tmp_path / "other").rename(tmp_path / "moved")
    with urlopen(page, timeout=5) as response:
        assert "Another venue" not in response.read().decode()
    status_process()
    reopened = tool("state", run=str(product))
    assert reopened["statusPage"] == page and reopened["statusHome"] == home
    assert read_status()["frames"][-1] == build
    subprocess.run(["node", "-e", """
const assert = require('node:assert/strict');
require(process.argv[1])(process.argv[2], async ({page,errors}) => {
  const state = await page.request.get(process.argv[2]+"state.json").then(r=>r.json());
  await page.locator('[data-map=ring][aria-pressed=true]').waitFor();
  await page.locator('[data-map=skeleton]').press("Enter");
  const ids = state.stories[state.frames.at(-1).revision].map(s=>s.id).sort();
  assert.deepEqual(await page.locator('.leaf[data-kind=story]').evaluateAll(r=>r.map(s=>s.dataset.id).sort()),ids);
  assert.deepEqual(errors,[]);
}).catch(error=>{ console.error(error); process.exitCode=1; });
""", str(browser), page], check=True, timeout=90)
    earlier = read_home().split('id="earlier"', 1)[1]
    assert "Another venue" in earlier and "Missing" in earlier
    assert all("Another venue" not in label for _, label, _ in sidebar_links(page))


    def reviewed_build(question):
        kind, execution = question["kind"], question["execution"]
        if kind == "WORK":
            workspace = Path(execution["cwd"])
            assert mock in (workspace / ".seldon/design/approved-mock.html").read_text(encoding="utf-8")
            from seldon.shared.providers import render_question

            prompt = render_question(question)[0]
            context = Path(execution["evidence"]).with_name("context")
            assert str(context) in prompt and "Swap leads while the door is busy" in prompt
            assert "Lose Wi-Fi just before the swap" in (context / "tests.json").read_text(encoding="utf-8")
            if "Export the closed night" in prompt:
                (workspace / "count.csv").write_text("count\n15\n", encoding="utf-8")
            else:
                count = 15 if "Repair records" in question["facts"] else 14
                (workspace / "index.html").write_text(f"<h1>{count} places</h1>", encoding="utf-8")
            (workspace / "TRY.md").write_text("Open index.html and read the live count.", encoding="utf-8")
            return json.dumps(dict(outcome="done", outcomes=met(question["facts"], "Read index.html")))
        assert kind == "LEAD2-W3"
        from shared.w3_fixture import Walker

        walker = Walker(question)
        file = walker.target / "findings/handoff.cjs"
        file.write_text("""
const fs = require('node:fs'), http = require('node:http'), {once} = require('node:events');
const assert = require('node:assert/strict');
const [kit, product, shot] = process.argv.slice(2);
async function run() {
  const server = http.createServer((request, response) => {
    if (request.url === '/index.html') response.end(fs.readFileSync(product + '/index.html'));
    else response.writeHead(404).end();
  });
  server.listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    await require(kit)(`http://127.0.0.1:${server.address().port}/index.html`, async ({page}) => {
      await page.screenshot({path: shot});
      const handoff = await page.context().browser().newContext({offline: true});
      const incoming = await handoff.newPage();
      await assert.rejects(incoming.goto(page.url()));
      await handoff.setOffline(false);
      await incoming.goto(page.url());
      const count = await page.getByRole('heading').textContent();
      assert.equal(await incoming.getByRole('heading').textContent(), count);
      process.stdout.write(JSON.stringify([count, await incoming.getByRole('heading').textContent()]));
    });
  } finally {
    server.close();
    server.closeAllConnections();
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
""", encoding="utf-8")
        shot = "findings/handoff.png"
        seen, incoming = json.loads(subprocess.check_output(
            ["node", str(file), str(browser), str(walker.product), str(walker.target / shot)],
            env=desktop.environment(execution["runtimeEnvironment"]), text=True, timeout=90))
        visits, = file.parent.glob("browser-visits-*.json")
        assert json.loads(visits.read_bytes())[0]["url"].endswith("/index.html")
        for ref, promise in walker.checklist["nodes"].items():
            if promise.get("result") == "See the same count":
                walker.record("handoff", walker.scenarios(ref), observed=seen, expected="15 places",
                              failure="Handoff changed the count", replay="findings/handoff.cjs",
                              screenshots=[shot], modules=["index.html", "absent.js"])
                if seen == "15 places":
                    walker.record("incoming", walker.scenarios(ref), phase="recovery", observed=incoming,
                                  expected="15 places", modules=["index.html"])
        return json.dumps(walker.save())

    with closing(Run.reopen(product, reviewed_build, None)) as run:
        first = run.run()
        state = tool("state", run=str(product))
        checkpoint = state["waitingFor"]
        assert checkpoint["gate"] == "Walk decision"
        proof = read_status()["proof"]
        assert proof["candidate"] == first.candidate and "Open index.html" in proof["guide"]
        # A digest can exist while the card points at a different wave or the screenshot is orphaned.
        with monkeypatch.context() as cards:
            cards.setenv("SELDON_ON", "cards")
            reply_card = asyncio.run(frontdoor.server().call_tool("state", dict(run=str(product))))
            first_index = reply_card.structured_content["living"]["evidenceIndex"]
            assert first_index == proof["evidenceIndex"]
        download = urljoin(page, f"walk-build/{first.candidate}")
        assert download in tool("state", run=str(product), full_spec=True)["waitingFor"]["ask"]["proposal"]
        with urlopen(download, timeout=5) as response, zipfile.ZipFile(io.BytesIO(response.read())) as archive:
            assert archive.read("index.html") == b"<h1>15 places</h1>"
            assert "count.csv" not in archive.namelist()
        tool("answer", run=str(product), request=first.decision, replyId="handoff-tried",
             selections=[{"groupId": "round", "optionId": "continue"}])
    with closing(Run.reopen(product, reviewed_build, lambda _: frontdoor.read_answer(
            frontdoor.side(product) / "answer.json"))) as run:
        assert run.run().state == "C", run.store.records("lead2_fault")
        # The working-state journey misses large call histories while release approval is open.
        current = tool("state", run=str(product))
        assert "calls" not in current and "approvedSpec" not in current and "releaseNotes" not in current
        state = tool("state", run=str(product), full_spec=True)
        short, detailed = current["waitingFor"], state["waitingFor"]
        assert state["calls"] and short["request"] == detailed["request"]
        assert short["subject"] == detailed["subject"] and short["ask"]["groups"] == detailed["ask"]["groups"]
        assert "recordedProposal" not in short and detailed["ask"]["proposal"] not in str(short)
        assert read_status()["releaseNotes"] == state["releaseNotes"]
        assert "field-managed-login" in state["releaseNotes"]["ownerFieldChecks"]
        assert short["ask"]["proposal"].splitlines()[0] in read_home()
        proof = read_status()["proof"]
        assert any(m["path"] == "index.html" for row in proof["checks"].values() for m in row["modules"])
        assert "absent.js" not in str(proof["checks"])
        assert {story["status"] for story in proof["stories"].values()} == {"passed", "unexercised"}
        assert any("missing tests" in gap for gap in proof["gaps"])
        offer = state["waitingFor"]["ask"]
        assert "Seldon recommends resolving" in offer["proposal"]
        expected = next(line for line in offer["proposal"].splitlines() if "See the same count" in line)
        assert "passed" in expected and "Handoff changed the count" not in expected
        assert {option["label"] for option in offer["groups"][0]["options"]} == {
            "Accept anyway", "Change the app", "Stop here", "Other"}
        subprocess.run(["node", "-e", """
const base = process.argv[2];
require(process.argv[1])(base + 'walk', async ({page}) => {
  const assert = require('node:assert/strict');
  page.setDefaultTimeout(5000);
  const proof = await page.request.get(base+'state.json').then(r=>r.json()).then(s=>s.proof);
  const id = Object.keys(proof.stories).find(id=>proof.stories[id].status==='passed');
  const promise = proof.stories[id].promises[0];
  const check = proof.checks[promise];
  const download = page.locator('.try a[href^="walk-build/"]');
  assert.equal(await download.getAttribute('href'), 'walk-build/'+proof.candidate);
  assert.equal(await page.locator('form,textarea').count(),0);
  await page.locator('#release > summary').click();
  const index = page.locator('#release').getByRole('link', {name:'Wave evidence'});
  await index.click();
  assert.match(await page.locator('body').innerText(), /Observed 15 places/);
  assert.doesNotMatch(await page.locator('body').innerText(), /Handoff changed the count/);
  await page.getByRole('link', {name:'Wave 1', exact:true}).click();
  assert.equal(page.url().split('#')[0], new URL(process.argv[3], base).href.split('#')[0]);
  const failed = page.locator('li').filter({hasText:'Handoff changed the count'}).first();
  await failed.getByRole('link', {name:/Screenshot/}).click();
  await page.waitForFunction(() => document.querySelector('img')?.naturalWidth > 0);
  await page.goto(base + 'proof');
  const handoff = page.locator('[data-story="'+id+'"]');
  await handoff.locator('summary').first().press('Enter');
  assert.equal(await page.locator('path.hot').getAttribute('data-arc'),id);
  assert.equal(await page.locator('path.working').count(),1);
  assert.equal(await page.locator('#gaps').count(),1);
  const result = handoff.locator('[data-promise="'+promise+'"]');
  await result.locator(':scope > summary').click();
  const repair = result.locator('.repair');
  await repair.locator('summary').click();
  for (const ref of [check.repair.check,check.repair.verified]) {
    const link = repair.locator('a[href="walk-check/'+ref+'/"]');
    assert.ok((await page.request.get(new URL(await link.getAttribute('href'),base).href)).ok());
  }
  const frame = check.frames.find(f=>f.stories.includes(id));
  const image = result.locator('a[href="walk-shot/'+encodeURIComponent(frame.artifact)+'"]');
  await image.click();
  await page.waitForFunction(()=>document.querySelector('img')?.naturalWidth>0);
  await page.goto(base+'proof#'+id);
  await result.locator(':scope > summary').click();
  const saved = result.locator('a[href="walk-check/'+check.receipt+'/"]').first();
  await saved.click();
  assert.equal(page.url(),base+'walk-check/'+check.receipt+'/');
  assert.ok((await page.locator('body').innerText()).includes(check.reason));
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), page, first_index], check=True, timeout=90)
        digest = read_status()["proof"]["digest"]
        with urlopen(urljoin(page, digest), timeout=5) as response:
            assert "Walk digest" in response.read().decode()
        candidate = state["waitingFor"]["subject"]["candidate"]
        with urlopen(urljoin(page, f"walk-build/{candidate}"), timeout=5) as response:
            with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                assert archive.read("index.html") == b"<h1>15 places</h1>"
        tool("answer", run=str(product), request=state["waitingFor"]["request"], replyId="owner-tried",
             selections=[{"groupId": "round", "optionId": "approve"}])
    with closing(Run.reopen(product, reviewed_build, lambda _: frontdoor.read_answer(
            frontdoor.side(product) / "answer.json"))) as run:
        assert run.run().state == "ACCEPTED"
    assert tool("state", run=str(product))["outcome"]["acceptedByPerson"] is True
    assert "choice" not in read_status()["proof"]
    neighbor = tool("start", dream="Keep the doors in sync.", folder=str(tmp_path / "next"))
    assert all("Door count" not in label for _, label, _ in sidebar_links(neighbor["statusPage"]))
    assert "Door count" in read_home().split('id="earlier"', 1)[1]

    # The same listener also handles a new venue written by a newer controller.
    page = neighbor["statusPage"]
    with urlopen(page + "walk", timeout=5) as response:
        assert 'href="proof"' in response.read().decode()
    with urlopen(page + "state.json", timeout=5) as response:
        initial = json.load(response)
        assert initial["releaseNotes"] is None
        assert initial["idea"]["label"] == "New plan"

    with closing(Store(tmp_path / "next")) as store, store.transaction():
        store.record("transition", {"input": store.cursor().state, "next": "L2-FUTURE", "unit": None})
    with urlopen(page + "state.json", timeout=5) as response:
        state = json.load(response)
    future = next(frame for frame in state["frames"] if frame["activity"] == "L2-FUTURE")
    assert "deliveryTrace" not in future
    assert state["proof"] is None
