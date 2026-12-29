// C20/C26: only publish a ready URL owned by a loopback-only server tree.
const fs = require('node:fs'), path = require('node:path');
const {execFileSync} = require('node:child_process');
const {once} = require('node:events');
const serve = require('../../shared/kit/serve.cjs');

function listeners(pid) {
  const options = {encoding: 'utf8', windowsHide: true, timeout: 10000};
  if (process.platform === 'win32') {
    const shell = path.join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe');
    const script = `
      $ErrorActionPreference = 'Stop'
      $tree = @(${pid})
      $processes = Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId
      do {
        $children = @($processes | Where-Object {
          $_.ParentProcessId -in $tree -and $_.ProcessId -notin $tree
        })
        $tree += $children.ProcessId
      } while ($children.Count)
      Get-NetTCPConnection -State Listen | Where-Object { $_.OwningProcess -in $tree } |
        ForEach-Object { "$($_.LocalAddress):$($_.LocalPort)" }`;
    return execFileSync(shell, ['-NoProfile', '-NonInteractive', '-Command', script], options)
      .trim().split(/\s+/);
  }
  // serve starts a private process group on Unix.
  return execFileSync('lsof', ['-nP', '-a', '-g', String(pid), '-iTCP', '-sTCP:LISTEN', '-Fn'], options)
    .split('\n').filter(line => line.startsWith('n')).map(line => line.slice(1));
}

const [launch, status] = process.argv.slice(2);
const {argv, ready} = JSON.parse(launch);
const closed = once(process.stdin, 'end');
process.stdin.resume();
serve(argv, async ({url, pid, port, headers, exited}) => {
  const sockets = listeners(pid);
  for (const socket of sockets) {
    const host = socket.slice(0, socket.lastIndexOf(':'));
    if (!host.startsWith('127.') && host !== '::1' && host !== '[::1]') {
      throw new Error(`Preview refused: bind ${socket} to loopback only.`);
    }
  }
  if (!sockets.includes(`127.0.0.1:${port}`)) throw new Error('Preview listener ownership unverified.');
  if (headers.has('x-frame-options') || /frame-ancestors/i.test(headers.get('content-security-policy'))) {
    fs.writeFileSync(path.join(path.dirname(status), 'standalone'), '');
  }
  fs.writeFileSync(status, url);
  await Promise.race([closed, exited]);
}, {ready}).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
}).finally(() => process.stdin.destroy());
