"""C20: register chats over loopback and return the available status links."""

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from seldon.shared.version import code_version


def registry_path():
    home = Path(os.environ.get("SELDON_HOME", Path.home() / ".seldon"))
    return home.resolve() / "lead2-status.sqlite3"


def identity(key):
    return sha256(key.encode()).hexdigest()


def listening(port, key):
    # Do not send the project path or token to another app that took the port.
    try:
        with closing(HTTPConnection("127.0.0.1", port, timeout=1)) as connection:
            connection.request("GET", "/identity")
            response = connection.getresponse()
            return response.status == 204 and response.getheader("X-Seldon-Identity") == identity(key)
    except (OSError, HTTPException):
        return False


def current_links(project):
    # Reading state from an older chat must not downgrade an already refreshed page.
    return _register(project, registry_path()) or links(project)


def _register(project, registry, version=None):
    if not registry.is_file():
        return None
    with closing(sqlite3.connect(registry, timeout=1)) as db:
        try:
            port, key = db.execute("SELECT port, secret FROM server").fetchone()
        except (TypeError, sqlite3.OperationalError):
            return None  # First start has yet to publish its address.
    if not listening(port, key):
        return None
    base = f"http://127.0.0.1:{port}"
    lan = os.getenv("SELDON_LAN") == "1"
    headers = {"X-Seldon-Key": key, "X-Seldon-LAN": "1" if lan else "0"}
    if version:
        headers["X-Seldon-Version"] = version
    request = Request(f"{base}/register", os.fsencode(project), headers)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=1) as response:
            moved = response.headers.get("X-Seldon-Moved")
            run = int(response.read())
            phone = response.headers.get("X-Seldon-Phone")
    except OSError:
        return None
    home = f"{base}/{key}/"
    result = {"statusHome": home, "statusPage": f"{home}{run}/"}
    if moved:
        result["statusMoved"] = True
    if phone:
        result["onYourPhone"] = phone
    elif lan:
        result["phoneError"] = "No private LAN listener available. Check your network and ask for state again."
    return result


def registered_links(project):
    registry = registry_path()
    if not registry.is_file():
        return {}
    with closing(sqlite3.connect(registry, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        server = db.execute("SELECT * FROM server").fetchone()
        row = db.execute("SELECT id FROM run WHERE folder = ?", (str(project.resolve()),)).fetchone()
    if not server or not row:
        return {}
    home = f"http://127.0.0.1:{server['port']}/{server['secret']}/"
    result = {"statusHome": home, "statusPage": f"{home}{row[0]}/"}
    if dict(server).get("moved"):
        result["statusMoved"] = True
    return result


def _launch(registry):
    args = ["-B", "-m", "seldon.lead2.pages.status_server", str(registry)]
    streams = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name != "nt":
        subprocess.Popen([sys.executable, *args], start_new_session=True, **streams)
        return
    # A chat's Windows Job ends with its transport. The local process service owns the listener.
    interpreter = Path(sys._base_executable).with_name("pythonw.exe")
    command = subprocess.list2cmdline([str(interpreter), *args])
    source = str(Path(__file__).resolve().parents[3])
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference='Stop'; "
         "$process = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
         "@{CommandLine=$env:SELDON_STATUS_COMMAND; CurrentDirectory=$env:SELDON_STATUS_SOURCE}; "
         "exit $process.ReturnValue"],
        env={**os.environ, "SELDON_STATUS_COMMAND": command, "SELDON_STATUS_SOURCE": source},
        creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=5, **streams,
    )


def links(project):
    registry = registry_path()
    version = code_version()
    if result := _register(project, registry, version):
        return result
    restarting = bool(registered_links(project))
    unavailable = {"statusError": "Could not open the Seldon status server. Ask for state to try again."}
    try:
        _launch(registry)
    except (OSError, subprocess.SubprocessError):
        return unavailable
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if result := _register(project, registry, version):
            if restarting:
                result["statusRestarted"] = True
            return result
        time.sleep(.05)
    return unavailable
