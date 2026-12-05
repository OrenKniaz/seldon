"""C19/C29: installed provider authentication and model catalogs."""

import json
import os
import queue
import subprocess
import sys
import threading

from . import card_run, claude, copilot

NAMES = ("codex", "claude", "copilot")
EFFORTS = ("low", "medium", "high")
LOGIN = {"codex": "codex login", "claude": "claude auth login", "copilot": "copilot login"}
CACHE = "providerCatalog"


def cached():
    return json.loads(card_run.setting(CACHE) or "null")


def catalog(setup, *, refresh=False):
    result = cached()
    if result is None:
        result = discover(setup)
        card_run.setting(CACHE, json.dumps(result))
    elif refresh:
        try:
            subprocess.Popen([sys.executable, "-B", "-m", __name__],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                             start_new_session=os.name != "nt")
        except OSError:
            pass  # Keep the last observed catalog available if refresh cannot start.
    return result


def _run(command, *args):
    try:
        return subprocess.run([*command, *args], capture_output=True, text=True, timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _rpc(command, probe):
    """Probe the CLI's native stdio session without sending a model prompt."""
    replies = queue.Queue()
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, encoding="utf-8",
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as child:
            def collect():
                for line in child.stdout:
                    try:
                        replies.put(json.loads(line))
                    except ValueError:
                        continue
                replies.put(None)

            threading.Thread(target=collect, daemon=True).start()
            number = 0

            def ask(method, _notify=False, **params):
                nonlocal number
                number += 1
                packet = dict(jsonrpc="2.0", method=method, params=params)
                if not _notify:
                    packet["id"] = number
                child.stdin.write(json.dumps(packet) + "\n")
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
    account = ask("account/read").get("account")
    models = ask("model/list", includeHidden=False).get("data", []) if account else []
    return bool(account), {
        row["model"]: [effort["reasoningEffort"] for effort in row["supportedReasoningEfforts"]]
        for row in models
    }


def _copilot(ask):
    ask("initialize", protocolVersion=1, clientCapabilities={})
    session = ask("session/new", cwd=os.getcwd(), mcpServers=[])
    options = session.get("configOptions", ())
    catalog = next((opt["options"] for opt in options if opt["id"] == "model"), ())
    models = {}
    for row in catalog:
        model = row["value"]
        if model == "auto" or (row.get("_meta") or {}).get("copilotEnablement") not in {None, "enabled"}:
            continue
        try:
            changed = ask("session/set_config_option", sessionId=session["sessionId"], configId="model", value=model)
        except queue.Empty:
            break
        except ValueError:
            continue
        options = changed.get("configOptions", ())
        effort = next(([e["value"] for e in opt["options"]] for opt in options
                       if opt["id"] == "reasoning_effort"), ())
        if effort:
            models[model] = effort
    return True, models


def discover(setup):
    result = {}
    for name in NAMES:
        command = setup.get(name + "Command")
        version = _run(command, "--version") if command else None
        catalog = None
        if command and name == "codex":
            fallback = _run(command, "login", "status")
            signed_in = bool(fallback and fallback.returncode == 0)
            catalog = _rpc([*command, "app-server"], _codex) if signed_in else None
            defaults = {row["model"] for row in setup["providers"].values()
                        if isinstance(row, dict) and row.get("provider") == name} | {"gpt-6.1-sol"}
        elif command and name == "claude":
            auth = _run(command, "auth", "status", "--json")
            try:
                signed_in = bool(auth and json.loads(auth.stdout).get("loggedIn"))
            except ValueError:
                signed_in = False
            defaults = set(claude.MODELS.values())
        elif command:
            catalog = _rpc([*command, "--acp", "--disable-builtin-mcps"], _copilot)
            signed_in = bool(catalog and catalog[0])
            defaults = set(copilot.MODELS.values())
        else:
            signed_in, defaults = False, set()
        models = catalog[1] if catalog else {}
        result[name] = dict(installed=bool(command), signedIn=signed_in,
                            version=(version.stdout.splitlines() or [""])[0] if version else None,
                            verified=bool(models),
                            models=(models or {model: EFFORTS for model in sorted(defaults)}) if signed_in else {},
                            hint=f"Run {LOGIN[name]} to sign in." if command and not signed_in else "")
    return result


if __name__ == "__main__":
    from .providers import setup_facts

    card_run.setting(CACHE, json.dumps(discover(setup_facts())))
