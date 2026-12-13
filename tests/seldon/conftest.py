"""Own the real status listener for browser journeys, including restart."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from seldon.lead2.pages import status_page
from seldon.shared import frontdoor


@pytest.fixture(autouse=True)
def status_process(tmp_path, monkeypatch, request):
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "home"))
    root = Path(frontdoor.__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    children = []

    def launch(registry):
        # Run the interpreter directly so the fixture owns the listening PID even on Windows.
        args = getattr(request, "param", ["-m", "seldon.lead2.pages.status_server"])
        child = subprocess.Popen([sys._base_executable, *args, str(registry)],
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        children.append(child)
        return child

    def stop():
        child = children.pop()
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)

    monkeypatch.setattr(status_page, "_launch", launch)
    yield stop
    while children:
        stop()
