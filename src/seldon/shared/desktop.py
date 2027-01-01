"""C1/C20: keep provider and Git work off the person's desktop."""

import os
import shutil
import subprocess
from base64 import b64encode
from contextlib import suppress
from html import escape
from pathlib import Path

import playwright

DRIVER = Path(playwright.__file__).parent / "driver"
NODE = str(DRIVER / ("node.exe" if os.name == "nt" else "node"))


def environment(extra=None):
    env = {**os.environ, "PATH": os.pathsep.join((os.environ.get("PATH", os.defpath), str(DRIVER))),
            "SELDON_PLAYWRIGHT": str(DRIVER / "package"), **(extra or {}),
            "GIT_EDITOR": "true", "GIT_SEQUENCE_EDITOR": "true",
            "GIT_MERGE_AUTOEDIT": "no", "GIT_TERMINAL_PROMPT": "0",
            "BROWSER": "cmd /c exit 0 %s" if os.name == "nt" else "true %s"}
    preload = f'--require="{Path(__file__).with_name("current_kit.cjs").resolve().as_posix()}"'
    if preload not in env.get("NODE_OPTIONS", ""):
        env["NODE_OPTIONS"] = " ".join(filter(None, (env.get("NODE_OPTIONS"), preload)))
    return env


CHECK_TOOLS = """Web checks use headless Playwright. Only the product's own desktop window may open.
Operate controls as a person does, with real mouse, touch and keyboard input, including the combinations
people hold together. An event dispatched by script only proves its handler, not that the control works.
The headless kit gives pages a pretend mouse lock because a real one traps the person's own mouse.
Open pages that lock the mouse only through the kit and leave real capture to the person.
Exercise every observable part, including print content, PDF output and unchanged saved data when
printing. Native browser and system dialogs cannot be inspected or operated. Leave only the human
step for the demonstration. A scope decision cannot extend these tools or grant access."""

WRITE_RULE = ("The person is using this computer, so never open files or pages in desktop apps "
              "(start, Invoke-Item, explorer, notepad, or a desktop browser); check pages with the "
              "headless kit at {helper} and save screenshots as evidence.")

DESKTOP_CHECK = """For an embedded web UI, launch only the product's own test window with a private
localhost debugging port (Qt WebEngine QTWEBENGINE_REMOTE_DEBUGGING=<port>, Electron
--remote-debugging-port=<port>, WebView2 WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=<port>).
Once ready, use browser(null, check, {cdpEndpoint: 'http://127.0.0.1:<port>'}) from browser.cjs
to drive that window. Pass its exact page URL instead of null if there are multiple pages."""


MOCK = Path("design/approved-mock.html")
SHOT = MOCK.with_name("approved-mock-390.png")


def read_mock(path):
    with suppress(OSError, UnicodeError):
        return Path(path).read_text(encoding="utf-8")
    return ""


def approve_mock(scratch, name):
    """Make the owner's picked mock the approved look. False when its file is missing."""
    html = name and read_mock(Path(scratch) / "design" / name)
    if html:
        (Path(scratch) / MOCK).write_text(html, encoding="utf-8")
        (Path(scratch) / SHOT).unlink(missing_ok=True)
    return bool(html)


def read_screens(scratch, screens):
    result = []
    for row in screens:
        html = read_mock(Path(scratch) / "design" / row["file"]) if row["file"] else ""
        result.append({**row, "html": html, "screen_missing": not html})
    return result


def shown_mocks(scratch, decision):
    subject = decision.get("subject", {})
    files = subject.get("mock_files", {})
    galleries = subject.get("mock_screens", {})
    cards = []
    for group in decision.get("ask", {}).get("groups", []):
        for option in group["options"]:
            if name := files.get(option["id"]):
                html = read_mock(Path(scratch) / "design" / name)
                card = {**option, "file": name, "html": html, "screen_missing": not html.strip()}
                if screens := galleries.get(option["id"]):
                    card.pop("html")
                    card.update(screen_files=screens, screens=read_screens(scratch, screens))
                cards.append(card)
    return cards


