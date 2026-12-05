"""C2/C9/C23: group linked scopes and advance the three checker drivers."""

from collections import defaultdict

from . import checker_events, checker_expectations

INTEGRATED = "integrated"
REPORT = "lead2_checker_report"
BATCH_END = "lead2_checker_batch_end"
CLAIM = "lead2_checker_claim"
ATTEMPT = "lead2_checker_attempt"
CLOSE = "lead2_checker_close"


def batches(scopes, stories, plan, bindings):
    membership = defaultdict(set)
    for index, delivery in enumerate(plan["build_order"], 1):
        for story in delivery.get("stories", ()):
            membership[story].add(f"delivery-{index}")
    valid = {f"delivery-{i}" for i in range(1, len(plan["build_order"]) + 1)}
    inferred = defaultdict(set)
    for row in bindings:
        story = resolve(row["story"], stories)
        feature = resolve(row["feature"], valid)
        if story and feature and not membership[story]:
            inferred[story].add(feature)
    gaps = sorted(story for story in stories if not membership[story] and len(inferred[story]) != 1)
    for story, features in inferred.items():
        if len(features) == 1:
            membership[story] = features
    by_flow = defaultdict(list)
    for key, scope in scopes.items():
        by_flow[scope["scenario"]].append(key)
    groups = defaultdict(dict)
    for keys in by_flow.values():
        linked = {story for key in keys for story in scopes[key]["stories"]}
        features = set().union(*(membership[story] for story in linked))
        feature = next(iter(features)) if len(features) == 1 and all(membership[s] for s in linked) else INTEGRATED
        groups[feature].update((key, scopes[key]) for key in keys)
    return {**{key: groups[key] for key in sorted(groups.keys() - {INTEGRATED})},
            INTEGRATED: groups[INTEGRATED]}, gaps


def resolve(value, ids):
    key = value.strip().lower()
    return key if key in ids else None


def reports(store, target):
    return [(ref, row) for ref, _, row in store.records(REPORT) if row["target"] == target]


def tuple_ids(batch, group):
    return {*group, INTEGRATED} if batch == INTEGRATED else set(group)


def remaining(groups, rows):
    settled = {row["tuple"] for _, row in rows if row["settled"]}
    due = {batch: {key: row for key, row in items.items() if key not in settled}
           for batch, items in groups.items()}
    return {batch: items for batch, items in due.items()
            if items or batch == INTEGRATED and INTEGRATED not in settled}


def describe(store, target, graph, batch, scopes):
    expected = checker_expectations.for_target(store, target)
    return dict(batch=batch, tuples={key: {**scope, "expectedObservation": expected.get(key)}
                                    for key, scope in scopes.items()}, nodes={
        ref: graph.nodes[ref] for scope in scopes.values()
        for ref in (scope["promise"], scope["scenario"], scope["role"], *scope["stories"])
    }, **({"probeObservation": expected.get(INTEGRATED)} if batch == INTEGRATED else {}))


def pending(store, session, rows, *, attempt=None, all_batches=False):
    closed = {row["batch"] for _, _, row in store.records(BATCH_END)
              if row["target"] == session["target"] and row.get("accounted")}
    due = {key: value for key, value in remaining(session["batches"], rows).items() if key not in closed}
    if all_batches:
        return due
    if any(key != INTEGRATED for key in due):
        due.pop(INTEGRATED, None)
    if (assigned := session.get("assigned")) is not None:
        due = {key: value for key, value in due.items() if key in assigned}
    if session["mode"] == "pull":
        owned_elsewhere = {batch for ref, batch in claims(store, session["target"]).items() if ref != attempt}
        due = {key: value for key, value in due.items() if key not in owned_elsewhere}
    return due


def claims(store, target):
    closed = {row["attempt"] for _, _, row in store.records(CLOSE)}
    return {row["attempt"]: row["batch"] for _, _, row in store.records(CLAIM)
            if row["attempt"] not in closed and row["target"] == target}


def set_claim(store, target, attempt, batch):
    store.record(CLAIM, dict(attempt=attempt, batch=batch, target=target))


def progress(rows):
    return {(row["tuple"], row["disposition"], row["assertion"]) for _, row in rows
            if row["settled"] or row["witnessed"]}


def next_batch(store, attempt, graph):
    with store.transaction():
        session = store.read(attempt)
        target = session["target"]
        due = pending(store, session, reports(store, target), attempt=attempt)
        previous = claims(store, target).get(attempt)
        batch = previous if previous in due else next(iter(due), None)
        if previous != batch:
            set_claim(store, target, attempt, batch)
            if batch is not None:
                checker_events.emit(store, target, attempt, "assigned", tuple_ids(batch, due[batch]), batch=batch)
        return describe(store, target, graph, batch, due[batch]) if batch is not None else {"complete": True}
