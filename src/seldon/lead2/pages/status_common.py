"""C20: share status labels, run names and ordered record references."""

import re
from textwrap import shorten

from seldon.shared.states import LEAD2_BUILT, LEAD2_READY, LEAD2_WALK
from seldon.lead2.common.delivery_plan import _next_delivery

STAGE = {
    "NEW": 0,
    "ALIGN": 1,
    "A": 1,
    "L2-STACK": 2,
    "L2-SPEC": 3,
    "L2-REVIEW": 4,
    "B": 5,
    LEAD2_READY: 6,
    LEAD2_BUILT: 6,
    LEAD2_WALK: 7,
    "C": 8,
    "ACCEPTED": 8,
    "SCRIPTED_C": 8,
}


BUILD_STATES = {LEAD2_READY, LEAD2_BUILT, LEAD2_WALK, "C", "ACCEPTED", "SCRIPTED_C"}


HOME_STAGES = (
    "Your idea",
    "Align the idea",
    "Agree the stack",
    "Write the plan",
    "Review & fix",
    "You approve",
    "Build",
    "Judge walks it",
    "Your OK",
)


def _chunk(order, progress):
    ref = _next_delivery(ref for ref, value in progress.items() if value in ("building", "planned"))
    return order[ref] if ref else next(reversed(order.values()), "")


def _label(text):
    clause = re.split(r"[.!?;:](?:\s|$)|\s[—–]\s|,\s", text.strip(), maxsplit=1)[0]
    words = (clause if len(clause.split()) >= 3 else text).split()
    return shorten(" ".join(words[:8]), width=60, placeholder="…")


def _cell(node, primary, *fields):
    return {
        "label": _label(node.get("title") or node[primary]),
        "text": "\n\n".join(node[key] for key in (primary, *fields) if node[key]),
    }


def _idea(store, words, graph):
    label = words.partition("\n")[0][2:] if words.startswith("# ") else _label(words)
    ref = store.records("lead2_owner_person")
    node = graph.nodes.get(ref[-1][2]["person"], {}) if ref else {}
    return {"label": label, "owner": node.get("name") or "you", "text": words}


def _name(store, fallback):
    ref = store.cursor().vision
    name = store.read(ref)["answer"].get("product_name") if ref else ""
    return (name or "").strip() or fallback  # Older plans saved no name.


def record_number(ref):
    return int(ref[1:])
