"""C8/C17: read the approved delivery order and project its build progress."""

import re

from seldon.shared.states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK


def delivery_name(delivery):
    outcome = " ".join(delivery["outcome"].split())
    return re.sub(r"^\d+[.)]\s+", "", outcome)


def demonstrations(plan, groups, picked):
    defaults = {g["id"]: g["default"] for g in groups if g["id"].startswith("delivery-")}
    refs = (f"delivery-{i}" for i in range(1, len(plan["build_order"]) + 1))
    return [ref for ref in refs
            if picked.get(ref, {}).get("optionId", defaults.get(ref, "show")) == "show"]


def _deliveries(store, approval):
    plan = store.read(approval["subject"]["plan"])
    order = {f"delivery-{i}": delivery_name(item) for i, item in enumerate(plan["build_order"], 1)}
    return plan, order, [ref for ref in order if ref in approval["demonstrations"]]


def _next_delivery(order, shown=()):
    return next((ref for ref in order if ref not in shown), None)


def delivery_index(order, point):
    if delivery := point.get("delivery"):
        return list(order).index(delivery) + 1
    return point["index"]


def delivery_progress(order, last, shown, state, started):
    reached = max((i for i, ref in enumerate(order, 1) if ref in shown), default=0)
    if last.get("outcome") == "done":
        return dict.fromkeys(
            order, "under review" if state in (LEAD2_READY, LEAD2_WALK, LEAD2_BUILT) else "passed"
        )
    passed = "under review" if state == LEAD2_WALK else "passed"
    progress = {}
    for index, ref in enumerate(order):
        if index < reached:
            progress[ref] = passed
        elif index == reached and started and state == LEAD2_READY:
            progress[ref] = "building"
        else:
            progress[ref] = "planned"
    return progress
