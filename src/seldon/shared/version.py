"""Fingerprint the Python and browser code loaded by local servers."""

from hashlib import sha256
from pathlib import Path


def code_version():
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.suffix in {".py", ".js", ".cjs", ".css", ".html"}:
            digest.update(str(path.relative_to(root)).encode())
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()
