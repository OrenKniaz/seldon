"""Exercise setup from WORK through independent launches on successive Git revisions."""

import json
import os
import re
import shutil
import subprocess
import time
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen

from mcp.server import MCPServer

from seldon.lead2.walk import preview
from seldon.shared import desktop, frontdoor, gitwork
from seldon.shared.owner_card_views import Views
from seldon.shared.store import Store


class Rounds:
    def __init__(self, folder, missing):
        self.data = folder / "shared input.txt"
        self.data.write_text("15")
        self.missing = missing
        self.total = 2 if missing else 4
        self.turns, self.builds, self.walks = [], [], []

    def build(self, workspace, execution, facts, prompt, answer):
        turn = len(self.turns) + 1
        if self.turns:
            assert (self.turns[-1] / "bundle.zip").exists()  # No pass yet.
            assert "MiB" in frontdoor.state(self.data.parent / "product")["disk"]
        lock = workspace / "client" / "package-lock.json"
        lock.parent.mkdir(exist_ok=True)
        lock.write_text(json.dumps({"version": 2 if turn == 4 else 1}))
        (workspace / "board.cjs").write_text("""
            const fs = require("fs"), path = require("path");
            const read = p => fs.readFileSync(p, "utf8");
            const stage = process.env.SELDON_PREPARED_DIR;
            const m = JSON.parse(read(path.join(stage, "manifest.json")));
            const lib = require(path.join(process.env.SELDON_RUNTIME_DIR, "counter.cjs"));
            if (lib.version !== require("./client/package-lock.json").version) throw Error("stale");
            const value = lib.read(m.readOnlyData[0]) + ":" + require("./turn.json");
            if (!process.env.PORT) console.log(value);
            else {
                const wide = !!process.argv[2];
                const server = require("http").createServer((req, res) => {
                    res.setHeader("Content-Security-Policy", "frame-ancestors 'none'");
                    res.end(wide ? "" : value);
                });
                server.listen(Number(process.env.PORT), wide ? "0.0.0.0" : process.env.HOST,
                              () => console.log(server.address().address));
            }
        """)
        (workspace / "turn.json").write_text(str(turn))
        info = facts["Runtime"]
        if turn in (1, 4):
            runtime = Path(subprocess.check_output(info["refresh"], cwd=workspace, text=True).strip())
        else:
            runtime = Path(info["path"])
            if self.missing:
                assert "missing" in prompt.lower() and "rebuild" in prompt.lower()
        if not runtime.exists():
            runtime.mkdir(parents=True)
            self.builds.append(runtime)
            (runtime / "counter.cjs").write_text(
                "exports.read = p => require('fs').readFileSync(p,'utf8');"
                f"exports.version = {json.loads(lock.read_text())['version']};")
        ready = Path(execution["prepared"])
        ready.mkdir(parents=True)
        (ready / "bundle.zip").write_bytes(bytes(1024 * 1024))
        (ready / "setup.log").write_text("test launch")
        (ready / "keep").mkdir()
        (ready / "keep" / "config").write_text("local")
        evidence = Path(execution["evidence"])
        evidence.mkdir(exist_ok=True)
        (evidence / "report.txt").write_text(str(turn))
        self.turns.append(ready)
        answer.update(launch_recipe="node board.cjs", data_paths=[str(self.data)])

    def launch(self, walker, execution, recipe):
        turn = len(self.turns)
        assert gitwork.git(walker.product, "rev-parse", "HEAD") == execution["candidate"]
        self.walks.append((walker.product, walker.target, execution["candidate"]))
        env = desktop.environment(execution["runtimeEnvironment"])
        value = subprocess.check_output(recipe.split(), cwd=walker.product, env=env, text=True).strip()
        assert value == f"15:{turn}"
        walker.record(f"round-{turn}", list(walker.nodes), observed=value, expected=f"15:{self.total}",
                      rechecked=[f"w3:round-{n}" for n in range(1, turn)])
        path = Path(env["SELDON_PREVIEW_RECIPE"])
        if turn in (1, self.total):
            path.write_text(json.dumps(dict(argv=["node", "untracked.cjs", "{port}"], ready="/")))
        if turn == self.total:
            again = subprocess.check_output(recipe.split(), cwd=walker.product, env=env, text=True).strip()
            walker.record("restart", list(walker.nodes), observed=again, expected=f"15:{turn}", phase="recovery")
            check = walker.checklist["Local runner"]["checkPreview"]
            rejected = subprocess.run(check, cwd=walker.target, env=env, capture_output=True)
            assert rejected.returncode and rejected.stderr
            argv = recipe.split()
            if self.missing:
                argv.append("127.0.0.1")  # The app ignores the requested host.
            path.write_text(json.dumps(dict(argv=argv, ready="/")))
            subprocess.run(check, cwd=walker.target, env=env, check=True)

    def delete_runtime(self):
        root = self.builds[0].resolve()
        assert root.parent == self.data.parent.resolve() / "workers/runtimes"
        shutil.rmtree(root)

    def verify(self, product, state):
        assert not (self.data.parent / "workers/builder").exists()
        assert len(self.walks) == self.total - self.missing and len(self.builds) == 2
        assert (self.builds[0] == self.builds[1]) == self.missing
        for i, (tree, evidence, candidate) in enumerate(self.walks, 1 + self.missing):
            assert not tree.exists() and (evidence / "findings" / f"round-{i}.txt").exists()
            assert json.loads((self.turns[i - 1] / "manifest.json").read_text())["candidate"] == candidate
        for i, ready in enumerate(self.turns, 1):
            assert (ready / "keep/config").read_text() == "local"
            assert (ready.parent / "findings/report.txt").read_text() == str(i)
            assert (ready / "setup.log").exists() and not (ready / "bundle.zip").exists()
            manifest = json.loads((ready / "manifest.json").read_text())
            assert manifest["readOnlyData"] == [str(self.data)]
            runtime = Path(manifest["runtime"])
            assert runtime == self.builds[int(i == 4)] and runtime.is_dir()
            assert manifest["hash"] == runtime.name
            # Even the first wave must launch after cleanup and a later lock change.
            if i == 1:
                tree = gitwork.admit(product, self.data.parent, manifest["candidate"])
                try:
                    env = desktop.environment(dict(SELDON_RUNTIME_DIR=str(runtime), SELDON_PREPARED_DIR=str(ready)))
                    assert subprocess.check_output(["node", "board.cjs"], cwd=tree, env=env).strip() == b"15:1"
                finally:
                    assert gitwork.remove_worktree(product, tree)
        assert self.data.read_text() == "15"
        view = Views(MCPServer("Prep"), frontdoor.opened, frontdoor.Refusal).state(str(product), None, None)
        assert state["disk"] == view["living"]["disk"]
        assert "MiB" in state["disk"] and f"{self.total} rounds" in state["disk"]
        with closing(Store(product, readonly=True)) as store:
            walks = store.records("lead2_walk")
            if not self.missing:
                rejected = walks[0][2]
                assert not rejected["launch"] and rejected["launchError"]
            scratch = Path(store.cursor().scratch)
        walk = frontdoor.display(product)["statusPage"] + view["card"]["preview"]
        script = """require('./src/seldon/shared/kit/browser.cjs')(process.argv[1], async ({page}) => {
            await page.locator('#walkHero form button').click();
            await page.waitForURL('**/walk-preview/*');
            console.log(page.url());
        })"""
        start = subprocess.check_output([desktop.NODE, "-e", script, walk],
                                        env=desktop.environment(), text=True).strip()
        try:
            with urlopen(start, timeout=5) as response:
                page = response.read()
            deadline = time.monotonic() + 50
            while b'http-equiv="refresh"' in page:
                if time.monotonic() > deadline:
                    raise TimeoutError("Preview did not reach a startup decision")
                time.sleep(.1)
                with urlopen(start, timeout=5) as response:
                    page = response.read()
            links = re.findall(rb'href="(http://127\.0\.0\.1:\d+)"', page)
            assert b"<iframe" not in page
            if self.missing:
                log, = scratch.glob("preview-*/startup.log")
                assert b"0.0.0.0" in log.read_bytes() and not links
            else:
                link, = links
                with urlopen(link.decode(), timeout=3) as response:
                    assert response.read() == b"15:4"
        finally:
            with urlopen(start + "/stop", data=b"", timeout=5):
                pass


