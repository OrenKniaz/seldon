// One fresh phone walk and a restart on the same data. Run via node checks/kit/walk.cjs <script>.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const browser = require('./browser.cjs'), serve = require('./serve.cjs');

module.exports = async function session(argv, {
  ready = '/', name, seed, signIn, check, afterRestart, preview = false
}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'seldon-phone-walk-'));
  const phone = {viewports: [{width: 390, height: 844}]};
  try {
    await seed?.(dataDir);
    await serve(argv, app => browser(app.url, async view => {
      const context = {...app, ...view};
      await signIn?.(context);
      await check(context);
      await view.shot(name);
    }, phone), {ready, dataDir, preview});
    await serve(argv, app => browser(app.url, async view => {
      const context = {...app, ...view};
      await signIn?.(context);
      await afterRestart(context);
    }, phone), {ready, dataDir});
  } finally {
    fs.rmSync(dataDir, {recursive: true, force: true});
  }
};
