"""C13/C26: paths to the shipped, on-demand coaching recipes."""

from pathlib import Path

from seldon.shared import features


def pointers(*names):
    if not features.enabled("lead2Skills"):
        return {}
    root = Path(__file__).parent
    return {"Skills (open a file only when its recipe is useful)": {
        name: (root / name / "SKILL.md").as_posix() for name in names
    }}
