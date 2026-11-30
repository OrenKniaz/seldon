// Shared browser proof: seed once, capture a populated phone, restart, then optionally restore to fresh data.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const browser = require('./browser.cjs'), serve = require('./serve.cjs');

module.exports = async function session(argv, {
  ready = '/', name, seed, signIn, populate, check, afterRestart, restore, afterRestore, preview = false
}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'seldon-phone-walk-'));
  const phone = {viewports: [{width: 390, height: 844}]};
  const visit = (directory, inspect, publish = false) => serve(argv, app => browser(app.url, async view => {
    const context = {...app, ...view};
    await signIn?.(context);
    await inspect(context);
  }, phone), {ready, dataDir: directory, preview: publish});
  try {
    await seed?.(dataDir);
    await visit(dataDir, async context => {
      await populate?.(context);
      if (populate && name) await context.shot(name);
      await check?.(context);
      if (!populate && name) await context.shot(name);
    }, preview);
    if (afterRestart) await visit(dataDir, afterRestart);
    if (restore) {
      const restored = fs.mkdtempSync(path.join(os.tmpdir(), 'seldon-phone-restore-'));
      try {
        await restore({dataDir, restored});
        await visit(restored, afterRestore);
      } finally {
        fs.rmSync(restored, {recursive: true, force: true});
      }
    }
  } finally {
    fs.rmSync(dataDir, {recursive: true, force: true});
  }
};
