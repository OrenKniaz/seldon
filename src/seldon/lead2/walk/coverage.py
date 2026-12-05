"""C15/C26: select saved checks by the outcomes they cover."""

from collections import defaultdict

from seldon.lead2.store.graph import Delta, PROOF
from . import replay
from .observations import observation


def stories(graph):
    rows = {}
    for ref, node in graph.nodes.items():
        if node["kind"] != "story":
            continue
        promises = {p for p in graph.follow(ref) if graph.nodes[p]["kind"] == "promise"}
        walks = {w for p in promises for w in graph.follow(p, PROOF) if graph.nodes[w]["kind"] == "walk"}
        walks |= {b for a, b in graph.links if a == ref and graph.nodes[b]["kind"] == "walk"}
        roles = {p["role"] for a, b in graph.links if b in walks | {ref}
                 and (p := graph.nodes[a])["kind"] == "person"}
        rows[ref] = dict(title=node.get("title") or node["story"], story=node["story"],
                         priority=node.get("priority", "must"), roles=sorted(roles),
                         promises=sorted(promises), walks=sorted(walks))
    return rows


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


def scope_id(item):
    return item["promise"], item["scenario"], item["role"]


def checklist(graph, stories):
    """One stable tuple ID, with all accepted story links retained."""
    rows = {}
    for story, info in stories.items():
        for promise, scenario, role in sorted(obligations(graph, story, info)[0]):
            key = "/".join((promise, scenario, role))
            row = rows.setdefault(key, dict(promise=promise, scenario=scenario, role=role, stories=[]))
            row["stories"].append(story)
    return rows


def local_required(required, excluded):
    return {scope for scope in required if "/".join(scope) not in excluded} if excluded else required


def tuples(row, *, owner_path=True):
    return {scope_id(item) for item in row.get("coverage", ()) if item["owner_path"] == owner_path}


def scoped(rows, story, required, *, owner_path=True):
    return [(row, scopes) for row in rows if story in row["stories"]
            if (scopes := tuples(row, owner_path=owner_path) & required)]


def outstanding(required, observations):
    return required.difference(*(scopes for _, scopes in observations))


def witnesses(rows, run):
    """Use fresh observations and saved checks that passed on this revision and commit."""
    sources = {run["source"], *run.get("replays", ())}
    return [row for row in rows if row.get("source") in sources
            and not row.get("build_limit") and not row.get("wrong_or_lost_result")
            and row.get("candidate") == run["candidate"] and row.get("revision") == run["revision"]
            and row.get("outcome") == "works" and row.get("coverage")]


def plan(store, before, after, prior, stories, selected):
    delta = Delta(before, after)
    affected, changed = delta.affected_stories(), delta.nodes
    reusable = {story: obligations(after, story, info)[0]
                for story, info in stories.items() if story not in affected}
    checks, followup = [], {}
    for ref in dict.fromkeys((*prior.get("results", {}).values(), *prior.get("notes", ()),
                             *prior.get("evidence", ()), *(row["ref"] for row in selected.values()))):
        row = observation(store, ref)
        if row.get("observations") or row.get("build_limit"):
            continue
        related = sorted(set(row["stories"]) & stories.keys())
        script = replay.script(store, row)
        if not related or not (script or row.get("coverage") or row.get("story") or row["id"] in selected):
            continue
        row["stories"] = related
        allowed = {scope for story in related for scope in reusable.get(story, ())}
        retained = [item for item in row["coverage"]
                    if scope_id(item) in allowed and not changed.intersection(scope_id(item))]
        if not script:
            followup[ref] = {**row, "diagnostic": "No saved script for this observation."}
        elif not retained:
            followup[ref] = {**row, "diagnostic": "The saved check has no current coverage."}
        else:
            checks.append({**row, "coverage": retained,
                           "stories": [story for story in related if story in reusable]})
    return affected, checks, followup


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
            passed.append({**current, "outcome": "works", "wrong_or_lost_result": False})
        else:
            followup[row["ref"]] = current
    return passed


def assignment(graph, stories, passed, followup, affected):
    due_stories = affected | {story for row in followup.values() for story in row["stories"]}
    due = {}
    for story, info in stories.items():
        required, gaps = obligations(graph, story, info)
        missing = outstanding(required, scoped(passed, story, required))
        if missing or (gaps and info["promises"]) or story in due_stories:
            due[story] = [dict(promise=p, scenario=s, role=r) for p, s, r in sorted(missing)]
    return due
