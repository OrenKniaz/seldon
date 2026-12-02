"""C15/C26: select saved checks by the outcomes they cover."""

from collections import defaultdict

from seldon.lead2.store.graph import Delta, PROOF
from . import replay
from .observations import observation


def obligations(graph, story, info):
    """Derive coverage from accepted links. Scenario roles refine the story's default roles."""
    roles = defaultdict(set)
    for source, target in graph.links:
        if graph.nodes[source]["kind"] == "person":
            roles[target].add(source)
    direct = {walk for source, walk in graph.links if source == story and walk in info["walks"]}
    required, missing = set(), set()
    if not info["promises"]:
        missing.add("promise")
    if not info["walks"]:
        missing.add("scenario")
    if not any(roles[ref] for ref in [story, *info["walks"]]):
        missing.add("role")
    for promise in info["promises"]:
        walks = (graph.follow(promise, PROOF) & set(info["walks"])) | direct
        if not walks:
            missing.add("scenario")
        for scenario in walks:
            actors = roles[scenario] or roles[story]
            if not actors:
                missing.add("role")
            required.update((promise, scenario, role) for role in actors)
    if roles[story] - {role for _, _, role in required}:
        missing.add("scenario")
    return required, sorted(missing)


def scope(row, required, *, owner_path=True):
    observed = {(item["promise"], item["scenario"], item["role"]) for item in row.get("coverage", ())
                if item["owner_path"] == owner_path}
    return sorted(observed & required)


def witnesses(rows, run):
    """Release evidence comes from the walk itself, on this revision and commit."""
    return [row for row in rows if row.get("source") == run.get("source") and not row.get("replay")
            and not row.get("build_limit") and not row.get("wrong_or_lost_result")
            and row.get("candidate") == run["candidate"] and row.get("revision") == run["revision"]
            and row.get("outcome") == "works" and row.get("coverage")]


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
