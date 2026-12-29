"""C20/C26: open an isolated preview with the startup the walker exercised."""

import json
import os
import shutil
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from urllib.parse import urlsplit

from seldon.shared import desktop, gitwork
from seldon.lead2.common import preparation


def _dispose(project, workspace, folder):
    if not gitwork.remove_worktree(project, workspace):
        with suppress(OSError), (folder / "startup.log").open("ab") as log:
            log.write(b'\n{"cleanupVerified": false}\n')


def launch_recipe(evidence, files, workspace=None):
    try:
        path = evidence / "preview-launch.json"
        if path.resolve().parent != evidence.resolve():
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        argv, ready = value["argv"], value["ready"]
        if not (isinstance(argv, list) and argv and all(isinstance(arg, str) for arg in argv)
                and isinstance(ready, str) and ready.startswith("/") and not ready.startswith("//")):
            return None
        runtime = Path(argv[0]).stem.casefold()
        if runtime == "powershell" and os.name == "nt":
            # Rebuild the invocation. Never carry shell options or a walk checkout into the preview.
            index = argv.index("-File") + 1
            script = Path(argv[index])
            if script.is_absolute():
                if not workspace:
                    return None
                script = script.relative_to(workspace)
            args = argv[index + 1:]
            if (script.suffix.lower() != ".ps1" or script.as_posix() not in files
                    or len(args) % 2 or "{port}" not in args
                    or not any(arg.startswith("{data}/") for arg in args)):
                return None
            for name, arg in zip(args[::2], args[1::2], strict=True):
                if not name.startswith("-") or not name[1:].isidentifier():
                    return None
                if arg in ("{port}", "127.0.0.1"):
                    continue
                if not arg.startswith("{data}/"):
                    return None
                gitwork.safe_path(arg.removeprefix("{data}/"))
            return dict(argv=[runtime, "-NoProfile", "-File", "./" + script.as_posix(), *args], ready=ready)
        args = [arg for arg in argv[1:] if arg not in ("-B", "-u")]
        if (runtime not in ("py", "python", "python3", "node") or not args
                or args[0].startswith("-") or args[0] not in files):
            return None
        if "127.0.0.1" not in argv or not any("{port}" in arg for arg in argv):
            return None
        for arg in args[1:]:
            gitwork.safe_path(arg.partition("=")[2] if "=" in arg else arg)
        return {"argv": [runtime, *argv[1:]], "ready": ready}
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return None


@dataclass
class Preview:
    project: Path
    workspace: Path
    folder: Path
    process: subprocess.Popen

    def url(self):
        try:
            url = (self.folder / "url").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        parts = urlsplit(url)
        return url if parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port else None

    def close(self):
        self.process.stdin.close()
        self.process.wait()
        _dispose(self.project, self.workspace, self.folder)


def start(project, scratch, candidate, launch, delivery):
    folder = Path(mkdtemp(prefix="preview-", dir=scratch))
    workspace = Path(gitwork.admit(project, folder, candidate))
    runtime, *args = launch["argv"]
    try:
        python = Path(sys._base_executable)
        python = python.with_name("python.exe") if python.name.casefold() == "pythonw.exe" else python
        node = shutil.which("node") or desktop.NODE
        executable = node if runtime == "node" else str(python)
        if runtime == "powershell":
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            executable = str(shell)
        portable = {**launch, "argv": [executable, *args]}
        kit = Path(gitwork.__file__).with_name("kit") / "serve.cjs"
        env = desktop.environment({key: str(folder) for key in ("TMP", "TEMP", "TMPDIR")})
        env.update(preparation.environment(delivery), SELDON_PRODUCT_DIR=str(workspace))
        env.update(LOCALAPPDATA=str(folder), APPDATA=str(folder))
        for key in ("SELDON_WALK_ACTIVITY", "SELDON_EVIDENCE_DIR", "SELDON_PREVIEW_RECIPE"):
            env.pop(key, None)
        with (folder / "startup.log").open("ab") as log:
            process = subprocess.Popen(
                [desktop.NODE, str(kit), json.dumps(portable), str(folder / "url")], cwd=workspace, env=env,
                stdin=subprocess.PIPE, stdout=log, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError:
        _dispose(project, workspace, folder)
        raise
    return Preview(project, workspace, folder, process)
