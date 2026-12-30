"""C20: index and render the shared status home from run summaries."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime
from html import escape
from pathlib import Path
from time import time

from seldon.shared.store import Store, state_path, encode
from .status_common import HOME_STAGES
from .status_plan import interruption
from .status_summary import HomeSummary, last_activity, summary

PAGE_SIZE = 20


def status_template(name):
    folder = Path(__file__).parent
    tokens = folder.parents[1] / "shared" / "owner_card_tokens.css"
    styles = tokens.read_text("utf-8") + folder.joinpath("status_shell.css").read_text("utf-8")
    styles += folder.joinpath("skeleton.css").read_text("utf-8")
    styles += folder.joinpath("story.css").read_text("utf-8")
    styles += folder.joinpath("sphere.css").read_text("utf-8")
    scripts = ("radiant.js", "sphere.js", "designs.js", "evidence.js", "skeleton.js", "story.js", "status.js")
    script = "\n".join(folder.joinpath(path).read_text("utf-8") for path in scripts)
    return folder.joinpath(name).read_text("utf-8").replace("/* styles */", styles).replace(
        "/* scripts */", script
    )


def read_summary(project):
    when = last_activity(state_path(project))
    with closing(Store(project, readonly=True)) as store, store.db:
        store.db.execute("BEGIN")
        plan = summary(store, when)
        cursor = store.cursor()
        if not cursor.vision and not store.read(cursor.kickoff)["words"].strip().startswith("# "):
            plan = replace(plan, name="New plan")
        if cursor.decision and (activity := interruption(store, cursor)):
            plan = replace(plan, chip=activity, label=HOME_STAGES[plan.stage])
        return plan


def _time(when, now):
    if when is None:
        return ""
    local = datetime.fromtimestamp(when).astimezone()
    minutes = int(max(now - when, 0) // 60)
    relative = next((f"{minutes // size} {unit} ago" for size, unit in ((1440, "d"), (60, "h"), (1, "min"))
                     if minutes >= size), "Just now")
    exact = local.strftime("%d %b %Y, %H:%M:%S")
    return f'<time datetime="{local.isoformat(timespec="seconds")}" title="{exact}">{relative}</time>'


def _card(run, plan, now, featured=False):
    tag = "article" if plan.chip == "Missing" else "a"
    link = f' href="{run}/"' if tag == "a" else ""
    meta = f'<small><span>{escape(plan.owner)}</span> · {escape(plan.chip)} {_time(plan.when, now)}</small>'
    name, idea = escape(plan.name), escape(plan.idea)
    if featured:
        return (
            f'<a class="featured" href="{run}/"><div id="homeMap"></div>'
            f'<div><small class="project-name">{name}</small><h2>{escape(plan.label)}</h2>'
            f'<p>{idea}</p>{meta}<span class="btn">See the map →</span></div></a>'
        )
    arrow = "<span>→</span>" if link else ""
    return (
        f'<{tag} class="project"{link}><div class="mini"></div><div><h3>{name}</h3>'
        f'<p>{idea}</p><small class="count">{escape(plan.label)}</small>{meta}</div>{arrow}</{tag}>'
    )


class Home:
    def __init__(self, db):
        self.db = db
        self.template = status_template("status_page.html")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS home (run INTEGER PRIMARY KEY, earlier INTEGER NOT NULL,
                                              activity REAL NOT NULL, summary TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS home_sections ON home (earlier, activity DESC, run DESC);
            CREATE INDEX IF NOT EXISTS home_recent ON home (activity DESC, run DESC);
        """)
        # Index registrations made before the home had sections. Keep their IDs even if the folder is gone.
        with db:
            for run, folder, name, owner in db.execute(
                "SELECT id, folder, name, owner FROM run LEFT JOIN home ON home.run = run.id "
                "WHERE home.run IS NULL"
            ):
                empty = HomeSummary(name, owner, "", -1, "", "Missing", None)
                self.refresh(run, folder, empty, new=True)

    def save(self, run, plan):
        self.db.execute("INSERT OR REPLACE INTO home VALUES (?, ?, ?, ?)",
                        (run, plan.earlier, plan.when or 0, encode(asdict(plan))))

    def refresh(self, run, folder, saved, *, new=False):
        try:
            plan = read_summary(Path(folder))
        except FileNotFoundError:
            plan = replace(saved, chip="Missing")
        except (OSError, sqlite3.Error, TypeError, ValueError):
            plan = saved
        if new or plan != saved:
            self.save(run, plan)
        return plan

    def frame(self, current):
        """Show the current name and recent projects before the replay is loaded."""
        with self.db:
            rows = self.db.execute("""
                SELECT home.run, folder, summary FROM home JOIN run ON run.id = home.run
                WHERE earlier = 0 OR home.run = ?
                ORDER BY activity DESC, home.run DESC
            """, (current,)).fetchall()
            plans = []
            heading = ""
            for run, folder, body in rows:
                if len(plans) == 5 and run != current:
                    continue
                plan = self.refresh(run, folder, HomeSummary(**json.loads(body)))
                if run == current:
                    heading = escape(plan.name)
                if len(plans) < 5 and (run == current or not plan.earlier):
                    plans.append((run, plan))
                if len(plans) == 5 and heading:
                    break
        links = []
        for run, plan in plans:
            active = ' aria-current="page"' if run == current else ""
            css = "plan active" if active else "plan"
            name, state = escape(plan.name), escape(plan.chip)
            label = f"{name} · {state}"
            if plan.chip != "Missing":
                links.append(
                    f'<a class="{css}" href="../{run}/" aria-label="{label}"{active}>{label}</a>'
                )
        recent = ""
        if len(links) >= 2:
            recent = '<details id="recent"><summary>Recent projects</summary>' + "".join(links) + "</details>"
        return self.template.replace("<!-- project name -->", heading).replace(
            "<!-- recent plans -->", recent
        )

    @staticmethod
    def _saved_summary(folder, body):
        plan = HomeSummary(**json.loads(body))
        return plan if state_path(folder).is_file() else replace(plan, chip="Missing")

    def render(self, page):
        active = []
        with self.db:
            rows = self.db.execute(
                "SELECT home.run, folder, summary FROM home JOIN run ON run.id = home.run WHERE earlier = 0"
            ).fetchall()
            for run, folder, body in rows:
                plan = self.refresh(run, folder, HomeSummary(**json.loads(body)))
                if not plan.earlier:
                    active.append((run, plan))
        active.sort(key=lambda entry: (entry[1].chip != "Waiting on you", -(entry[1].when or 0), -entry[0]))
        earlier = self.db.execute("""
            SELECT home.run, folder, summary FROM home JOIN run ON run.id = home.run WHERE earlier = 1
            ORDER BY activity DESC, home.run DESC LIMIT ? OFFSET ?
        """, (PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)).fetchall()
        now = time()
        history = [(run, self._saved_summary(folder, body)) for run, folder, body in earlier[:PAGE_SIZE]]
        featured = ""
        if active:
            featured = _card(*active.pop(0), now, featured=True)
        elif page == 1:
            for index, (_, plan) in enumerate(history):
                if plan.chip != "Missing":
                    featured = _card(*history.pop(index), now, featured=True)
                    break
        prev = f'<a href="?page={page - 1}#earlier" rel="prev">← Previous</a>' if page > 1 else ""
        more = (f'<a href="?page={page + 1}#earlier" rel="next">Show {PAGE_SIZE} more</a>'
                if len(earlier) > PAGE_SIZE else "")
        content = featured or ("" if history else "<h2>No projects yet</h2>")
        if active:
            content += self._grid(active, now)
        if history or prev or more:
            content += '<section id="earlier"><h3>Earlier</h3>' + self._grid(history, now)
            content += f'<nav class="more" aria-label="Earlier projects">{prev}{more}</nav></section>'
        body = f'<div id="now">{content}</div>'
        return self.template.replace('href="../"', 'href="./"', 1).replace(
            "<!-- projects -->", body
        ).encode()

    @staticmethod
    def _grid(rows, now):
        return '<div class="projects">' + "".join(_card(*row, now) for row in rows) + "</div>"
