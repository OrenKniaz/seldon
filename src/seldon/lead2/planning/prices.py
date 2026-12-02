"""C29: planner consequences for choices and plan rows."""

from seldon.lead2.store.contracts import YES_NO
from seldon.shared.schema import TEXT, array, obj

PRICE = obj(text=TEXT, estimated=YES_NO)
DELIVERY_PRICES = array(obj(story=TEXT, price=PRICE))


def for_plan(previous, answer, references, graph):
    if "delivery_prices" not in answer and "prices" not in previous:
        return {}
    prices = dict(previous.get("prices", {}))
    for row in answer.get("delivery_prices", []):
        ref = references.get(row["story"].strip().lstrip("$"), row["story"])
        if graph.nodes.get(ref, {}).get("kind") == "story":
            prices[ref] = row["price"]
    return {"prices": {ref: price for ref, price in prices.items() if ref in graph.nodes}}
