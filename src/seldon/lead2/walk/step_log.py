"""Retain walk events through append failures."""

import json
import os
import sys
import time
from datetime import datetime, timezone


class W3StepLog:
    def __init__(self):
        self.pending = {}

    @staticmethod
    def append(path, lines):
        with path.open("a", encoding="utf-8") as out:
            out.writelines(lines)

    def event(self, path, step, **fields):
        entry = dict(at=datetime.now(timezone.utc).isoformat(), step=step, **fields)
        line = json.dumps(entry) + "\n"
        if path in self.pending:
            self.pending[path].append(line)
            return
        for attempt in range(2):
            try:
                self.append(path, [line])
                return
            except OSError:
                if attempt == 0:
                    time.sleep(0.05)
        self.pending[path] = [json.dumps({**entry, "primaryLogAppendDenied": True}) + "\n"]

    def flush(self):
        for path, lines in self.pending.items():
            try:
                self.append(path, lines)
            except OSError:
                fallback = path.with_name(f"{path.stem}-append-fallback-{os.getpid()}.jsonl")
                try:
                    self.append(fallback, lines)
                except OSError:
                    try:
                        sys.stderr.writelines(lines)
                    except OSError:
                        pass
