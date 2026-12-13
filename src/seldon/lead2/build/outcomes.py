"""The builder owns meaning. Seldon carries the assigned IDs through successive returns."""

from seldon.shared.schema import array, choice, obj
from .build_brief import STRING
from .items import catalog

REPORT = array(obj(id=STRING, status=choice("met", "not_yet", "blocked"), evidence=STRING,
                   advanced={"type": "boolean"}, progress=STRING, owner_need=STRING,
                   environment_check=STRING, access_change=STRING))

GUIDE = """Remaining outcomes define done, including approved changes. Report each listed ID in outcomes.
Use met with evidence (tests or commands you ran and what happened), not_yet for unfinished
work, blocked only for a specific input only the owner can provide. Put that request in
owner_need with action, limits and duration. Leave unused fields empty. Set advanced
only for material progress on that ID this turn. Summarize progress and what remains.
Preserve completed work and report any regression by ID. Finish all independent work around
a clearly labelled local stand-in within the approved limits. Keep the real outcome open.
In dependencies group shared needs by access ID with affected IDs in promises. Respect prior
answers. Only fill access_change if new facts change the need."""


def assigned(store, spec, graph, job):
    """The assigned stories plus changes to the already delivered prefix since its demo."""
    # Scope already excludes future stories. Subtract unchanged earlier work only.
    prior = set(job["preserve"])
    due = {key for key, node in graph.nodes.items() if node["kind"] in ("story", "promise")}
    if prior:
        point = store.read(store.read(job["previous"])["point"])
        before = spec.snapshot(point["revision"]).graph
        preserved = prior | {key for story, key in before.links if story in prior}
        due -= {key for key in preserved if graph.nodes.get(key) == before.nodes.get(key)}
        due.update(key for story, key in graph.links if story not in prior and graph.nodes[key]["kind"] == "promise")
        due.update(key for story, key in set(graph.links) - set(before.links)
                   if story in prior and graph.nodes[key]["kind"] == "promise")
    return catalog(graph, due)


def attach(facts, due, previous, grants):
    if previous:
        if grants:
            for row in previous.values():
                row.pop("change", None)
        facts["Previous progress"] = previous
    facts["Remaining outcomes"] = {
        key: label for key, label in due.items()
        if previous.get(key, {}).get("status", "not_yet") == "not_yet"
        or previous[key].get("access") in grants
    }


def collect(facts, answer, aliases):
    previous = facts.get("Previous progress", {})
    reports = {row["id"].lstrip("$"): row for row in answer["outcomes"]}
    requested = facts["Remaining outcomes"]
    result = {key: dict(row) for key, row in previous.items()}
    for key in sorted(requested.keys() | (reports.keys() & previous.keys())):
        row = reports.get(key, {})
        status = row.get("status", "not_yet")
        if (status == "met" and not row["evidence"]) or (status == "blocked" and not row["owner_need"]):
            status = "not_yet"
        old = previous.get(key, {})
        item = dict(label=requested.get(key, old.get("label")), status=status)
        if status == "blocked":
            item.update(need=row["owner_need"],
                        probe=row["environment_check"], change=row["access_change"])
        if status == "not_yet":
            item["stalls"] = 0 if row.get("advanced") else old.get("stalls", 0) + 1
        if progress := row.get("progress") or old.get("progress"):
            item["progress"] = progress
        if row.get("evidence"):
            item["evidence"] = row["evidence"]
        result[key] = item
    for key, row in result.items():
        if row["status"] == "blocked":
            row["access"] = aliases.get(key, key)
    return result
