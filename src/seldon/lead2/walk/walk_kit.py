"""Use the run's own browser dependency only after an explicit install choice."""

import os
import shutil
from pathlib import Path
from tempfile import mkdtemp

from seldon.lead2.build import environment
from seldon.lead2.common import chat
from seldon.shared import desktop, processes, rule_hits


HELPER = Path(desktop.__file__).with_name("kit") / "browser.cjs"


def _npm():
    if os.name != "nt":
        return ["npm"]
    node = shutil.which("node")
    return [node, str(Path(node).parent / "node_modules/npm/bin/npm-cli.js")] if node else []


def browser(store, revision, needed, folder, settings):
    if not needed:
        return {}, ""
    probe = ("require(process.argv[1])('about:blank', () => {})"
             ".catch(e => process.exitCode = e.code === 'DRIVER_MISSING' ? 2 : 1)")
    result = processes.execute(["node", "-e", probe, str(HELPER)], folder, env=desktop.environment(settings))
    if result["executionStarted"] and not result["cleanupVerified"]:
        raise processes.UncertainCleanup(f"Verify browser probe cleanup in {folder} before resuming.")
    if result["exitCode"] == 0:
        return {}, ""
    if result["exitCode"] != 2:
        return {}, "Browser launch unverified. Try existing tools only. Report any UI checks left untested."
    choice = environment.walk_choice(store, revision, "walk:browser",
        "The walk needs Playwright for headless UI checks. Install playwright-core for this run only? "
        "It uses the existing Edge browser.", chat.options(
            ("install", "Install it now", "Download the browser driver into this run only."),
            ("field", "Skip UI checks", "Walk other interfaces and leave UI checks unverified.")))
    if choice["status"] == "other":
        return {}, "Owner direction (no installs): " + store.read(choice["reply"])["words"]
    if choice["status"] != "install":
        return {}, "Skip UI checks as requested. Exercise other interfaces."
    request = choice["request"]
    saved = next((row for _, _, row in store.records("lead2_walk_kit") if row["request"] == request), None)
    if not saved:
        root = Path(mkdtemp(prefix="walk-kit-", dir=store.cursor().scratch))
        command = _npm()
        if command:
            args = [*command, "install", "--global=false", "--prefix", str(root), "--ignore-scripts", "--no-save",
                    "--no-audit", "--no-fund", "--no-package-lock", "playwright-core"]
            result = processes.execute(args, root, timeout=rule_hits.REPLAY_SECONDS, silence_window=180,
                env=desktop.environment(dict.fromkeys(("TEMP", "TMP", "TMPDIR", "npm_config_cache"), str(root))),
                output_dir=root)
            saved = dict(request=request, root=str(root), exitCode=result["exitCode"],
                         executionStarted=result["executionStarted"], cleanupVerified=result["cleanupVerified"],
                         timeout=result["processControl"].get("timeoutReason"))
            rule_hits.replay_result(store, "lead2_walk_kit", saved, result, "walk:browser")
        else:
            saved = dict(request=request, root=str(root), exitCode=None, executionStarted=False, timeout=None)
            store.record("lead2_walk_kit", saved)
    if saved["executionStarted"] and not saved["cleanupVerified"]:
        raise processes.UncertainCleanup(f"Verify browser setup cleanup in {saved['root']} before resuming.")
    modules = Path(saved["root"]) / "node_modules"
    if saved["exitCode"] != 0 or not (modules / "playwright-core/package.json").is_file():
        why = {"ceiling": f"{rule_hits.REPLAY_SECONDS} s overall", "silence": "180 s without output"}.get(
            saved["timeout"], "driver unavailable")
        return {}, f"Skip UI checks. Playwright setup failed ({why}). Exercise other interfaces."
    return {"NODE_PATH": str(modules)}, ""
