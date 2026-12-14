"""The builder owns meaning. Seldon carries the assigned IDs through successive returns."""

from seldon.shared.schema import array, choice, obj
from .build_brief import STRING
from .items import catalog

REPORT = array(obj(id=STRING, status=choice("met", "not_yet", "blocked"), evidence=STRING,
                   advanced={"type": "boolean"}, progress=STRING, owner_need=STRING,
                   environment_check=STRING, conflicting_rule=STRING))

GUIDE = """Remaining outcomes define done, including approved changes. Report each listed ID in outcomes.
Owner-approved scope overrides generic house rules. Keep generated files out of Git unless explicitly
approved for tracking. Stage any such ignored files by exact path for Seldon to commit. Never include
secrets or exceed granted access. If a real conflict remains, finish independent work and report
the rule and what it requires in conflicting_rule on the affected outcome. Otherwise leave it empty.
Use met with evidence (tests or commands you ran and what happened), not_yet for unfinished
work, blocked only for a specific input only the owner can provide. Put that request in
owner_need with action, limits and duration. Leave unused fields empty. Set advanced
only for material progress on that ID this turn. Summarize progress and what remains.
Preserve completed work and report any regression by ID. Finish all independent work around
a clearly labelled local stand-in within the approved limits. Keep the real outcome open.
The Mission is already approved. Report done when this wave is ready for independent QA.
Leave independent QA to Seldon. Reuse Owner decisions by ID. Report only materially new needs. In dependencies give new links
from a listed access ID to affected promises or its revised need in access_change. A promise can require
several inputs. Leave unplanned needs unlinked.
Leave Git commits to Seldon. Start summary with a short commit subject describing the actual
changes, including partial work or repairs. Put any details on subsequent lines."""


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


def attach(facts, due, previous, grants, held):
    if previous:
        facts["Previous progress"] = previous
    facts["Remaining outcomes"] = {
        key: label for key, label in due.items()
        if previous.get(key, {}).get("status", "not_yet") == "not_yet"
        or key not in held and grants.keys() & set(previous[key].get("inputs", ()))
    }


def collect(facts, answer, inputs):
    previous = facts.get("Previous progress", {})
    reports = {row["id"].lstrip("$"): row for row in answer["outcomes"]}
    requested = facts["Remaining outcomes"]
    result = {key: dict(row) for key, row in previous.items()}
    for key in sorted(requested.keys() | (reports.keys() & previous.keys())):
        row = reports.get(key, {})
        status = row.get("status", "not_yet")
        rule = row.get("conflicting_rule")
        if rule or (status == "met" and not row["evidence"]) or (status == "blocked" and not row["owner_need"]):
            status = "not_yet"
        old = previous.get(key, {})
        item = dict(label=requested.get(key, old.get("label")), status=status)
        if status == "blocked":
            item.update(need=row["owner_need"], probe=row["environment_check"])
        if status == "not_yet":
            item["advanced"] = row.get("advanced", False)
            item["reported"] = row.get("status") == status
            if rule:
                item["conflicting_rule"] = rule
        if progress := row.get("progress") or old.get("progress"):
            item["progress"] = progress
        if row.get("evidence"):
            item["evidence"] = row["evidence"]
        result[key] = item
    for key, row in result.items():
        if row["status"] == "blocked":
            row["inputs"] = inputs(key)
    return result
