"""C2/C26: map app operations and stage the runner-owned stress sequences."""

import json
from pathlib import Path

from seldon.lead2.build import build_brief
from seldon.shared.schema import TEXT, choice, obj
from . import replay

ITEMS = {
    "stale": ("preserve", "warn", "preserve-or-warn"),
    "repeat": ("single-write",),
    "blank": ("reject",),
    "reload": ("preserve-draft", "discard-draft"),
    "back": ("no-resubmit",),
}
SCHEMA = obj(**{item: obj(policy=choice("unavailable", "unspecified", *policies),
                        approved_id=build_brief.STRING, reason=TEXT,
                        severity=choice("Critical", "Major", "Standard", "Minor"))
                for item, policies in ITEMS.items()})
BRIEF = """Map the kit operations to the running app. Use ordinary product actions and disposable data.
For each capability that exists, save checks/walk/lean-adapters/ITEM.cjs as a CommonJS object
even if the policy is unspecified. Map only the primitives for that item. The runner owns their order.
- fixture() sets up disposable data and returns {record}, an opaque handle for the app action or record.
  Stale and reload include initial and first for the visible starting value and the draft. Stale also
  includes second, a distinct competing draft. Repeat and back only include first if a form needs editing.
- open(record) opens the app action. For stale use two independent sessions on the same record.
- read(session) reads the visible form value. edit(session, value) enters data without submitting.
- save(session) performs the normal action: a tap, a submit or a save. Return observed feedback,
  using 'conflict' only for an observed conflict warning.
- persisted(record) gets a fresh read of the stored value for stale and reload.
- count(record) reads the durable action or record count through the app for repeat, blank and back.
  A direct tap needs only fixture, open, save and count. An append-only form can count its submitted
  records or events, including invalid ones if the app creates them.
- reload(session) reloads the in-progress session and returns it. back(session) navigates back.
Use unavailable when the capability does not exist and unspecified when the approved behavior
does not decide the result. For a specified policy cite its approved promise or decision ID.
Assign severity by owner impact if the agreed outcome failed. Use the existing walk kit to own
processes. Keep multi-step checks and assertions in the runner."""


def materialize(workspace, answer, approved):
    root = Path(workspace) / replay.SUITE
    root.mkdir(parents=True, exist_ok=True)
    for item, entry in answer.items():
        policy = entry["policy"]
        if policy == "unavailable":
            continue
        adapter = root / "lean-adapters" / f"{item}.cjs"
        if not adapter.is_file() or adapter.resolve() != adapter.absolute():
            continue
        if entry["approved_id"] not in approved:
            policy = "unspecified"
        name = filename(item)
        (root / name).write_text(
            "const run = require('../kit/lean-kit.cjs');\n"
            f"const app = require('./lean-adapters/{adapter.name}');\n"
            f"module.exports = activity => run({json.dumps(item)}, {json.dumps(policy)}, app, activity);\n",
            encoding="utf-8",
        )
        yield item, name


def filename(item):
    return f"lean-kit-{item}.cjs"


def stage(workspace):
    from shutil import copyfile

    source = Path(__file__).with_name("lean-kit.cjs")
    target = Path(workspace) / "checks" / "kit" / source.name
    if target.is_symlink():
        target.unlink()
    copyfile(source, target)
