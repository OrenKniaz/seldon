"""C20/C26: the artifacts cited by an independent walk."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from seldon.shared import gitwork
from seldon.lead2.walk.replay import saved_script
from seldon.lead2.walk.observations import evidence_rows, observations, read_walk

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
            return gitwork.git(store.root.parent, "archive", "--format=zip", suite, binary=True)
        archive = BytesIO(gitwork.git(store.root.parent, "archive", "--format=zip", candidate, binary=True))
        if "results" in raw:
            scripts = {value["name"]: value["content"] for row in observations(store, read_walk(store, ref, raw)).values()
                       if isinstance(value := saved_script(store, row), dict)}
            with ZipFile(archive, "a") as zip_file:
                for name, content in scripts.items():
                    path = f"checks/walk/{name}"
                    if path not in zip_file.namelist():
                        zip_file.writestr(path, content)
        return archive.getvalue()
