"""C2/C18/C23/I1/I6; R7/R11: every lifecycle move is declared and recorded here."""

from dataclasses import replace

LEAD2_MODE = "lead2"
LEAD2_READY = "L2-READY"
LEAD2_BUILT = "L2-BUILT"
LEAD2_WALK = "L2-WALK"
LEAD2_RUN = {
    "NEW": {"start": "ALIGN"},
    "ALIGN": {"aligned": "A", "reopen-understanding": "ALIGN", "understood": "ALIGN"},
    "A": {"revise": "ALIGN", "approve": "L2-STACK", "approve-small": "L2-SPEC"},
    "L2-STACK": {"revise": "L2-STACK", "approve": "L2-SPEC"},
    "L2-SPEC": {"planned": "L2-REVIEW", "revise": "L2-SPEC", "resolved": "B",
                "build-change": LEAD2_READY, "keep-C": "C", "keep-ACCEPTED": "ACCEPTED",
                "keep-SCRIPTED_C": "SCRIPTED_C", "keep-L2-WALK": LEAD2_WALK},
    "L2-REVIEW": {"reviewed": "B", "focus": "L2-REVIEW", "revise": "L2-SPEC"},
    "B": {"revise": "L2-SPEC", "approve": LEAD2_READY},
    LEAD2_READY: {"walk": LEAD2_WALK},
    LEAD2_WALK: {"repair": LEAD2_READY, "continue": LEAD2_READY, "proved": "C", "change": "L2-SPEC"},
    "C": {"approve": "ACCEPTED", "scripted": "SCRIPTED_C", "repair": LEAD2_WALK, "change": "L2-SPEC"},
    "ACCEPTED": {"change": "L2-SPEC"},
    "SCRIPTED_C": {"change": "L2-SPEC"},
    LEAD2_BUILT: {},
}
ACCEPTED_RELEASE = {"ACCEPTED", "SCRIPTED_C"}
TERMINAL = ACCEPTED_RELEASE | {"STOPPED", LEAD2_BUILT}


def advance(store, event, cause, **updates):
    with store.transaction():
        row = store.cursor()
        target = ("STOPPED" if event == "stop" and row.state not in TERMINAL else
                  LEAD2_RUN[row.state].get(event))
        if target is None:
            raise ValueError(f"Illegal run move: {row.state} + {event}")
        if "state" in updates:
            raise ValueError("State is owned by the transition table")
        value = replace(row, state=target, **updates)
        store.cursor(value)
        store.record("transition", {"unit": None, "input": row.state, "event": event,
                                    "next": target, "cause": cause})
        return value