def mock_cards(scratch, decision, approved):
    if approved and (screens := approved[-1][2].get("screens")):
        return shown_mocks(scratch, decision) or [
            {"label": approved[-1][2]["label"], "approved": True, "screens": read_screens(scratch, screens)}]
    image = ""
    if approved:
        with suppress(OSError):
            shot = (Path(scratch) / SHOT).read_bytes()
            if shot.startswith(b"\x89PNG\r\n\x1a\n"):
                image = "data:image/png;base64," + b64encode(shot).decode("ascii")
    return shown_mocks(scratch, decision) or ([
        {"label": approved[-1][2].get("label", "Approved look"), "html": read_mock(Path(scratch) / MOCK),
         "image": image, "approved": True}] if approved else [])


def stage_mock(scratch, workspace, *, external=False):
    """Copy the approved mock and its phone screenshot beside the build; return the builder's line."""
    scratch, area = Path(scratch), workspace / ".seldon"
    if not (scratch / MOCK).is_file():
        return ""
    if not (scratch / SHOT).is_file():
        capture_mock(scratch / MOCK)
    if external:
        return (f"Build the UI to the approved mock at {scratch / MOCK}. Match its layout, colours and type."
                + (f" Phone screenshot: {scratch / SHOT}." if (scratch / SHOT).is_file() else ""))
    (area / MOCK).parent.mkdir(parents=True, exist_ok=True)
    (area / ".gitignore").write_text("*\n", encoding="utf-8")
    staged = []
    for name in (MOCK, SHOT):
        with suppress(OSError):
            shutil.copyfile(scratch / name, area / name)
            staged.append(f".seldon/{name.as_posix()}")
    return (f"Build the UI to this approved mock (open {staged[0]}). Match its layout, colours and type."
            + (f" Phone screenshot: {staged[1]}." if len(staged) > 1 else "")) if staged else ""


MOCK_HEAD = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'">"""


def write_mock(path, html):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(MOCK_HEAD + html, encoding="utf-8")


def save_mocks(scratch, source, mocks):
    root = Path(scratch) / "design"
    files, galleries = {}, {}
    for number, (ref, row) in enumerate(mocks.items(), 1):
        stem = f"{source}-{number}"
        files[ref] = f"{stem}.html"
        if "screens" not in row:
            write_mock(root / files[ref], row["html"])
            continue
        screens = row["screens"]
        gallery, sections = [], []
        for index, screen in enumerate(screens, 1):
            label, html = escape(screen["label"]), screen["html"]
            name = None
            if html:
                name = files[ref] if len(screens) == 1 else f"{stem}-screen-{index}.html"
                write_mock(root / name, html)
            gallery.append({**{k: screen[k] for k in ("id", "label", "stories", "width", "height")
                               if k in screen}, "file": name})
            if name == files[ref]:
                continue  # The single screen is the builder's document.
            preview = (f'<iframe title="{label}" sandbox srcdoc="{escape(MOCK_HEAD + html)}"></iframe>'
                       if html else "<p>Screen not drawn</p>")
            sections.append(f"<section><h2>{label}</h2>{preview}</section>")
        galleries[ref] = gallery
        if not sections:
            continue
        write_mock(root / files[ref], """<style>body{font:16px system-ui;margin:12px}
section{margin-block:16px}h2{font-size:1.1rem}iframe{width:100%;height:560px;border:0}</style>"""
                   + "".join(sections))
    return files, galleries


def capture_mock(html):
    kit = Path(__file__).with_name("kit") / "browser.cjs"
    script = """
const fs = require('node:fs');
require(process.argv[1])('about:blank', async ({page, shot}) => {
  await page.context().route('**/*', route => route.abort());
  await page.setContent(fs.readFileSync(process.argv[2], 'utf8'));
  await shot('approved-mock');
}, {viewports: [{width: 390, height: 844}]}).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
"""
    with suppress(OSError, subprocess.SubprocessError):  # No preview is fine; the mock still shows.
        subprocess.run([NODE, "-e", script, str(kit), str(html)], check=True, timeout=40,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                       env=environment({"SELDON_EVIDENCE_DIR": str(html.parent)}))
