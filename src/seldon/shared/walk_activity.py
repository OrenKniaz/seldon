"""C18/C26: observe the kit's foreground checks and retain the stalled position."""

import json
from pathlib import Path


class WalkStalled(RuntimeError):
    def __init__(self, result, diagnostics):
        self.diagnosis = result["walkStall"]
        self.diagnostics = str(diagnostics)
        self.cleanup_verified = result["cleanupVerified"]


class WalkActivity:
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


class LedgerActivity:
    """Use the existing foreground silence window for incremental walker evidence."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.version = None
        self.high_water = self.bytes_seen = 0
        self.stalled = None
        self._progressed()

    def _progressed(self):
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
        count = sum(len(rows) for name in ("findings", "positiveProofClaims", "ownerQuestions", "notTried")
                    if isinstance((rows := body.get(name)), list))
        if count <= self.high_water:
            return grew
        self.high_water = count
        return True

    def poll(self, now, silence):
        return self._progressed()

    def quiet(self, now):
        self.stalled = {"check": "w3", "ledgerRows": self.high_water}