class LegacyBoard:
    """A fresh launch alone misses a verification return inheriting pre-upgrade staging."""

    def __init__(self, folder):
        self.count = folder / "counter.txt"
        self.count.write_text("14")
        self.walks = 0

    def build(self, workspace, execution, facts, prompt, answer):
        if self.walks:
            # Only the external display changed. No new candidate, staging or recipe.
            self.count.write_text("15")
            answer.pop("launch_recipe")
            return
        (workspace / "board.cjs").write_text("""
            const root = process.env.SELDON_PREPARED_DIR;
            const count = require(require("path").join(root, "runtime.cjs"));
            if (process.argv[2]) {
                require("http").createServer((req, res) => res.end(count))
                    .listen(Number(process.argv[3]), process.argv[2]);
            } else console.log(count);
        """)
        if os.name == "nt":
            (workspace / "serve.ps1").write_text(
                'param($Port, $Data)\n'
                'Set-Content -LiteralPath $Data -Value "sample"\n'
                'node board.cjs 127.0.0.1 $Port\n')
        answer.update(launch_recipe="node board.cjs")

    def checkpoint(self, store):
        # Seed an old-format delivery on a real built candidate, before the first walk.
        from dataclasses import replace

        cursor = store.cursor()
        old = store.read(cursor.leadReturn)
        old.pop("runtime")
        ready = Path(cursor.scratch) / "build-evidence/legacy/ready"
        ready.mkdir(parents=True)
        (ready / "manifest.json").write_text(json.dumps({"candidate": cursor.candidate}))
        (ready / "runtime.cjs").write_text(
            f'module.exports = require("fs").readFileSync({json.dumps(str(self.count))}, "utf8");')
        old["prepared"] = str(ready)
        with store.transaction():
            store.cursor(replace(cursor, leadReturn=store.record("lead2_return", old)))

    def launch(self, walker, execution, recipe):
        self.walks += 1
        assert self.walks <= 2
        env = desktop.environment(execution["runtimeEnvironment"])
        value = subprocess.check_output(recipe.split(), cwd=walker.product, env=env, text=True).strip()
        if self.walks == 1:
            assert value == "14"
            argv = ["node", "board.cjs", "127.0.0.1", "{port}"]
            if os.name == "nt":
                argv = ["powershell.exe", "-NoProfile", "-File", str(walker.product / "serve.ps1"),
                        "-Port", "{port}", "-Data", "{data}/count.txt"]
            Path(env["SELDON_PREVIEW_RECIPE"]).write_text(json.dumps(dict(argv=argv, ready="/")))
        for phase in ("ordinary", "recovery"):
            walker.record(phase, list(walker.nodes), phase=phase, observed=value, expected="15",
                          failure="Check the stale external count again.")

    def reopen(self, store):
        from seldon.lead2.common import preparation

        (_, _, first), (_, _, second) = store.records("lead2_walk")
        assert first["candidate"] == second["candidate"]
        old, current = (store.read(row["source"]) for row in (first, second))
        scratch = Path(store.cursor().scratch)
        assert not (scratch / "builder").exists()
        view = Views(MCPServer("Preview"), frontdoor.opened, frontdoor.Refusal)
        card = view.state(str(store.project), None, None, detail=False)["card"]
        page = frontdoor.display(store.project)["statusPage"]
        with urlopen(page + card["preview"]) as response:
            assert response.status == 200
        with closing(preview.start(store.project, scratch, first["candidate"], first["launch"], old)) as app:
            env = desktop.environment(preparation.environment(current))
            command = current["launch_recipe"].split()
            assert subprocess.check_output(command, cwd=app.workspace, env=env).strip() == b"15"
            deadline = time.monotonic() + 10
            while not app.url() and app.process.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            assert app.url(), (app.folder / "startup.log").read_text()
            with urlopen(app.url(), timeout=3) as response:
                assert response.read() == b"15"
            if os.name == "nt":
                sample, = app.folder.glob("seldon-serve-*/count.txt")
                assert sample.read_text().strip() == "sample"
        assert store.cursor().decision == card["request"]
