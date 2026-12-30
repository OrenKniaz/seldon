"""C20: persist the run registry and read only the requested status pages."""

import errno
import hmac
import os
import socket
import sqlite3
import sys
from contextlib import closing
from html import escape
from http.server import BaseHTTPRequestHandler
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from secrets import token_urlsafe
from select import select
from socketserver import TCPServer
from string import Template
from time import monotonic
from urllib.parse import parse_qs, unquote, urlsplit

from seldon.shared.version import code_version

from . import status_page, walk_page
from .status_common import _name
from .status_run_pages import OPEN_PLAN_CACHE as OPEN_PLAN_CACHE
from .status_run_pages import Projection as Projection
from .status_run_pages import RunPages as RunPages

DEVICE = Template(Path(__file__).with_name("status_device.html").read_text("utf-8"))
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def lan_address():
    # Ask the OS for the default route's source address. UDP connect sends no packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("192.0.2.1", 9))
        address = IPv4Address(route.getsockname()[0])
    if any(address in network for network in PRIVATE):
        return str(address)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        host, port = self.server.server_address
        if self.headers.get("Host") != f"{host}:{port}":
            return self.send_error(404)
        url = urlsplit(self.path)
        if url.path == "/favicon.ico":
            self.send_response(204)
            return self.end_headers()
        if url.path == "/identity" and self.local_host():
            self.send_response(204)
            self.send_header("X-Seldon-Identity", status_page.identity(self.server.key))
            return self.end_headers()
        key, _, route = url.path.lstrip("/").partition("/")
        if not self.authorized(key):
            return self.send_error(404)
        pages = self.server.pages
        if not route and url.path.endswith("/"):
            page = parse_qs(url.query).get("page", ["1"])[0]
            page = max(int(page), 1) if page.isascii() and page.isdecimal() and len(page) <= 10 else 1
            return self.send_body("text/html", pages.home.render(page))
        run, _, name = route.partition("/")
        if not run.isascii() or not run.isdecimal() or len(run) > 18 or "/" not in route:
            return self.send_error(404)
        row = pages.db.execute("SELECT folder FROM run WHERE id = ?", (run,)).fetchone()
        if row and name in ("", "walk", "proof"):
            body = pages.plan.replace("<!-- recent plans -->", pages.home.sidebar(int(run)))
            if url := self.server.phone_url(run):
                body = body.replace("<!-- phone link -->",
                                    f'<p style="overflow-wrap:anywhere">On your phone · <a href="{url}">{url}</a></p>')
            return self.send_body("text/html", body.encode())
        if row:
            try:
                if name == "overview.json":
                    return self.send_body("application/json", pages.overview(Path(row[0])))
                if name in ("state.json", "revision"):
                    return self.send_body(
                        *pages.projection(int(run), Path(row[0])).read(name == "state.json")
                    )
                if name.startswith("walk-evidence/"):
                    store = pages.projection(int(run), Path(row[0])).store
                    if body := walk_page.evidence_index(store, name.removeprefix("walk-evidence/")):
                        return self.send_body("text/html", body)
                if name.startswith("walk-digest/"):
                    store = pages.projection(int(run), Path(row[0])).store
                    if artifact := walk_page.digest(store, name.removeprefix("walk-digest/")):
                        return self.send_body(*artifact)
                if name.startswith("walk-check/"):
                    store = pages.projection(int(run), Path(row[0])).store
                    if artifact := walk_page.check(store, unquote(name.removeprefix("walk-check/"))):
                        return self.send_body(*artifact)
                if name.startswith(("walk-shot/", "walk-build/", "walk-preview/")):
                    return self.send_walk(pages, int(run), Path(row[0]), name, url.query)
            except (OSError, sqlite3.Error):
                pass
        self.send_error(404)

    def send_walk(self, pages, run, project, name, query):
        store = pages.projection(run, project).store
        route, _, artifact = name.partition("/")
        if route == "walk-preview":
            if not self.local_host():
                return self.send_error(404)
            proc = pages.previews.get((run, artifact))
            return self.preview_page(proc, store, artifact) if proc else self.send_error(404)
        if route == "walk-build":
            if (body := walk_page.build(store, artifact)) is not None:
                return self.send_body("application/zip", body, attachment="build.zip")
        elif shot := walk_page.shot(store, unquote(artifact)):
            candidate, body = shot
            if query == "image=1":
                return self.send_body("image/png", body)
            frame = self.device(store, candidate, '<img src="?image=1" alt="Walk screenshot">')
            return self.send_body(
                "text/html", ('<meta charset="utf-8"><title>Walk screenshot</title>' + frame).encode()
            )
        return self.send_error(404)

    def device(self, store, candidate, screen):
        label = f"{escape(_name(store, 'App'))} · the app Seldon built · build {escape(candidate[:8])}"
        return DEVICE.substitute(label=label, screen=screen)

    def preview_page(self, proc, store, candidate):
        head = '<meta charset="utf-8"><title>Build preview</title>'
        stop = f'<form method="post" action="{escape(candidate)}/stop"><button>Stop preview</button></form>'
        if proc.process.poll() is not None:
            body = "<p>The preview stopped. Return to the walk to try again.</p>"
        elif url := proc.url():
            url = escape(url)
            screen = (f'<p><a href="{url}" target="_blank" rel="noopener noreferrer">'
                      'Open the app in a new tab</a></p>')
            if not (proc.folder / "standalone").exists():
                screen += (
                    f'<iframe title="Running build" src="{url}" referrerpolicy="no-referrer" '
                    'sandbox="allow-scripts allow-same-origin allow-forms allow-downloads" '
                    'style="width:100%;height:75vh;border:0"></iframe>'
                )
            body = self.device(store, candidate, screen)
        else:
            head += '<meta http-equiv="refresh" content="1">'
            body = "<p>Starting the build from a clean copy…</p>"
        return self.send_body(
            "text/html",
            (head + '<p><a href="../walk">← The walk</a></p><h1>Build preview</h1>' + stop + body).encode(),
        )

    def refuse_post(self, code, message=None):
        # Closing with an unread POST can reset the socket before Windows delivers the error.
        # The listeners share one thread. Bound both discarded bytes and total wait.
        timeout = self.connection.gettimeout()
        try:
            remaining = min(int(self.headers.get("Content-Length", "0")), 8192)
            deadline = monotonic() + 0.1
            while remaining > 0 and (left := deadline - monotonic()) > 0:
                self.connection.settimeout(left)
                chunk = self.rfile.read1(remaining)
                if not chunk:
                    break
                remaining -= len(chunk)
        except (ValueError, OSError):
            pass  # Missing or malformed data cannot change the refusal.
        finally:
            self.connection.settimeout(timeout)
        return self.send_error(code, message)

    def do_POST(self):
        if not self.local_host():
            return self.refuse_post(404)
        if self.path != "/register":
            return self.preview_post()
        if not self.authorized(self.headers.get("X-Seldon-Key", "")):
            return self.refuse_post(404)
        if self.headers.get("X-Seldon-Version", self.server.version) != self.server.version:
            self.server.retire = True
            return self.refuse_post(409)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 131072:
                return self.refuse_post(400)
            project = Path(os.fsdecode(self.rfile.read(size))).resolve()
            run = self.server.pages.register(project)
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
            return self.send_error(400)
        self.server.set_lan(self.headers.get("X-Seldon-LAN") == "1")
        self.send_body("text/plain", str(run).encode(), phone=self.server.phone_url(run))

    def preview_post(self):
        key, _, route = urlsplit(self.path).path.lstrip("/").partition("/")
        run, _, name = route.partition("/")
        action, _, item = name.partition("/")
        if action != "walk-preview":
            return self.refuse_post(501)
        candidate, _, suffix = item.partition("/")
        origin = self.headers.get("Origin")
        if (
            not self.authorized(key)
            or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")
            or origin not in (None, "null", f"http://127.0.0.1:{self.server.server_port}")
            or not run.isascii()
            or not run.isdecimal()
            or len(run) > 18
            or suffix not in ("", "stop")
        ):
            return self.refuse_post(404)
        pages = self.server.pages
        row = pages.db.execute("SELECT folder FROM run WHERE id = ?", (run,)).fetchone()
        if not row:
            return self.refuse_post(404)
        path = f"/{key}/{run}/walk"
        try:
            if suffix == "stop":
                pages.stop_preview((int(run), candidate))
            elif pages.open_preview(int(run), Path(row[0]), candidate):
                path += "-preview/" + candidate
            else:
                return self.refuse_post(404)
        except (OSError, RuntimeError):
            return self.refuse_post(500, "The candidate preview could not be started or closed.")
        self.send_response(303)
        self.send_header("Location", path)
        self.end_headers()

    def local_host(self):
        return (self.server.server_address[0] == "127.0.0.1"
                and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}")

    def authorized(self, key):
        return hmac.compare_digest(key.encode(), self.server.key.encode())

    def send_body(self, kind, body, version=None, *, attachment=None, phone=None):
        self.send_response(200)
        if self.server.moved:
            self.send_header("X-Seldon-Moved", "1")
        if phone:
            self.send_header("X-Seldon-Phone", phone)
        self.send_header("X-Seldon-Version", self.server.version)
        self.send_header(
            "Content-Type", kind if attachment or kind.startswith("image/") else f"{kind}; charset=utf-8"
        )
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if version:
            self.send_header("X-Seldon-Revision", version)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class StatusServer(TCPServer):
    # HTTPServer does a reverse DNS lookup on bind, which can outlast registration.
    allow_reuse_address = os.name != "nt"
    retire = False
    moved = False
    phone = None

    @property
    def server_port(self):
        return self.server_address[1]

    def phone_url(self, run):
        listener = self.phone if self.server_address[0] == "127.0.0.1" else self
        if listener:
            host, port = listener.server_address
            return f"http://{host}:{port}/{self.key}/{run}/"

    def set_lan(self, enabled):
        try:
            host = lan_address() if enabled else None
        except OSError:
            host = None
        if self.phone:
            if self.phone.server_address[0] == host:
                return
            self.phone.server_close()
            self.phone = None
        if host:
            try:
                self.phone = StatusServer((host, self.server_port), Handler)
            except OSError:
                return  # Keep localhost available if the address or port went away.
            self.phone.key, self.phone.version, self.phone.pages = self.key, self.version, self.pages

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(1)
        return connection, address


