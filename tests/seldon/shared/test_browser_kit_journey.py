"""C14/C26: distinguish a failed browser check from a passing local user path."""
import pytest

from seldon.shared import desktop, gitwork, processes
from seldon.lead2.walk.replay import RUNNER

CHECK = r"""
const assert = require('node:assert/strict');
const http = require('node:http');
const {execFileSync} = require('node:child_process');
const {once} = require('node:events');
const browser = require('../kit/browser.cjs');
const mouseArea = () => process.platform !== 'win32' ? '' : execFileSync('powershell', ['-NoProfile', '-Command',
  `Add-Type 'using System.Runtime.InteropServices; public class Clip { public struct Box { public int L, T, R, B; }
   [DllImport("user32.dll")] public static extern bool GetClipCursor(out Box box); }';
   $box = New-Object Clip+Box; [void][Clip]::GetClipCursor([ref]$box); "$($box.L) $($box.T) $($box.R) $($box.B)"`]).toString();
async function journey() {
  const server = http.createServer((request, response) => {
    response.setHeader('Content-Type', 'text/html');
    response.end(`<button onclick="this.textContent='Saved'">Save</button>
      <canvas width=300 height=200 onclick="this.requestPointerLock()"
        onmousemove="if (document.pointerLockElement) this.title = Number(this.title) + event.movementX"></canvas>`);
  }).listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const url = `http://127.0.0.1:${server.address().port}/settings`;
    let instance;
    const run = (check, helper = browser) => helper(url, async ({page}) => {
      instance = page.context().browser();
      return check(page);
    });

    assert.equal(await run(async page => {
      await page.getByRole('button', {name: 'Save'}).click();
      return page.getByRole('button').textContent();
    }), 'Saved');
    assert.equal(instance.isConnected(), false);

    // A game under test believes it holds the mouse. The person at the computer keeps theirs.
    await run(async page => {
      const free = mouseArea();
      const {x, y} = await page.locator('canvas').boundingBox();
      await page.mouse.click(x + 50, y + 50);
      await page.waitForFunction(() => document.pointerLockElement);
      assert.equal(mouseArea(), free);
      await page.mouse.move(x + 90, y + 50);
      await page.mouse.move(x + 700, y + 400);
      assert.equal(await page.locator('canvas').getAttribute('title'), '650');
      // One long turn ends far outside the window, as with a really captured mouse.
      await page.mouse.move(x + 3700, y + 400);
      await page.mouse.move(x - 1300, y + 400, {steps: 4});
      assert.equal(await page.locator('canvas').getAttribute('title'), '-1350');
      await page.keyboard.press('Escape');
      await page.waitForFunction(() => !document.pointerLockElement);
    }, (await import("../kit/browser.cjs")).default);

    await assert.rejects(run(page => page.getByRole('button', {name: 'Publish'}).click({timeout: 500})),
      error => error.name === 'TimeoutError' && error.message.includes('locator.click')
        && error.message.includes('Publish'));
    assert.equal(instance.isConnected(), false);

  } finally {
    server.close();
  }
}

module.exports = journey;
"""


@pytest.mark.fast
def test_browser_kit_reports_the_failed_path_and_closes_edge(tmp_path):
    """Old tracked helpers cannot capture the mouse during either managed check run."""
    project = tmp_path / "project"
    project.mkdir()
    gitwork.init(project)
    old = 'throw new Error("The old copied kit ran");'
    for name in ("browser.cjs", "walk.cjs"):
        (project / "checks" / "kit" / name).write_text(old, encoding="utf-8")
    checks = project / "checks" / "walk"
    checks.mkdir()
    (checks / "browser.cjs").write_text(CHECK, encoding="utf-8")
    gitwork.git(project, "add", "checks")
    gitwork.git(project, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-m", "Existing project with retained check kit")
    candidate = gitwork.git(project, "rev-parse", "HEAD")
    env = desktop.environment(dict(SELDON_EVIDENCE_DIR=str(tmp_path),
                                   SELDON_WALK_ACTIVITY=str(tmp_path / "log")))
    for argv in (["node", "checks/kit/walk.cjs", "browser.cjs"],
                 [desktop.NODE, str(RUNNER), "browser.cjs"]):
        result = processes.execute(argv, project, timeout=120, env=env)
        assert result["exitCode"] == 0 and result["cleanupVerified"], result["stderr"].decode(errors="replace")
    assert gitwork.git(project, "rev-parse", "HEAD") == candidate
    assert not gitwork.git(project, "status", "--porcelain")
    for name in ("browser.cjs", "walk.cjs"):
        assert (project / "checks" / "kit" / name).read_text(encoding="utf-8") == old
