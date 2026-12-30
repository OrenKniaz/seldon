"""C20/I10: freeze the chat's selected sources before starting the run."""

import os
import re
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, HttpUrl


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    path: str
    why: str
    url: HttpUrl | None = None


class Handoff(BaseModel):
    model_config = Source.model_config
    dream: str
    quotes: list[str]
    sources: list[Source] = []


def private(name):
    name = name.casefold()
    return (name in {"sealed", ".git", ".ssh", ".aws", ".npmrc", ".netrc", ".pypirc",
                     ".gnupg", ".docker", "auth.json"}
            or name.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
            or name.endswith((".seldon", ".key", ".pem", ".pfx", ".p12", ".ppk", ".kdbx"))
            or re.search(r"(^|[._ -])((api)?keys?|secrets?|credentials?|logins?|passwords?|tokens?)"
                         r"([._ -]|$)", name))


def _excluded(path):
    info = path.lstat()
    return (private(path.name) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)))


def _skip(folder, names):
    return [name for name in names if _excluded(Path(folder) / name)]


def _copy(source, target):
    shutil.copyfile(source, target)
    Path(target).chmod(0o444)


def pin(handoff, root):
    if not handoff.dream.strip() or not handoff.quotes or any(not q.strip() for q in handoff.quotes):
        raise ValueError("Give a macro dream and the owner's exact words.")
    sources = []
    with TemporaryDirectory(dir=root) as temp:
        for number, item in enumerate(handoff.sources, 1):
            if not item.path.strip():
                raise ValueError("Supply a local path for each source.")
            path = Path(os.path.abspath(item.path))
            if not item.why.strip() or len(item.why.splitlines()) != 1:
                raise ValueError("Give one line on why each source matters.")
            if item.url and (item.url.username or item.url.password or item.url.query or item.url.fragment):
                raise ValueError("Use a public link without login, query or fragment and a local copy.")
            if (_excluded(path) or any(private(p) for p in path.parts) or path.resolve() != path
                    or root.is_relative_to(path) or ":" in path.name):
                raise ValueError("Choose a regular public file or folder outside the run, without links.")
            relative = Path(str(number)) / path.name
            target = Path(temp) / relative
            target.parent.mkdir()
            if path.is_dir():
                shutil.copytree(path, target, ignore=_skip, copy_function=_copy)
                if not any(file.is_file() for file in target.rglob("*")):
                    raise ValueError("Choose a folder containing public files.")
            else:
                _copy(path, target)
            sources.append({**item.model_dump(mode="json", exclude_none=True), "path": str(relative)})
        if sources:
            Path(temp).rename(root / "sources")
    return dict(dream=handoff.dream, sources=sources)
