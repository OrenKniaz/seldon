"""C2/C17: keep planner deliveries and resolve only disputed memberships."""

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from seldon.lead2.build import build_brief
from seldon.lead2.common.delivery_plan import delivery_name, wave_number
from seldon.lead2.common.field_access import access_fields
from seldon.shared import inference
from seldon.shared.providers import ProviderFailure
from seldon.shared.questions import AnswerRejected
from seldon.shared.schema import TEXT, array, choice, obj


def _place(store, provider, waves, disputed):
    deliveries = {f"delivery-{i}": row["outcome"] for i, row in enumerate(waves, 1)}
    schema = obj(placements=array(obj(story=choice(*disputed), delivery=choice(*deliveries))), reason=TEXT)
    question = build_brief.question(
        "LEAD2-PLACEMENT", schema,
        "Place each listed story in the delivery where it belongs. Give just its story and delivery IDs.",
        **{"Deliveries": deliveries, "Stories to place": disputed})
    try:
        source, answer = inference.call(store, provider, question)
    except AnswerRejected:
        return {}, None
    except ProviderFailure as error:
        if not error.cleanup_verified:
            raise
        return {}, None
    picks = defaultdict(set)
    for row in answer["placements"]:
        picks[row["story"]].add(row["delivery"])
    return {ref: next(iter(options)) for ref, options in picks.items() if len(options) == 1}, source


def delivery_plan(store, provider, plan, graph):
    stories = {ref: node["story"] for ref, node in graph.nodes.items() if node["kind"] == "story"}
    fields = access_fields(plan)
    waves = []
    for row in plan["build_order"]:
        members = list(dict.fromkeys(ref for ref in row["stories"] if ref in stories))
        access = list(dict.fromkeys(key for value in row.get("access", ())
                                    if (key := value.strip().lstrip("$")) in fields))
        waves.append({**row, "number": wave_number(0, row), "outcome": delivery_name(row),
                      "stories": members, "access": access})
        if row.get("demo"):
            waves[-1]["demo"] = delivery_name(row, "demo")
    if not waves:
        waves = [dict(outcome="Complete product", stories=list(stories), access=[])]
    owners = defaultdict(list)
    for i, wave in enumerate(waves, 1):
        for ref in wave["stories"]:
            owners[ref].append(f"delivery-{i}")
    disputed = {ref: dict(story=text, assigned=owners[ref])
                for ref, text in stories.items() if len(owners[ref]) != 1}
    issues = []
    remaining = []
    if disputed:
        picks, source = _place(store, provider, waves, disputed)
        if source:
            plan = {**plan, "placement_source": source}
        for wave in waves:
            wave["stories"] = [ref for ref in wave["stories"] if ref not in disputed]
        destinations = {f"delivery-{i}": row for i, row in enumerate(waves, 1)}
        for ref, item in disputed.items():
            cause = "Duplicate assignment" if item["assigned"] else "Missing assignment"
            target = destinations.get(picks.get(ref))
            if target:
                target["stories"].append(ref)
                outcome = target["outcome"]
            else:
                remaining.append(ref)
                fallback = waves[0]["outcome"] if len(waves) == 1 else "completion delivery"
                outcome = f"Placement unresolved — {fallback}"
            issues.append(f"{cause} · {item['story']} → {outcome}")
    sources = {ref: i for i, row in enumerate(waves) for ref in row["stories"]}
    for i, row in enumerate(waves):
        for key in row["access"]:
            sources.setdefault(key, i)
    parents = {}
    for i, row in enumerate(waves):
        after = row.get("after", ())
        row["access"].extend(key for key in after if key in fields and key not in row["access"])
        parents[i] = [sources[key] for key in after if key in sources and sources[key] != i]
    try:
        # Keep the planner's order among ready waves. Batch sorting lets later independent
        # work jump ahead of a wave as soon as its prerequisite is delivered.
        sorter = TopologicalSorter(parents)
        sorter.prepare()
        order, ready = [], set()
        while sorter.is_active():
            ready.update(sorter.get_ready())
            key = min(ready)
            ready.remove(key)
            order.append(key)
            sorter.done(key)
    except CycleError:
        issues.append("Circular prerequisites. Review the planner’s order before approval.")
        order = range(len(waves))
    result = [{k: v for k, v in waves[i].items() if k == "stories" or v} for i in order]
    if len(result) == 1:
        result[0]["stories"].extend(remaining)
    elif remaining:
        result.append(dict(outcome="Remaining stories", stories=remaining))
    # A partial or duplicate draft numbering is not an identity. Number once before B.
    if {row.get("number") for row in result} != set(range(1, len(result) + 1)):
        for number, row in enumerate(result, 1):
            row["number"] = number
    return {**plan, "build_order": result, "delivery_issues": issues or plan.get("delivery_issues", []),
            "access_warnings": list(_access_warnings(waves, parents, order, result))}


def _access_warnings(waves, parents, order, result):
    numbers = {key: row["number"] for key, row in zip(order, result)}
    for key in order:
        if waves[key]["access"]:
            continue
        pending, seen = set(parents[key]), set()
        while pending:
            parent = pending.pop()
            seen.add(parent)
            pending.update(set(parents[parent]) - seen)
        for n in sorted(numbers[i] for i in seen if waves[i]["access"]):
            yield (f"Wave {numbers[key]} lists no access needs but depends on Wave {n}, which needs outside "
                   "access or input. Local work can continue while those checks wait.")
