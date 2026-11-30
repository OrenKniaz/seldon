// C14/C26: prepare the documented app runtime before a disposable walk seeds data.
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');

function run(command, args) {
  const result = spawnSync(command, args, {windowsHide: true, stdio: 'inherit'});
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`${command} ${args.join(' ')} exited ${result.status}`);
}

module.exports = async function prepare() {
  const setup = path.resolve('checks/setup.cjs');
  if (fs.existsSync(setup)) return require(setup)();

  // Retained projects can document the standard Python recipe without a setup module.
  if (!fs.existsSync('README.md')) return;
  const readme = fs.readFileSync('README.md', 'utf8');
  const recipe = readme.match(/^\s*((?:py|python)(?: +-\d+(?:\.\d+)?)?) +-m venv \.venv\s*$/m);
  if (!recipe) return;
  const windows = process.platform === 'win32';
  const interpreter = windows ? '.venv/Scripts/python.exe' : '.venv/bin/python';
  const requirements = readme.match(
    /^\s*(?:\.\\|\.\/)?\.venv[\\/](?:Scripts|bin)[\\/]python(?:\.exe)? +-m pip install -r ([\w.-]+)\s*$/m
  );
  if (!fs.existsSync(interpreter)) {
    const [command, ...flags] = recipe[1].split(/ +/);
    // A standard-library app needs no package installer, only the documented interpreter.
    run(command, [...flags, '-m', 'venv', ...(requirements ? [] : ['--without-pip']), '.venv']);
  }
  if (requirements) run(interpreter, ['-m', 'pip', 'install', '-r', requirements[1]]);
};
