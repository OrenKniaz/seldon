"""C9/C20: project the run's plan-tool calls and stored links by stable ID."""

from collections import Counter

from .spec import SpecStore

SESSION = "lead2_plan_tool_session"
CALL = "lead2_plan_tool_call"


def share(count, total):
    return {"count": count, "total": total, "share": count / total if total else None}


def summary(store):
    sessions = store.records(SESSION)
    if not sessions:
        return None
    calls = [row for _, _, row in store.records(CALL)]
    graph = SpecStore(store, readonly=True).snapshot().graph
    promises = {ref for ref, node in graph.nodes.items() if node["kind"] == "promise"}
    linked = {row["promise"] for _, _, row in store.records("lead2_plan_check")}
    findings = {key for _, _, row in store.records("lead2_walk_repair") for key in row["defects"]}
    fixed = {row["finding"] for _, _, row in store.records("lead2_plan_fix")}
    return {
        "callsByTool": dict(Counter(row["tool"] for row in calls)),
        "callsByRole": dict(Counter(row["role"] for row in calls)),
        "uniquePromisesLookedUp": len({row["promise"] for row in calls if row.get("promise")}),
        "errors": sum(row["outcome"] in {"unknown-id", "error"} for row in calls),
        "emptyResults": sum(row["outcome"] == "empty" for row in calls),
        "promisesLinked": share(len(linked & promises), len(promises)),
        "findingsFixed": share(len(fixed & findings), len(findings)),
    }
