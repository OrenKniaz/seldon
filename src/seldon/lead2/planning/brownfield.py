"""C24: pin the original project sources and keep the planner's reading alongside them."""

import json
import os
import subprocess
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from seldon.lead2.build import build_brief
from seldon.shared import desktop, gitwork, inference
from seldon.shared.schema import REFS, obj

KIND = "LEAD2-EXISTING-PROJECT"
RECORD = "lead2_existing_project"
SOURCES = "Existing project source documents (macro input)"
READING = "Planner's reading of the existing project"
SECTIONS = {"working": "Existing behavior and evidence", "in_progress": "Work in progress",
            "decisions": "Open decisions"}


def seed(kickoff):
    return kickoff["words"] or f"Existing project sources at Git commit {kickoff['existingBase']}."


def latest(store):
    return next((row for _, _, row in store.records(RECORD)), None)


def _export(project, root, manifest, index):
    """Stream exact blobs without a checkout, filters, links or a Git directory."""
    with TemporaryDirectory(dir=root.parent) as temp:
        staged = Path(temp) / "view"
        staged.mkdir()
        sizes = {}
        with subprocess.Popen(
            ["git", "cat-file", "--batch"], cwd=project, env=desktop.environment(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ) as git:
            for path, oid in manifest.items():
                git.stdin.write(f"{oid}\n".encode())
                git.stdin.flush()
                blob, kind, size = git.stdout.readline().split()
                if blob.decode() != oid or kind != b"blob":
                    raise RuntimeError(f"Expected Git blob {oid} for {path}")
                file = staged / path
                file.parent.mkdir(parents=True, exist_ok=True)
                remaining = sizes[path] = int(size)
                with file.open("xb") as out:
                    while remaining:
                        chunk = git.stdout.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise EOFError(path)
                        remaining -= out.write(chunk)
                if git.stdout.read(1) != b"\n":
                    raise EOFError(path)
                file.chmod(0o444)
        (staged / index).write_text(json.dumps(sizes, ensure_ascii=False, indent=2), encoding="utf-8")
        (staged / index).chmod(0o444)
        staged.rename(root)


def _project(store, base):
    manifest, omitted = {}, []
    for entry in gitwork.tree_entries(store.project, base):
        header, raw = entry.split(b"\t", 1)
        mode, _, oid = header.decode().split()
        path = raw.decode("utf-8")
        parts = PurePosixPath(path.casefold()).parts
        if mode not in {"100644", "100755"} or "sealed" in parts or any(p.startswith(".env") for p in parts):
            omitted.append(path)
            continue
        try:
            manifest[gitwork.safe_path(path)] = oid
        except ValueError:
            omitted.append(path)
    root = Path(store.cursor().scratch) / f"planning-{base}"
    index = f"tracked-{base}.json"
    if not root.exists():
        _export(store.project, root, manifest, index)
    view = {
        "Read-only project directory": str(root),
        "Tracked paths and byte sizes, including large and binary files": index,
        "Top level": sorted({path.partition("/")[0] for path in manifest}),
        "Excluded paths (environment, sealed, unsafe or non-regular)": omitted,
    }
    return root, manifest, view


def survey(store, provider, kickoff):
    base = kickoff["existingBase"]
    root, manifest, view = _project(store, base)
    question = build_brief.question(
        KIND, obj(macro_paths=REFS, **dict.fromkeys(SECTIONS, REFS)),
        "Read the existing project to identify its authoritative macro inputs: charter, plan, work packages, "
        "project documentation and agent rules. Return their exact repository-relative paths in macro_paths. "
        "Include the sources themselves even if they contradict one another. Inspect relevant source and tests "
        "and search for prior work and counter-evidence to potential blockers. Cite paths. "
        "Give a short, separate reading of current behavior with evidence paths, work in progress, and open "
        "decisions. Distinguish inspected evidence from behavior independently exercised. "
        "Inspect only the listed project files. Do not write files, run the product or tests, launch providers, "
        "or read .env files or sealed directories.",
        **{"Pinned Git files (path to blob hash)": manifest, "Additional owner direction": kickoff["words"],
           "Project inspection": view},
    )
    question["execution"].update(inspectProject=str(root), candidate=base)

    def save(source, answer):
        paths = dict.fromkeys(answer["macro_paths"])
        sources = {path: manifest[path] for path in paths if path in manifest}
        status = {key: answer[key] for key in SECTIONS}
        store.record(RECORD, dict(base=base, sources=sources, status=status, answer=source))

    recovered, completed = inference.completed_call(store, store.cursor().kickoff, KIND, base) or (None, None)
    inference.call(store, provider, recovered or question, consume=save, completed=completed)


def citations(record):
    return "\n".join(f"- {path} @ {oid}" for path, oid in record["sources"].items())


def reading(record):
    return "\n".join(
        line for key, label in SECTIONS.items() for line in
        (f"**{label}**", *(f"- {item}" for item in record["status"][key]))
    )


def alignment(record):
    return "\n\n".join((
        "### Existing project macro input\n" + (citations(record) or "No source documents identified."),
        "### Planner's reading\n" + reading(record),
    ))


def attach_sources(store, record, question):
    """Keep the macro input alongside the complete pinned project on every planning turn."""
    if question["kind"] == "REVIEW" and not question["facts"]["Owner's words"].strip():
        question["facts"]["Source of brief"] = (
            "The brief identifies the project only. Cite the specific document or link the owner's reply.")
    cursor = store.cursor()
    root, manifest, view = _project(store, record["base"])
    question["execution"]["inspectProject"] = str(root)
    question["facts"]["Project inspection"] = view
    question["prompt"] += (
        "\nRead relevant source and tests in the pinned project directory, including files outside the "
        "macro input. Cite repository-relative paths. Stay within this view and do not run project code.")
    documents = {}
    for path, oid in record["sources"].items():
        if manifest.get(path) != oid:
            continue
        file = root / path
        row = {"blob": oid}
        # Inline a short source when that costs less than carrying its file address.
        if not cursor.vision or file.stat().st_size <= len(str(file).encode("utf-8")):
            try:
                content = file.read_bytes().decode("utf-8")
                if "\0" not in content:
                    row["content"] = content
            except UnicodeDecodeError:
                pass
        if "content" not in row:
            row["read_only_file"] = str(file)
        documents[path] = row
    question["facts"].update({SOURCES: documents, READING: reading(record)})
