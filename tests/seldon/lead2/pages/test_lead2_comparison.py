"""C14/C26: a notification and a plausible total can both conceal a broken comparison."""

import json
import re
import struct
import subprocess
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import urlopen

from shared.align_fixture import expanding, expansion, met, understanding
from shared.w3_fixture import Walker
from seldon.lead2.pages import status_page
from seldon.shared import desktop
from seldon.shared.decisions import Waiting
from seldon.shared.run import Run


def test_fresh_lead_comparison_evidence(tmp_path, status_process):
    """The old handoff never compared the chart or followed a failed check to its own image."""
    labels = ["Counter", "Summary", "History"]
    product = tmp_path / "counts"
    recipe = dict(page="compare.html", current=12, previous=5, difference=7)
    # Each view starts at a tie. A reversed subtraction and a stale plot are invisible there.
    ui = """
    <style>body{min-height:1800px;font:24px sans-serif}header{position:fixed;right:10px}
    @media(max-width:500px){main{margin-top:100vh}}</style>
    <header>Counts</header><input value="5" type="number"><button>Compare</button>
    <div role="status"></div><main></main>
    <script>
    document.querySelector('button').onclick = () => {
      const n = Number(document.querySelector('input').value);
      document.querySelector('[role=status]').textContent = 'Success';
      document.querySelector('main').innerHTML = ['Counter','Summary','History'].map((name,i) =>
        '<section><h2>'+name+'</h2>Current '+n+' vs previous 5. Change <output>'+
        (i===1 ? 5-n : n-5)+'</output><br><svg width="200" height="44">'+
        [n,5].map((v,k)=>'<rect y="'+22*k+'" height="18" width="'+(i===2?0:v*10)+'"/>').join('')+
        '</svg></section>').join('');
    };
    </script>"""
    replay = """
    const [kit, current] = process.argv.slice(2);
    // The W3 supervisor, not a standalone deadline, governs both startup and the check.
    const deadline = 1;
    const compare = ({url}) => require(kit+'/browser.cjs')(url, async ({page,shot}) => {
      const read = async () => {
        await page.getByRole('button').click();
        return page.locator('section').evaluateAll(rows => rows.map(row => [
          row.querySelector('h2').textContent, Number(row.querySelector('output').value),
          ...Array.from(row.querySelectorAll('rect'), bar => bar.getBoundingClientRect().width / 10)]));
      };
      const tie = await read();
      await page.getByRole('spinbutton').fill(current);
      const results = await read();
      await shot('comparison');
      const visible = await page.locator('output').first().evaluate(el =>
        el.getBoundingClientRect().top < innerHeight);
      console.log(JSON.stringify([tie, results, await page.locator('[role=status]').textContent(), visible]));
    }, {deadline, viewports:[{width:390,height:844},{width:1280,height:800}]});
    require(kit+'/serve.cjs')(['node','server.cjs'], compare, {deadline, preview:true})
      .catch(e => {console.error(e); process.exitCode = 1});
    """

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            return dict(answer=expansion() if expanding(q) else understanding(dict(
                reason="Compare counts", product_name="Counts", size="small", size_reason="One page",
                person=[dict(ref="lead", role="Lead")],
                story=[dict(ref="compare", story="Compare counts"), dict(ref="read", story="Read the counter")],
                link=[dict(source=key, targets=["compare", "read"]) for key in ("lead", "brief")])))
        if kind == "LEAD2-SPEC":
            return dict(answer=dict(reason="Check each view",
                promise=[dict(ref=name, action="Compare counts", result=name, not_met_if="Wrong change or bars")
                         for name in labels],
                check=[dict(ref="read"+name, action="Read "+name, expected="Signed change and matching bars")
                       for name in labels],
                link=[dict(source="s1", targets=labels), dict(source="s2", targets=["Counter"])]
                     + [dict(source=n, targets=["read"+n]) for n in labels],
                build_order=[dict(outcome="Comparison", stories=["s1", "s2"])]))
        if kind == "REVIEW":
            return dict(answer=dict(reason="Review", findings="Ready."))
        if kind == "WORK":
            cwd = Path(q["execution"]["cwd"])
            (cwd / recipe["page"]).write_text(ui)
            (cwd / "server.cjs").write_text("""
                const app = require('node:fs').readFileSync('compare.html');
                require('node:http').createServer((req,res) => res.end(app))
                  .listen(Number(process.env.PORT), '127.0.0.1');
            """)
            (cwd / "TRY.md").write_text("Open compare.html and compare counts.")
            return dict(outcome="done", outcomes=met(facts, "Open compare.html"), launch_recipe=json.dumps(recipe))
        if kind == "LEAD2-LOOK":
            assert q["images"]
            return dict(findings=[])
        assert kind == "LEAD2-W3"
        walk = Walker(q)
        assert len(walk.steps) == len(labels), "The tester was asked to read the same counter twice"
        case = json.loads(walk.checklist["Local runner"]["startRecipe"])
        env = q["execution"]["runtimeEnvironment"]
        script = walk.target / "findings/compare.cjs"
        script.write_text(replay)
        tie, results, toast, visible = json.loads(subprocess.check_output([
            desktop.NODE, str(script), env["SELDON_WALK_KIT"], str(case["current"])],
            cwd=walk.product, env=desktop.environment(env), timeout=90))
        assert toast == "Success" and all(row[1] == 0 for row in tie)
        expected = [case["difference"], case["current"], case["previous"]]
        for name, *values in results:
            scenarios = [key for key, node in walk.nodes.items() if node["action"] == "Read "+name]
            walk.record(name, scenarios, observed=values, expected=expected, replay="findings/compare.cjs",
                        failure=f"{name} change {values[0]}, bars {values[1:]}",
                        screenshots=["findings/comparison-1280.png"])
            if name == "Counter" and not visible:
                walk.record("phone", scenarios, observed=visible, expected=True,
                            replay="findings/compare.cjs",
                            failure="Compare leaves the new count below the screen.",
                            screenshots=["findings/comparison-390.png"])
                walk.ledger["findings"][-1].update(severity="Standard", mustFix=False)
        return walk.save()

    def owner(item):
        if item["gate"] == "C":
            raise Waiting()
        return dict(request=item["request"], replyId=item["request"], selections=[
            dict(groupId=g["id"], optionId=g["default"]) for g in item["ask"]["groups"]
            if item["gate"] != "A" or g["id"] == "round"])

    with closing(Run(product, tmp_path / "workers", "Compare counts.", {},
                     lambda q: json.dumps(provider(q)), owner)) as run:
        page = status_page.links(product)["statusPage"]
        while not run.store.records("lead2_walk"):
            run.step()
        with urlopen(page + "state.json", timeout=5) as response:
            proof = json.load(response)["proof"]
        comparison, counter = sorted(proof["stories"].values(), key=lambda s: -len(s["promises"]))
        assert comparison["status"] == "failed" and counter["status"] == "passed"
        faults = [item for item in proof["notes"]["items"] if item.get("mustFix")]
        assert faults and all(any(item["symptom"] in line for line in proof["card"]["lead"])
                              for item in faults)
        with urlopen(urljoin(page, "../"), timeout=5) as response:
            assert proof["card"]["lead"][0] in response.read().decode()
        checks = {row["label"]: row for row in proof["checks"].values()}
        # The same observation must reach both features, even though only one action was assigned.
        shared = checks["Counter"]
        assert {s["story"] for s in shared["scenarios"].values()
                if s["receipt"] == shared["receipt"]} == proof["stories"].keys()
        assert proof["notes"]["checksRun"] == len(labels), "The walk counted a shared reading twice"
        assert {key: row["status"] for key, row in checks.items()} == {
            "Counter": "passed", "Summary": "failed", "History": "failed"}
        assert "change -7" in checks["Summary"]["reason"]
        assert "bars [0, 0]" in checks["History"]["reason"]
        with urlopen(page + proof["evidenceIndex"], timeout=5) as response:
            index = response.read().decode()
        assert "Summary change -7" in index and "History change 7, bars [0, 0]" in index
        phone, = set(re.findall('href="([^"]*comparison-390.png)"', index))
        with urlopen(urljoin(page + proof["evidenceIndex"], phone + "?image=1"), timeout=5) as response:
            assert struct.unpack(">II", response.read(24)[16:]) == (390, 844)
        shot = next((tmp_path / "workers/walk").glob("*/findings/comparison-1280.png"))
        assert struct.unpack(">II", shot.read_bytes()[16:24]) == (1280, 800)

        # Open the exact build behind the findings, served on the port supplied by Seldon.
        assert proof["launch"], "The owner cannot start the preview of the tested build"
        preview = page + "walk-preview/" + proof["candidate"]
        with urlopen(preview, b"", timeout=15) as response:
            body = response.read().decode()
        try:
            deadline = time.monotonic() + 20
            while 'http-equiv="refresh"' in body and time.monotonic() < deadline:
                time.sleep(0.25)
                with urlopen(preview, timeout=5) as response:
                    body = response.read().decode()
            link = re.search(r'href="(http://127[.]0[.]0[.]1:[0-9]+/?)"', body)
            assert link, "The running build never became available"
            with urlopen(link[1], timeout=5) as response:
                assert response.read().decode().splitlines() == ui.splitlines()
        finally:
            urlopen(preview + "/stop", b"", timeout=10).close()
