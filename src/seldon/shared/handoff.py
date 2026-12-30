"""C20/I10: freeze selected sources without making any one attachment a condition of starting."""

import os
import shutil
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from . import gitwork

GENERATED = {"node_modules", ".venv", "venv", "dist", "build", "out", "target", "__pycache__",
             ".next", ".cache", ".pytest_cache", ".tox", "coverage", "obj", "bin"}
MEDIA = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".aiff", ".ogg", ".mp4", ".mov", ".mkv",
         ".avi", ".webm", ".mxf", ".wmv", ".m4v", ".raw", ".tif", ".tiff", ".psd", ".png", ".jpg", ".jpeg"}


class Source(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    path: str | None = None
    why: str | None = None
    url: str | None = None

    @model_validator(mode="wrap")
    @classmethod
    def read(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            return cls()  # Report this entry alongside other unreadable sources.


class Handoff(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    dream: str
    quotes: list[str] = []
    sources: list[Source] = []


def private(name):
    name = name.casefold()
    return (name in {"sealed", ".git", ".ssh", ".aws", ".npmrc", ".netrc", ".pypirc", ".gnupg",
                     ".docker", "auth.json", "credentials.json", "credentials", "logins.csv",
                     "passwords.csv", ".git-credentials", "secrets.json", "logins.json", "passwords.txt"}
            or name.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
            or name.endswith((".seldon", ".key", ".pem", ".pfx", ".p12", ".ppk", ".kdbx")))


def large_media(path, size):
    return size >= 64 * 1024**2 and path.suffix.casefold() in MEDIA


def _folder(folder, notices):
    """Let Git choose its files. Else walk ordinary folders, following only internal links."""
    root = folder.resolve(strict=True)

    def walk(path, parents):
        try:
            actual = path.resolve(strict=True)
            if actual in parents or not actual.is_relative_to(root):
                notices.append(f"Left out {path.name}, its link loops or leaves the folder.")
                return
            if any(map(private, actual.relative_to(root).parts)):
                return
            if path.is_dir():
                if path.name.casefold() not in GENERATED or path == folder:
                    for child in path.iterdir():
                        if not private(child.name):
                            yield from walk(child, parents | {actual})
            else:
                yield path
        except (OSError, RuntimeError):
            notices.append(f"Left out {path.name}, it could not be read. Send it again if it matters.")

    files = b""
    if any((p / ".git").exists() for p in (folder, *folder.parents)):
        files = gitwork.git(folder, "ls-files", "-z", "--cached", "--others", "--exclude-standard", binary=True)
    if not files:  # No Git, or the owner chose a folder that Git ignores.
        yield from walk(folder, set())
        return
    for raw in dict.fromkeys(files.split(b"\0")):
        if not raw:
            continue
        relative = Path(raw.decode())
        if not any(map(private, relative.parts)):
            yield from walk(folder / relative, {root})


def _save(path, target, why, sources, notices):
    if private(path.name):
        notices.append(f"Left out {path.name}, it looks private. Send it again if it matters.")
        return False
    if not path.name or ":" in path.name:
        raise ValueError
    info = path.lstat()
    junction = os.name == "nt" and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    if stat.S_ISLNK(info.st_mode) or junction:
        parts = path.resolve(strict=True).relative_to(path.parent.resolve()).parts
        if any(map(private, parts)):
            raise ValueError
    folder = path.is_dir()
    saved = False
    for file in _folder(path, notices) if folder else [path]:
        try:
            info = file.stat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError
            if large_media(file, info.st_size):
                sources.append(dict(originalPath=str(file), bytes=info.st_size, why=why, status="not copied"))
                notices.append(f"{file.name} is large ({info.st_size:,} bytes). Listed without copying.")
                continue
            dest = target / file.relative_to(path) if folder else target
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(file, dest)
                dest.chmod(0o444)
            except OSError:
                dest.unlink(missing_ok=True)
                raise
            saved = True
        except (OSError, ValueError):
            notices.append(f"Left out {file.name}, it could not be read. Send it again if it matters.")
    return saved


def pin(handoff, root):
    sources, notices = [], []
    with TemporaryDirectory(dir=root) as temp:
        for number, item in enumerate(handoff.sources, 1):
            row = dict(why=" ".join((item.why or "").split()))
            label = f"source {number}"
            try:
                if item.url:
                    link = urlsplit(item.url)
                    if link.scheme not in {"http", "https"} or not link.hostname:
                        raise ValueError
                    row["url"] = link._replace(netloc=link.netloc.rsplit("@", 1)[-1]).geturl()
                if item.path and item.path.strip():
                    path = Path(os.path.abspath(item.path))
                    label = path.name
                    relative = Path(str(number)) / label
                    before = len(notices)
                    if _save(path, Path(temp) / relative, row["why"], sources, notices):
                        row["path"] = str(relative)
                    elif before == len(notices):
                        notices.append(f"Left out {label}, there were no files to save.")
                elif not item.url:
                    raise ValueError
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
                notices.append(f"Left out {label}, it could not be read. Send it again if it matters.")
            if "url" in row and "path" not in row:
                row["status"] = "not saved, only the address"
                notices.append(f"Link {number} ({link.hostname}) — {row['status']}.")
            if "url" in row or "path" in row:
                sources.append(row)
        if any("path" in s for s in sources):
            Path(temp).rename(root / "sources")
    return dict(dream=handoff.dream, sources=sources, notices=notices)
