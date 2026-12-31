"""C14/C26: distinguish a failed browser check from a passing local user path."""
from pathlib import Path

import pytest

from seldon.shared import desktop, processes

ROOT = Path(__file__).resolve().parents[3]

CHECK = r"""
const assert = require('node:assert/strict');
const http = require('node:http');
const {once} = require('node:events');
const browser = require('./src/seldon/shared/kit/browser.cjs');
async function journey() {
  const server = http.createServer((request, response) => {
    response.setHeader('Content-Type', 'text/html');
    response.end(`<button onclick="this.textContent='Saved'">Save</button>`);
  }).listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const url = `http://127.0.0.1:${server.address().port}/settings`;
    let instance;
    const run = check => browser(url, async ({page}) => {
      instance = page.context().browser();
      return check(page);
    });

    assert.equal(await run(async page => {
      await page.getByRole('button', {name: 'Save'}).click();
      return page.getByRole('button').textContent();
    }), 'Saved');
    assert.equal(instance.isConnected(), false);

    await assert.rejects(run(page => page.getByRole('button', {name: 'Publish'}).click({timeout: 500})),
      error => error.name === 'TimeoutError' && error.message.includes('locator.click')
        && error.message.includes('Publish'));
    assert.equal(instance.isConnected(), false);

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
