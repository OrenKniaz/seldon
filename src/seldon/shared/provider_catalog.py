"""C19/C29: installed provider authentication and model catalogs."""

import json
import os
import queue
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from . import claude, copilot

NAMES = ("codex", "claude", "copilot")
EFFORTS = ("low", "medium", "high")
LOGIN = {"codex": "codex login", "claude": "claude auth login", "copilot": "copilot login"}


def _run(command, *args):
    try:
        return subprocess.run([*command, *args], capture_output=True, text=True, timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _rpc(command, probe, *, framed=False):
    """Probe the CLI's native stdio session without sending a model prompt."""
    replies = queue.Queue()
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as child:
            def collect():
                for line in child.stdout:
                    try:
                        if framed:
                            size = int(line.split(b":", 1)[1])
                            child.stdout.readline()
                            line = child.stdout.read(size)
                        replies.put(json.loads(line))
                    except (IndexError, ValueError):
                        if framed:
                            break
                replies.put(None)

            threading.Thread(target=collect, daemon=True).start()
            number = 0

            def ask(method, _notify=False, **params):
                nonlocal number
                number += 1
                packet = dict(jsonrpc="2.0", method=method, params=params)
                if not _notify:
                    packet["id"] = number
                payload = json.dumps(packet).encode()
                if framed:
                    child.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
                else:
                    child.stdin.write(payload + b"\n")
                child.stdin.flush()
                while not _notify:
                    response = replies.get(timeout=12)
                    if response is None:
                        raise ValueError("Provider discovery disconnected.")
                    if response.get("id") == number:
                        if "error" in response:
                            raise ValueError("Provider declined discovery.")
                        return response.get("result", {})

            try:
                return probe(ask)
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
    except (OSError, ValueError, queue.Empty):
        return None


def _codex(ask):
    ask("initialize", clientInfo={"name": "seldon", "version": "1"})
    ask("initialized", _notify=True)
    models = ask("model/list", includeHidden=False).get("data", [])
    return True, {
        row["model"]: [effort["reasoningEffort"] for effort in row["supportedReasoningEfforts"]]
        for row in models
    }


def _copilot(ask):
    if ask("auth.getStatus").get("isAuthenticated") is not True:
        return False, {}
    try:
        rows = ask("models.list").get("models", [])
    except (OSError, ValueError, queue.Empty):
        return True, {}
    return True, {row["id"]: row["supportedReasoningEfforts"] for row in rows
                  if row["id"] != "auto" and row.get("supportedReasoningEfforts")
                  and row.get("policy", {}).get("state", "enabled") == "enabled"}


def _probe(name, setup):
    command = setup.get(name + "Command")
    version = _run(command, "--version") if command else None
    catalog = None
    installed = bool(version and version.returncode == 0)
    if installed and name == "codex":
        status = _run(command, "login", "status")
        signed_in = bool(status and status.returncode == 0)
        catalog = _rpc([*command, "app-server"], _codex) if signed_in else None
        defaults = {row["model"] for row in setup["providers"].values()
                    if isinstance(row, dict) and row.get("provider") == name} | {"gpt-6.2-sol"}
    elif installed and name == "claude":
        auth = _run(command, "auth", "status", "--json")
        try:
            signed_in = bool(auth and auth.returncode == 0
                             and json.loads(auth.stdout).get("loggedIn") is True)
        except ValueError:
            signed_in = False
        defaults = set(claude.MODELS.values())
    elif installed:
        catalog = _rpc([*command, "--headless", "--stdio", "--disable-builtin-mcps"],
                       _copilot, framed=True)
        signed_in = bool(catalog and catalog[0])
        defaults = set(copilot.MODELS.values())
    else:
        signed_in, defaults = False, set()
    models = catalog[1] if catalog else {}
    return dict(installed=installed, signedIn=signed_in,
                version=(version.stdout.splitlines() or [""])[0] if version else None,
                verified=bool(models),
                models=(models or {model: EFFORTS for model in sorted(defaults)}) if signed_in else {},
                hint=f"Run {LOGIN[name]} to sign in." if command and not signed_in else "")


def discover(setup):
    with ThreadPoolExecutor(max_workers=len(NAMES)) as pool:
        checks = {name: pool.submit(_probe, name, setup) for name in NAMES}
        return {name: check.result() for name, check in checks.items()}
