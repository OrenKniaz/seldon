"""C9/R15: bind builder work labels to stable plan IDs and route typed statuses."""

from seldon.lead2.common import repeated_work as loop
from .build_brief import promise_refs

ENV = "built_unverified_env"
BLOCKED = "blocked_by"
LIMIT = "cannot_complete"
ITEM = "lead2_plan_work"


def typed(row):
    return row.get("status") in {ENV, BLOCKED, LIMIT} or bool(row.get("plan_id") or row.get("reason"))


def catalog(graph):
    return {ref: row.get("result", row.get("story", "")) for ref, row in graph.nodes.items()
            if row["kind"] in {"promise", "story"}}


def known(store, graph):
    return catalog(graph) | {ref: row["check"] for ref, _, row in store.records(ITEM)}


def normalise(store, graph, answer, assigned):
    aliases = promise_refs(graph)
    plan = known(store, graph)
    remembered = {row["label"]: ref for ref, _, row in store.records(ITEM)}
    ids = {}
    rows = answer["remaining"]
    for row in rows:
        label, hint = row["id"], row.get("plan_id", "")
        key = aliases.get(hint, hint)
        if key not in plan:
            key = aliases.get(label, label)
        if key not in plan and key not in assigned and typed(row):
            key = remembered.get(label)
            if key is None:
                key = store.record(ITEM, {"label": label, "check": row["check"]})
                remembered[label] = key
        ids[label] = key

    for row in rows:
        dependency = row.get("blocked_by")
        if row.get("status") == BLOCKED and dependency and dependency not in ids:
            key = aliases.get(dependency, dependency)
            if key not in plan and key not in assigned:
                key = remembered.get(dependency)
                if key is None:
                    key = store.record(ITEM, {"label": dependency, "check": row["reason"] or dependency})
                    remembered[dependency] = key
            ids[dependency] = key

    def canonical(key):
        return ids.get(key) or aliases.get(key) or remembered.get(key) or key

    answer["remaining"] = [
        {**row, "id": canonical(row["id"]), "blocked_by": canonical(row["blocked_by"]) if row["blocked_by"] else ""}
        if typed(row) else {"id": canonical(row["id"]), "check": row["check"]}
        for row in rows
    ]
    for field in loop.RETURN_FIELDS:
        answer[field] = [{**row, "id": canonical(row["id"])} for row in answer.get(field, ())]
    for row in answer["remaining"]:
        if row.get("status") == LIMIT:
            answer["cannot_complete"].append(dict(id=row["id"], reason=row["reason"],
                                                 owner_need=row["owner_action"], environment_bound=False))
        elif (row.get("status") == "in_progress" and row["reason"]
              and not any(decision["id"] == row["id"] for decision in answer["retry"])):
            answer["retry"].append(dict(id=row["id"], reason=row["reason"], different=True,
                                       owner_need="", environment_bound=False))
    return set(map(canonical, answer.get("verified", ()))) & known(store, graph).keys()
