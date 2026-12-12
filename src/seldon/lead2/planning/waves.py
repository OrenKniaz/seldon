"""C2/C17: keep planner deliveries and resolve only disputed memberships."""

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from seldon.lead2.build import build_brief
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
        source, answer = inference.call(store, provider, question, retries=0)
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


def delivery_plan(store, provider, plan, graph, compact):
    stories = {ref: node["story"] for ref, node in graph.nodes.items() if node["kind"] == "story"}
    fields = access_fields(plan)
    rows = plan["build_order"]
    waves = []
    for row in rows:
        members = list(dict.fromkeys(ref for ref in row["stories"] if ref in stories))
        access = list(dict.fromkeys(key for value in row.get("access", ())
                                    if (key := value.strip().lstrip("$")) in fields))
        waves.append({**row, "stories": members, "access": access})
    if not waves or compact and len(waves) > 1:
        waves = [dict(outcome="Complete product", stories=list(stories),
                      demo="; ".join(row["demo"] for row in waves if row.get("demo")),
                      access=list(dict.fromkeys(key for row in waves for key in row["access"])))]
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
                outcome = "Placement unresolved — " + (waves[0]["outcome"] if compact else "completion delivery")
            issues.append(f"{cause} · {item['story']} → {outcome}")
    sources = {ref: i for i, row in enumerate(waves) for ref in row["stories"]}
    for i, row in enumerate(waves):
        for key in row["access"]:
            sources.setdefault(key, i)
    sorter = TopologicalSorter()
    for i, row in enumerate(waves):
        sorter.add(i, *(sources[key] for key in row.pop("after", ()) if key in sources and sources[key] != i))
    try:
        order = list(sorter.static_order())
    except CycleError:
        issues.append("Circular prerequisites. Review the planner’s order before approval.")
        order = range(len(waves))
    result = [{k: v for k, v in waves[i].items() if k == "stories" or v} for i in order]
    if remaining:
        if compact:
            result[0]["stories"].extend(remaining)
        else:
            result.append(dict(outcome="Remaining stories", stories=remaining))
    if len(result) > 1:
        for row in result:
            row.setdefault("demo", row["outcome"])
    return {**plan, "build_order": result, "delivery_issues": issues or plan.get("delivery_issues", [])}
