"""C15/C26: select saved checks by the outcomes they cover."""

from collections import defaultdict

from seldon.lead2.store.graph import Delta
from . import replay
from .walk_record import observation


def plan(store, before, after, prior, stories, selected):
    delta = Delta(before, after)
    kept = delta.promises()["kept"].keys()
    checks, followup = [], {}
    for ref in dict.fromkeys((*prior.get("results", {}).values(), *prior.get("notes", ()),
                             *prior.get("evidence", ()), *(row["ref"] for row in selected.values()))):
        row = observation(store, ref)
        if row.get("observations") or row.get("build_limit"):
            continue
        related = sorted(set(row["stories"]) & stories.keys())
        promises = set(row.get("promises", ()))
        script = replay.script(store, row)
        if not related or not (script or promises or row.get("story") or row["id"] in selected):
            continue
        row["stories"] = related
        if not script:
            followup[ref] = {**row, "diagnostic": "No saved script for this observation."}
        elif not promises or not promises <= kept:
            followup[ref] = {**row, "diagnostic": "Saved check coverage is unknown or includes a superseded outcome."}
        else:
            checks.append(row)
    return delta.affected_stories(), checks, followup


def observed(store, source, checks, followup):
    receipt = store.read(source)
    stalled = receipt.get("walkStall", {}).get("check")
    passed = []
    for row in checks:
        name = replay.script(store, row)
        outcome = receipt["outcomes"].get(name, "stalled" if name == stalled else "unavailable")
        current = {**row, "check": name, "replay": source, "replayOutcome": outcome,
                   "diagnostic": receipt["diagnostics"].get(name, receipt["reason"]),
                   "screenshot": row.get("screenshot") if row.get("screenshot") in receipt["artifacts"] else ""}
        if outcome == "passed":
            passed.append(current)
        else:
            followup[row["ref"]] = current
    return passed


def stories_to_walk(stories, chosen, passed, followup):
    """A story is covered when each of its promises has a current passing check."""
    due = chosen | {story for row in followup.values() for story in row["stories"]}
    covered = defaultdict(set)
    for row in passed:
        for story in row["stories"]:
            covered[story].update(row["promises"])
    return {story: row for story, row in stories.items()
            if story in due or not set(row["promises"]) <= covered[story]}