def serve(registry):
    registry.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(registry)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS server (port INTEGER NOT NULL, secret TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS run
                (id INTEGER PRIMARY KEY, folder TEXT UNIQUE NOT NULL,
                 name TEXT NOT NULL, owner TEXT NOT NULL);
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not any(column[1] == "moved" for column in db.execute("PRAGMA table_info(server)")):
                db.execute("ALTER TABLE server ADD COLUMN moved INTEGER NOT NULL DEFAULT 0")
            row = db.execute("SELECT port, secret, moved FROM server").fetchone()
            try:
                server = StatusServer(("127.0.0.1", row[0] if row else 0), Handler)
            except OSError as error:
                if not row or error.errno not in (errno.EADDRINUSE, 10048):
                    raise
                # A concurrent starter may already have published our own listener.
                if status_page.listening(row[0], row[1]):
                    return
                server = StatusServer(("127.0.0.1", 0), Handler)
                server.moved = True
            if not row or server.moved:
                row = server.server_port, token_urlsafe(24)
                db.execute("DELETE FROM server")
                db.execute("INSERT INTO server VALUES (?, ?, ?)", (*row, server.moved))
            else:
                server.moved = bool(row[2])
        with server:
            server.key = row[1]
            server.version = code_version()
            server.pages = RunPages(db)
            try:
                while not server.retire:
                    # Both sockets share one SQLite connection and projection cache.
                    listeners = [server, server.phone] if server.phone else [server]
                    ready, _, _ = select(listeners, [], [])
                    ready[0].handle_request()
            finally:
                server.set_lan(False)
                for key in tuple(server.pages.previews):
                    server.pages.stop_preview(key)


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
