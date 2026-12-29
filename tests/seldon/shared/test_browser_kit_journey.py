"""C14/C26: distinguish a failed browser check from a passing local user path."""
from pathlib import Path

import pytest

from seldon.shared import desktop, processes

ROOT = Path(__file__).resolve().parents[3]

CHECK = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const http = require('node:http');
const {once} = require('node:events');
const browser = require('./src/seldon/shared/kit/browser.cjs');
const activity = require('./src/seldon/shared/kit/activity.cjs');
const serve = require('./src/seldon/shared/kit/serve.cjs');

async function journey() {
  const server = http.createServer((request, response) => {
    response.setHeader('Content-Type', 'text/html');
    response.end(request.url === '/broken'
      ? `<script>throw new Error('Editor failed to initialize')</script>`
      : `<button onclick="this.textContent='Saved'">Save</button>`);
  }).listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const url = `http://127.0.0.1:${server.address().port}/settings`;
    let instance;
    const run = (check, options) => browser(url, async ({page}) => {
      instance = page.context().browser();
      return check(page);
    }, options);

    assert.equal(await run(async page => {
      await page.getByRole('button', {name: 'Save'}).click();
      // A stuck walker must leave the independent session usable.
      let pid, atClose;
      const result = await activity.run('settings', 'Save settings', () => browser(url, async view => {
        const stuck = view.page.context().browser();
        const session = await stuck.newBrowserCDPSession();
        const {processInfo} = await session.send('SystemInfo.getProcessInfo');
        pid = processInfo.find(row => row.type === 'browser').id;
        stuck.close = () => {
          const dir = process.env.SELDON_EVIDENCE_DIR;
          const file = fs.readdirSync(dir).find(name => name.startsWith('browser-visits-'));
          atClose = file && JSON.parse(fs.readFileSync(path.join(dir, file)));
          return new Promise(() => {});
        };
        return view.page.getByRole('button').textContent();
      }));
      assert.equal(result, 'Save');
      assert.equal(atClose[0].url, url);
      assert.throws(() => process.kill(pid, 0), {code: 'ESRCH'});
      return page.getByRole('button').textContent();
    }), 'Saved');
    assert.equal(instance.isConnected(), false);

    await assert.rejects(run(page => page.getByRole('button', {name: 'Publish'}).click({timeout: 500})),
      error => error.name === 'TimeoutError' && error.message.includes('locator.click')
        && error.message.includes('Publish'));
    assert.equal(instance.isConnected(), false);

    const broken = new URL('/broken', url).href;
    await assert.rejects(run(async page => {
      await page.goto(broken);
      await page.getByRole('button', {name: 'Publish'}).click();
    }, {deadline: 10_000}), error => error.message.includes('Browser deadline') && error.message.includes(broken)
      && error.message.includes('check callback') && error.message.includes('Editor failed to initialize'));
    assert.equal(instance.isConnected(), false);

    // Both startup and the calculation take longer than the standalone deadline.
    const app = `
      const server = require('node:http').createServer((req, res) => {
        res.setHeader('Content-Type', 'text/html');
        res.end('<body>Calculating<script>setTimeout(() => document.body.innerHTML=' +
                '"<output>42</output>", 200)</script>');
      });
      setTimeout(() => server.listen(process.env.PORT, '127.0.0.1'), 200);`;
    const options = {deadline: 50};
    const answer = await activity.run('calculate', 'Show the answer', () =>
      serve([process.execPath, '-e', app], ({url}) =>
        browser(url, ({page}) => page.locator('output').innerText(), options), options));
    assert.equal(answer, '42');

  } finally {
    server.close();
  }
}

journey().catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.fast
def test_browser_kit_reports_the_failed_path_and_closes_edge(tmp_path):
    """The kit golden passes its UI check and misses a deadline masking a missing control."""
    env = desktop.environment(dict(SELDON_EVIDENCE_DIR=str(tmp_path),
                                   SELDON_WALK_ACTIVITY=str(tmp_path / "log")))
    result = processes.execute(["node", "-e", CHECK], ROOT, timeout=120, env=env)
    assert result["exitCode"] == 0 and result["cleanupVerified"], result["stderr"].decode(errors="replace")
    assert b"Browser close timed out" in result["stderr"]
