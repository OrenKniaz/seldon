// I5: bound shutdown independently of the check. Only target a child we launched.
const {spawnSync} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');

const timeout = 10000;

async function bounded(result, operation) {
  let timer;
  try {
    const expired = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${operation} timed out`)), timeout);
    });
    return await Promise.race([result, expired]);
  } finally {
    clearTimeout(timer);
  }
}

async function stopTree(child, detached) {
  const exited = child.exitCode !== null || child.signalCode !== null;
  const group = process.platform !== 'win32' && detached;
  if (!child.pid || (exited && !group)) return;
  if (process.platform === 'win32') {
    const taskkill = path.join(process.env.SystemRoot, 'System32', 'taskkill.exe');
    const result = spawnSync(taskkill, ['/PID', String(child.pid), '/T', '/F'], {windowsHide: true, timeout});
    // The tree can exit during taskkill. Node delivers the child's exit after spawnSync returns.
    if (result.status !== 0) console.error('Tree cleanup:', result.error || result.stderr.toString().trim());
  } else {
    try { process.kill(group ? -child.pid : child.pid, 'SIGKILL'); }
    catch (error) { if (error.code !== 'ESRCH') throw error; }
  }
  if (!exited) await bounded(once(child, 'exit'), 'Process exit');
}

module.exports = {bounded, stopTree};
