"""Put the agreed project pages on the candidate line before its first dependent build."""

import logging
import os
from dataclasses import replace
from itertools import zip_longest
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from seldon.shared import gitwork
from . import handbook

LOG = logging.getLogger(__name__)
SKIPPED = "Project pages skipped. The build follows the approved plan."
IDENTITY = "Set the project's Git user name and email before the next approval."


def _difference(root, blob, text):
    # Point to the first difference without copying arbitrary repository content into chat.
    existing = gitwork.git(root, "cat-file", "blob", blob, binary=True).splitlines()
    for i, (old, new) in enumerate(zip_longest(existing, text.encode().splitlines()), 1):
        if old != new:
            return f" Line {i} in the proposal: " + (new.decode() if new is not None else "end of page")
    return " Only the line endings differ."


def _entries(root, candidate):
    entries = {}
    for entry in gitwork.git(root, "ls-tree", "-rzt", candidate, binary=True).split(b"\0"):
        meta, _, raw = entry.partition(b"\t")
        if raw.lower().split(b"/", 1)[0] == b"docs":
            name = raw.decode("utf-8", "surrogateescape")
            mode, _, oid = meta.decode().split()
            key = name.casefold()
            entries[key] = (name, mode, oid) if key not in entries else ("", "", None)
    return entries


def _target(entries, path):
    """An empty string means new file. A directory, alias or unsafe parent is never writable."""
    for parent in Path(path).parents:
        name = parent.as_posix()
        if entries.get(name.casefold(), (name, "040000"))[:2] != (name, "040000"):
            return None
    name, mode, oid = entries.get(path.casefold(), (path, "100644", ""))
    return oid if name == path and mode == "100644" else None


def _identity(root):
    return {field: gitwork.git(root, "config", "--default", "", "--get", "user." + field)
            for field in ("name", "email")}


def offer(store, spec, cursor, gate, revision):
    if gate == "B":
        if os.getenv("SELDON_SPEC_DOCS") != "1":
            return
    elif not cursor.B or "pageBase" not in store.read(cursor.B)["subject"]:
        return
    graphs = handbook.history(spec, revision)
    tracked = {path: blob for _, _, record in store.records("lead2_project_pages")
               for path, blob in record["blobs"].items()}
    try:
        return _draft(store.project, cursor, graphs, tracked)
    except (OSError, TimeoutExpired, RuntimeError, ValueError, LookupError, TypeError):
        LOG.exception("Could not prepare project pages for revision %s", revision)
        return {}, [SKIPPED + " Could not prepare the documents. See the run log."]


def _draft(root, cursor, graphs, tracked):
    from seldon.shared.owner_card_text import clean_text

    draft = handbook.compose(graphs)
    if not draft["coverageComplete"]:
        return {}, [SKIPPED + " Missing passages: " + ", ".join(draft["missingPassages"])]
    omitted = {row["page"] for row in draft["privateReferences"]}
    notices = [f"Skipped docs/design/{r['page']}, private reference on line {r['line']}."
               for r in draft["privateReferences"]]
    entries = _entries(root, cursor.candidate)
    for page, text in draft["pages"].items():
        if page in omitted:
            continue
        path = "docs/design/" + page
        if clean_text(text, root, cursor.scratch) != text:
            omitted.add(page)
            for i, line in enumerate(text.splitlines(), 1):
                if clean_text(line, root, cursor.scratch) != line:
                    notices.append(f"Skipped {path}, local reference on line {i}.")
            continue
        blob = _target(entries, path)
        if blob != tracked.get(path, ""):
            if blob and blob == gitwork.git(root, "hash-object", "--stdin", data=text.encode()):
                continue
            omitted.add(page)
            delta = _difference(root, blob, text) if blob else ""
            notices.append(f"Keeping the project edit to {path}.{delta} Does it change the agreement? "
                           "Use Other to revise it. The build follows the approved plan.")
    if omitted:
        draft = handbook.compose(graphs, omitted)
    pages = {}
    for page, text in draft["pages"].items():
        path = "docs/design/" + page
        if page not in omitted and _target(entries, path) == tracked.get(path, ""):
            if not tracked.get(path) or tracked[path] != gitwork.git(root, "hash-object", "--stdin", data=text.encode()):
                pages[path] = text
    if pages and not all(_identity(root).values()):
        return {}, [*notices, SKIPPED + " " + IDENTITY]
    return pages, notices


def _commit(root, cursor, base, pages):
    if base != cursor.candidate:
        before, now = _entries(root, base), _entries(root, cursor.candidate)
        if any(_target(before, p) != _target(now, p) for p in pages):
            return {}, None, SKIPPED + " The files changed. Review them at the next approval."
    identity = _identity(root)
    if not all(identity.values()):
        return {}, None, SKIPPED + " " + IDENTITY
    with TemporaryDirectory(dir=cursor.scratch) as directory:
        env = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
        gitwork.git(root, "read-tree", cursor.candidate, env=env)
        blobs = {p: gitwork.git(root, "hash-object", "-w", "--stdin", data=text.encode())
                 for p, text in pages.items()}
        rows = "".join(f"100644 {oid}\t{path}\0" for path, oid in blobs.items())
        gitwork.git(root, "update-index", "-z", "--index-info", data=rows.encode(), env=env)
        tree = gitwork.git(root, "write-tree", env=env)
        for field, value in identity.items():
            env["GIT_AUTHOR_" + field.upper()] = env["GIT_COMMITTER_" + field.upper()] = value
        candidate = gitwork.git(root, "-c", "user.useConfigOnly=true", "commit-tree", tree, "-p", cursor.candidate,
                                "-m", "Document the agreed product behavior", env=env)
    return blobs, candidate, ""


def publish(store, spec):
    cursor = store.cursor()
    if not cursor.B or "pageBase" not in store.read(cursor.B)["subject"]:
        return False
    scope = spec.scope_revision() or 0
    approval = spec.decision("scope", scope) if scope > spec.pins()["B"] else cursor.B
    receipt = store.read(approval)
    if any(row["approval"] == approval for _, _, row in store.records("lead2_project_pages")):
        return False
    if "request" in receipt:
        base = receipt["subject"].get("pageBase")
        if not base:
            return False
        pages = store.read(receipt["request"])["ask"]["projectPages"]
        if not pages:
            return False
        notices = []
    else:
        base = cursor.candidate
        pages, notices = offer(store, spec, cursor, "scope", scope)
    try:
        blobs, candidate, notice = _commit(store.project, cursor, base, pages) if pages else ({}, None, "")
    except (OSError, TimeoutExpired, RuntimeError, ValueError):
        LOG.exception("Could not commit project pages for %s", approval)
        blobs, candidate, notice = {}, None, SKIPPED + " Could not write the documents. See the run log."
    with store.transaction():
        if store.cursor() != cursor:
            return True
        store.record("lead2_project_pages", dict(approval=approval, candidate=candidate, blobs=blobs,
                                                 revision=receipt["subject"]["lead2_revision"],
                                                 notice="\n".join(filter(None, [*notices, notice]))))
        if candidate:
            store.cursor(replace(cursor, candidate=candidate))
    return True
