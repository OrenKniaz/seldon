"""C20/C26: the artifacts cited by an independent walk."""

import re
from html import escape
from io import BytesIO
from pathlib import Path
from subprocess import SubprocessError
from zipfile import ZipFile

from seldon.shared import gitwork
from seldon.lead2.walk.replay import saved_script
from seldon.lead2.walk.observations import evidence_rows, observations, read_walk
from seldon.lead2.walk import w3, walk_digest
from seldon.lead2.walk.check_results import same_walk
from seldon.lead2.walk.checker_execution import EXECUTION, assertion_result, output_receipt
from .status_checks import candidate_paths, requests, served_files


def check(store, route):
    ref, _, name = route.partition("/")
    if not name and (row := next((row for key, _, row in store.records("lead2_w3_witness") if key == ref), None)):
        if not any(same_walk(row, walk) for _, _, walk in store.records("lead2_walk")):
            return None
        folder = (Path(store.cursor().scratch) / "walk" / f"w3-{row['target']}").resolve()
        if file := w3.artifact(folder, row["file"]):
            path = folder / file
            if path.suffix.lower() == ".png" and (content := path.read_bytes()).startswith(b"\x89PNG\r\n\x1a\n"):
                return "image/png", content
            content = path.read_text(encoding="utf-8", errors="replace")
            body = (f'<meta charset="utf-8"><title>Walk witness {escape(ref)}</title>'
                    f'<h1>{escape(row["reason"])}</h1><p>{escape(file)}</p><pre>{escape(content)}</pre>')
            return "text/html", body.encode()
        return None
    execution = next((row for key, _, row in store.records(EXECUTION) if key == ref), None)
    if not execution or not any(same_walk(execution, row) for _, _, row in store.records("lead2_walk")):
        return None
    output = output_receipt(store, execution)
    candidate = execution["candidate"]
    file = execution["file"]
    try:
        if name.startswith("file/"):
            path = name.removeprefix("file/")
            if path not in served_files(candidate_paths(store, candidate), requests(output)):
                return None
            return "text/plain", gitwork.git(store.project, "show", f"{candidate}:{path}", binary=True)
        if name:
            return None
        suite = execution.get("suite")
        source = gitwork.git(store.project, "show", f"{suite}:{file}") if suite else ""
    except (OSError, RuntimeError, SubprocessError, UnicodeError):
        source = ""
        if name:
            return None
    result = assertion_result(output, "result")
    setup = assertion_result(output, "setup")
    body = (f'<meta charset="utf-8"><title>{escape(ref)} · Saved check</title>'
            f'<h1>{escape(file)}</h1><p>{escape(ref)} · build {escape(candidate)}</p>'
            f'<p>Setup assertion · {escape(setup.get("outcome", "unverified"))}</p>'
            f'<p>Result assertion · {escape(result.get("outcome", "unverified"))}</p>'
            f'<pre>{escape(result.get("diagnostic", ""))}</pre><h2>Saved check source</h2>'
            f'<pre>{escape(source or "Source unavailable.")}</pre>')
    return "text/html", body.encode()


def digest(store, route):
    ref, _, name = route.partition("/")
    if not re.fullmatch(r"r[0-9]+", ref):
        return None
    files = next((row["files"] for _, _, row in reversed(store.records(walk_digest.RECORD)) if row["walk"] == ref), ())
    if (name or walk_digest.DIGEST) not in files:
        return None
    root = store.root / walk_digest.DIRECTORY / ref
    path = (root / (name or walk_digest.DIGEST)).resolve()
    if (not root.resolve().is_relative_to(store.root.resolve()) or path.parent != root.resolve()
            or path.name != (name or walk_digest.DIGEST) or not path.is_file()):
        return None
    if name:
        return "text/plain", path.read_bytes()

    def link(match):
        label, file = match.groups()
        return f'<a href="{file}">{label}</a>' if file in files else match[0]

    body = re.sub(r"\[([^\]\n]+)\]\(([\w.-]+)\)", link, escape(path.read_text("utf-8")))
    return "text/html", ('<meta charset="utf-8"><title>Walk digest</title>'
                         '<p><a href="../../walk">Back to the walk</a> · <a href="DIGEST.md">Markdown</a></p>'
                         f'<pre style="white-space:pre-wrap">{body}</pre>').encode()

def shot(store, artifact):
    walks = (read_walk(store, ref, raw) for ref, _, raw in store.records("lead2_walk") if "results" in raw)
    candidate = next((row["candidate"] for run in walks
                      for row in (*observations(store, run).values(), *evidence_rows(store, run))
                      if row.get("artifact") == artifact), None)
    if not candidate:
        return None
    root = (Path(store.cursor().scratch) / "walk").resolve()
    path = (root / artifact).resolve()
    return (candidate, path.read_bytes()) if path.is_relative_to(root) and path.is_file() else None

def build(store, candidate):
    for ref, _, raw in reversed(store.records("lead2_walk")):
        if raw["candidate"] != candidate:
            continue
        if suite := raw.get("suite"):
            return gitwork.git(store.project, "archive", "--format=zip", suite, binary=True)
        archive = BytesIO(gitwork.git(store.project, "archive", "--format=zip", candidate, binary=True))
        if "results" in raw:
            scripts = {value["name"]: value["content"] for row in observations(store, read_walk(store, ref, raw)).values()
                       if isinstance(value := saved_script(store, row), dict)}
            with ZipFile(archive, "a") as zip_file:
                for name, content in scripts.items():
                    path = f"checks/walk/{name}"
                    if path not in zip_file.namelist():
                        zip_file.writestr(path, content)
        return archive.getvalue()
