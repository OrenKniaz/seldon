"""C18/C26: observe the kit's foreground checks and retain the stalled position."""

import json
from pathlib import Path


class WalkStalled(RuntimeError):
    def __init__(self, result, diagnostics, session=None):
        self.diagnosis = result["walkStall"]
        self.session = session
        self.diagnostics = str(diagnostics)
        self.cleanup_verified = result["cleanupVerified"]


class WalkActivity:
    advanced = False  # Replay activity can reset silence only.

    def __init__(self, activity):
        self.path = Path(str(activity) + ".jsonl")
        self.offset = self.path.stat().st_size if self.path.is_file() else 0
        self.active = {}
        self.stalled = None

    def poll(self, now, silence):
        try:
            with self.path.open("rb") as file:
                file.seek(self.offset)
                lines, newline, _ = file.read().rpartition(b"\n")
        except FileNotFoundError:
            return False
        self.offset += len(lines) + len(newline)
        progressed = False
        for raw in lines.split(b"\n") if newline else ():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if (not isinstance(row, dict) or not isinstance(check := row.get("check"), str)
                    or type(pid := row.get("pid")) is not int):
                continue
            key = pid, check
            kind = row.get("kind")
            if kind == "start":
                self.active[key] = (now + silence, {
                    "check": check, "story": "", "lastStep": "", "steps": [], "expected": row.get("expected", ""),
                })
                progressed = True
            elif key in self.active:
                _, current = self.active[key]
                if kind == "finish":
                    del self.active[key]
                elif kind == "expect":
                    current.update({name: row[name] for name in ("story", "expected")
                                    if isinstance(row.get(name), str) and row[name]})
                elif kind == "step" and isinstance(step := row.get("id"), str) and step.strip():
                    current["lastStep"] = step
                    current["steps"].append(step)
                    if isinstance(row.get("expected"), str) and row["expected"]:
                        current["expected"] = row["expected"]
                    self.active[key] = now + silence, current
                    progressed = True
        return progressed

    def quiet(self, now):
        self.stalled = next((row for end, row in self.active.values() if now >= end), None)
        return self.stalled is not None


def artifact(folder, value):
    name = value.strip().replace("\\", "/") if isinstance(value, str) else ""
    path = folder / name
    root = folder / "findings"
    try:
        if (path.is_relative_to(root) and path.resolve() == path
                and not any(part.lower().startswith(".env") for part in path.relative_to(root).parts)
                and path.is_file()):
            return path.relative_to(folder).as_posix()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def step_ids(row):
    keys = row.get("evidenceIds")
    return {k for k in keys if isinstance(k, str)} if isinstance(keys, list) else set()


def phase_witnesses(scope, receipts):
    """A recovery needs a different witness from the ordinary action."""
    files = {}
    for _, row in receipts:
        for key in row["evidenceIds"]:
            files.setdefault(key, set()).add(row["identity"])
    for ref, row in receipts:
        for key in row["evidenceIds"]:
            if key in scope:
                after = scope[key].get("after")
                if row["failed"] or not after or after in files and row["identity"] not in files[after]:
                    yield key, ref, row


def witnessed(folder, ledger, scope):
    """Progress only. Release still checks the candidate, holds and open questions."""
    receipts = []
    for group, field in (("findings", "replayPath"), ("positiveProofClaims", "witness")):
        rows = ledger.get(group)
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            failed = group == "findings"
            if failed and str(row.get("mustFix")).strip().lower() == "false":
                continue  # A small fault still needs separate proof of the result.
            claim = row.get("id") and row.get("symptom") if failed else row.get("claim")
            if not isinstance(claim, str) or not claim.strip():
                continue
            if file := artifact(folder, row.get(field)):
                try:
                    identity = (folder / file).stat().st_ino
                except OSError:
                    continue
                receipts.append((None, dict(evidenceIds=step_ids(row), identity=identity, failed=failed)))
    return {key for key, _, _ in phase_witnesses(scope, receipts)}


class LedgerActivity:
    """Output keeps the silence watch alive. Each assigned step can renew the work window once."""

    def __init__(self, folder):
        self.folder = folder
        self.ledger = folder / "findings/findings.json"
        self.steps = json.loads((folder / "checklist.json").read_bytes())["steps"]
        self.remaining = set(self.steps)
        self.version = None
        self.high_water = self.bytes_seen = 0
        self.stalled = None
        self.poll(0, 0)

    def poll(self, now, silence):
        self.advanced = False
        try:
            if self.ledger.resolve() != self.ledger:
                return False
            info = self.ledger.stat()
            version = info.st_mtime_ns, info.st_size
            if version == self.version:
                return False
            self.version = version
        except (OSError, RuntimeError):
            return False
        # A browser script may still be writing a checkpoint between complete rows.
        grew = info.st_size > self.bytes_seen
        self.bytes_seen = max(self.bytes_seen, info.st_size)
        try:
            body = json.loads(self.ledger.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return grew
        if not isinstance(body, dict):
            return grew
        if self.remaining and (fresh := self.remaining & witnessed(self.folder, body, self.steps)):
            self.remaining -= fresh
            self.advanced = True
        count = sum(len(rows) for name in ("findings", "positiveProofClaims", "ownerQuestions", "notTried")
                    if isinstance((rows := body.get(name)), list))
        if count <= self.high_water:
            return grew or self.advanced
        self.high_water = count
        return True

    def quiet(self, now):
        self.stalled = {"check": "w3", "ledgerRows": self.high_water}
