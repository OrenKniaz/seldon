"""C20: register status runs and manage their open projections and previews."""

import os
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from secrets import token_urlsafe

from seldon.shared.store import Store, state_path, encode
from seldon.lead2.walk import preview
from .status_home import Home, read_summary, status_template
from .status_read import status

OPEN_PLAN_CACHE = 20


@dataclass
class Projection:
    identity: tuple
    store: Store
    prefix: str
    revision: str = ""
    body: bytes = b""

    def read(self, full):
        with self.store.db:
            self.store.db.execute("BEGIN")
            (counter,) = self.store.db.execute("PRAGMA data_version").fetchone()
            revision = f"{self.prefix}-{counter}"
            if full and revision != self.revision:
                self.body = encode(status(self.store)).encode()
                self.revision = revision
        if full:
            return "application/json", self.body, revision
        return "text/plain", revision.encode(), revision


class RunPages:
    def __init__(self, db):
        self.db = db
        self.opened = OrderedDict()
        self.plan = status_template("status_page.html")
        self.home = Home(db)
        self.previews = {}

    def stop_preview(self, key):
        if proc := self.previews.pop(key, None):
            proc.close()

    def open_preview(self, run, project, candidate):
        store = self.projection(run, project).store
        walk = next(
            (
                row
                for _, _, row in reversed(store.records("lead2_walk"))
                if row["candidate"] == candidate
            ),
            None,
        )
        if not walk or not walk.get("launch"):
            return False
        key = (run, candidate)
        if (old := self.previews.get(key)) and old.process.poll() is not None:
            self.stop_preview(key)
        if key not in self.previews:
            self.previews[key] = preview.start(project, store.cursor().scratch, candidate,
                                               walk["launch"], store.read(walk["source"]))
        return True

    def register(self, project):
        folder = str(project)
        row = self.db.execute("SELECT id FROM run WHERE folder = ?", (folder,)).fetchone()
        if row:
            return row[0]
        plan = read_summary(project)
        with self.db:
            run = self.db.execute(
                "INSERT INTO run(folder, name, owner) VALUES (?, ?, ?)", (folder, plan.name, plan.owner)
            ).lastrowid
            self.home.save(run, plan)
        return run

    @staticmethod
    def overview(project):
        # Merely visiting Home must not pin every listed project open on Windows.
        with closing(Store(project, readonly=True)) as store, store.db:
            store.db.execute("BEGIN")
            return encode(status(store, overview=True)).encode()

    def projection(self, run, project):
        info = state_path(project).stat()
        identity = (info.st_dev, info.st_ino, info.st_ctime_ns if os.name == "nt" else None)
        projection = self.opened.pop(run, None)
        if projection is None or identity != projection.identity:
            if projection:
                projection.store.close()
            projection = Projection(identity, Store(project, readonly=True), token_urlsafe(9))
        self.opened[run] = projection
        if len(self.opened) > OPEN_PLAN_CACHE:
            self.opened.popitem(last=False)[1].store.close()
        return projection
