"""C9/R15: bind builder work labels to stable plan IDs and route typed statuses."""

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
    remembered = {row["label"]: ref for ref, _, row in store.records(ITEM)}
    existing = set(remembered.values())
    plan = catalog(graph).keys() | existing

    def remember(label, check):
        if label not in remembered:
            remembered[label] = store.record(ITEM, {"label": label, "check": check})
        return remembered[label]

    def plan_key(row):
        hint = row.get("plan_id", "")
        key = aliases.get(hint, hint)
        return key if key in plan else aliases.get(row["id"], row["id"])

    rows = answer["remaining"]
    ordinary = {plan_key(row) for row in rows if row.get("status") != ENV}
    ids = {}
    for row in rows:
        label, key = row["id"], plan_key(row)
        if row.get("status") == ENV and key in plan:
            marker = f"{key}:{ENV}"
            if key in ordinary or marker in remembered:
                key = remember(marker, row["check"])
        elif key not in plan and key not in assigned and typed(row):
            key = remember(label, row["check"])
        ids[label] = key

    for row in rows:
        dependency = row.get("blocked_by")
        if row.get("status") == BLOCKED and dependency and dependency not in ids:
            key = aliases.get(dependency, dependency)
            if key not in plan and key not in assigned:
                key = remember(dependency, row["reason"] or dependency)
            ids[dependency] = key

    def canonical(key):
        return ids.get(key) or aliases.get(key) or remembered.get(key) or key

    answer["remaining"] = [
        {**row, "id": canonical(row["id"]), "blocked_by": canonical(row["blocked_by"]) if row["blocked_by"] else ""}
        if typed(row) else {"id": canonical(row["id"]), "check": row["check"]}
        for row in rows
    ]
    for field in ("retry", "worked"):
        answer[field] = [{**row, "id": canonical(row["id"])} for row in answer.get(field, ())]
    discovered = set(remembered.values()) - existing
    return set(map(canonical, answer.get("verified", ()))) & (plan | discovered)
