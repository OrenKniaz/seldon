"""R15: route recurring repair work to the owner using finding and round IDs."""


def repeated(store, walk, items):
    relations = [(ref, set(row["related"])) for ref, _, row in store.records("lead2_hunt_finding")
                 if row["revision"] == walk["revision"]]
    rounds = {ref: set(row["defects"]) for ref, _, row in store.records("lead2_walk_repair")
              if (row.get("revision") or store.read(row["prior"])["revision"]) == walk["revision"]}
    result = set()
    for item in items:
        finding = item["id"]
        group = {finding}
        pending = [{ref, *related} for ref, related in relations]
        while matched := [linked for linked in pending if group & linked]:
            group.update(*matched)
            pending = [linked for linked in pending if linked not in matched]
        if sum(bool(group & repaired) for repaired in rounds.values()) >= 2:
            result.add(finding)
    return result


def owner_direction(store, provider, choices, words):
    from seldon.lead2.build.build_brief import question
    from seldon.shared import inference
    from seldon.shared.schema import TEXT, choice, obj

    draft = question(
        "LEAD2-REPAIR-DIRECTION", obj(option=choice(*(row["id"] for row in choices), "clarify"), reason=TEXT),
        "Read the owner's words and choose the option they asked for. If their intention is unclear, choose clarify.",
        **{"Owner's words": words, "Displayed options": choices},
    )
    _, answer = inference.call(store, provider, draft)
    return answer["option"]
