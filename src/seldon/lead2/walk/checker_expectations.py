"""C9/C26: hold human-readable observations to their scope and execution IDs."""

RECORD = "lead2_checker_expectation"


def for_target(store, target):
    return {row["tuple"]: {"id": ref, "text": row["text"],
                          **({"planner": row["planner"], "surface": row["surface"]} if row.get("planner") else {})}
            for ref, _, row in store.records(RECORD) if row["target"] == target}


def bind(store, target, observations, *, planner=None):
    """Call within the writer's transaction. A scope keeps its first agreed observation."""
    existing = for_target(store, target)
    for key, value in observations.items():
        if key not in existing:
            expectation = (dict(text=value["observable"], surface=value["surface"], planner=planner)
                           if planner else dict(text=value))
            ref = store.record(RECORD, dict(target=target, tuple=key, **expectation))
            existing[key] = dict(id=ref, **expectation)
    return {key: existing[key] for key in observations}
