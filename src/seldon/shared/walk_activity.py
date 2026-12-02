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
