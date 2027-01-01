"""C29: planner consequences for choices and plan rows."""

from seldon.lead2.store.contracts import YES_NO
from seldon.lead2.common.views import scope_text
from seldon.lead2.common.delivery_plan import wave_label, wave_number
from seldon.shared.schema import TEXT, array, obj

PRICE = obj(text=TEXT, estimated=YES_NO)
DELIVERY_PRICES = array(obj(story=TEXT, price=PRICE))


def for_plan(previous, answer, references, graph):
    result = {}
    stories = {ref for ref, node in graph.nodes.items() if node["kind"] == "story"}
    for field, key in (("delivery_prices", "prices"), ("story_effort", "effort"), ("owner_first", "first")):
        rows = answer.get(field, [])
        values = {} if rows and key == "first" else dict(previous.get(key, {}))
        for row in rows:
            label = row["story"].strip().lstrip("$")
            ref = references.get(label, label)
            if ref in stories:
                if key == "prices":
                    values[ref] = row["price"]
                elif key == "effort":
                    values[ref] = sorted((row["low"], row["high"]))
                else:
                    values[ref] = (row["why"], row["start_now"])
        if values:
            result[key] = {ref: value for ref, value in values.items() if ref in stories}
    return result


def overview(graph, plan, vision):
    """Count work once, after placement and prerequisite ordering. Effort is not elapsed time."""
    order, effort = plan["build_order"], plan.get("effort", {})

    def estimate(refs):
        refs = set(refs)
        known = refs & effort.keys()
        if not known:
            return "Unestimated" if refs else "No separate feature estimate"
        low, high = zip(*(effort[ref] for ref in known), strict=True)
        missing = len(refs - known)
        return (f"{sum(low)}–{sum(high)} person-hours" +
                (f" + {missing} unestimated" if missing else ""))

    stories = {ref for ref, node in graph.nodes.items() if node["kind"] == "story"}
    lines = [scope_text(vision), f"Estimated total effort · {estimate(stories)}", "First · " + order[0]["outcome"]]
    for ref, (why, start) in plan.get("first", {}).items():
        wave = next((n for n, row in enumerate(order, 1) if ref in row["stories"]), None)
        if wave == 1:
            lines.append(f"Start now · {start}")
        elif wave:
            title = graph.nodes[ref].get("title") or graph.nodes[ref]["story"]
            lines.append(f"You asked for {title} first · Wave {wave_number(wave, order[wave - 1])} because {why} Start now · {start}")
    lines.extend(f"{wave_label(n, row)} · {estimate(row['stories'])}"
                 for n, row in enumerate(order, 1))
    return "\n".join(lines)
