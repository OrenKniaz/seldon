"""C24: pin the original project sources and keep the planner's reading alongside them."""

from pathlib import Path, PurePosixPath

from seldon.lead2.build import build_brief
from seldon.shared import gitwork, inference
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


def survey(store, provider, kickoff):
    base = kickoff["existingBase"]
    manifest = {}
    for entry in gitwork.tree_entries(store.project, base):
        header, raw = entry.split(b"\t", 1)
        mode, _, oid = header.decode().split()
        path = raw.decode("utf-8")
        if mode in {"100644", "100755"} and not any(
            part.casefold().startswith(".env") for part in PurePosixPath(path).parts
        ):
            manifest[path] = oid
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
        **{"Pinned Git files (path to blob hash)": manifest, "Additional owner direction": kickoff["words"]},
    )
    question["execution"].update(inspectProject=str(store.project), candidate=base)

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
    """Show originals at intake. Later turns can read the same blobs without a shell."""
    if question["kind"] == "REVIEW" and not question["facts"]["Owner's words"].strip():
        question["facts"]["Source of brief"] = (
            "The brief identifies the project only. Cite the specific document or link the owner's reply.")
    cursor = store.cursor()
    root = Path(cursor.scratch) / "planning-sources"
    documents = {}
    for path, oid in record["sources"].items():
        file = root / f"{oid}.txt"
        if not file.is_file():
            root.mkdir(exist_ok=True)
            data = gitwork.git(store.project, "cat-file", "blob", oid, binary=True)
            staged = file.with_suffix(".tmp")
            staged.write_bytes(data)
            staged.replace(file)
        row = {"blob": oid}
        # Inline a short source when that costs less than carrying its file address.
        if not cursor.vision or file.stat().st_size <= len(str(file).encode("utf-8")):
            row["content"] = file.read_bytes().decode("utf-8")
        else:
            row["read_only_file"] = str(file)
            question["execution"]["inspectProject"] = str(root)
        documents[path] = row
    question["facts"].update({SOURCES: documents, READING: reading(record)})
