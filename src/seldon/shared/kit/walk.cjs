// Run the independent acceptance scripts from the app root: node checks/kit/walk.cjs
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const replayFrame = process.env.SELDON_WALK_REPLAY_FRAME;

function observe(script, outcome, diagnostic = '') {
  if (replayFrame) {
    const record = JSON.stringify({script, outcome, diagnostic});
    process.stderr.write(`\x1e${replayFrame}${record}\x1f`);
  }
}

function activity() {
  if (process.env.SELDON_WALK_ACTIVITY) fs.writeFileSync(process.env.SELDON_WALK_ACTIVITY, '');
}

async function main() {
  const root = path.resolve('checks/walk');
  const names = process.argv.slice(2);
  if (!names.length) names.push(...fs.readdirSync(root).filter(name => name.endsWith('.cjs')));
  try {
    activity();
    await require('./runtime.cjs')();
  } catch (error) {
    throw new Error(`App runtime setup failed: ${error.message}`, {cause: error});
  }
  for (const name of names) {
    activity();
    let outcome = 'passed';
    let diagnostic = '';
    try {
      if (!/^[\w-]+\.cjs$/.test(name)) throw new Error('Use a script basename from checks/walk');
      const file = path.join(root, name);
      if (!fs.existsSync(file)) throw new Error(`Missing walk script: ${name}`);
      if (fs.realpathSync(file) !== path.join(fs.realpathSync(process.cwd()), 'checks/walk', name)
          || !fs.lstatSync(file).isFile())
        throw new Error(`Use a regular file in checks/walk: ${name}`);
      await require(file)();
    } catch (error) {
      outcome = error.code === 'ERR_ASSERTION' ? 'failed' : 'unavailable';
      if (replayFrame) diagnostic = String(error.message ?? error);
      console.error(name, error);
      process.exitCode = 1;
    }
    console.log(name, outcome);
    observe(name, outcome, diagnostic);
  }
}
const temporary = process.env.SELDON_EVIDENCE_DIR ? null : fs.mkdtempSync(path.join(os.tmpdir(), 'seldon-walk-'));
if (temporary) process.env.SELDON_EVIDENCE_DIR = temporary;
main().finally(() => {
  if (temporary) fs.rmSync(temporary, {recursive: true, force: true});
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
  observe(null, 'unavailable', String(error?.message ?? error));
});
