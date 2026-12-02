"""C2/C18/C23/I1/I6; R7/R11: every lifecycle move is declared and recorded here."""

from dataclasses import replace

LEAD2_MODE = "lead2"
LEAD2_READY = "L2-READY"
LEAD2_BUILT = "L2-BUILT"
LEAD2_WALK = "L2-WALK"
LEAD2_RUN = {
    "ALIGN": {"aligned": "A"},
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

RUN = {
    "NEW": {"start": "ALIGN"},
    "ALIGN": {"aligned": "A"},
    "A": {"approve": "ARCHITECT", "revise": "ALIGN"},
    "MILESTONES": {"planned": "LEAD-REVIEW"},
    "LEAD-REVIEW": {"reviewed": "B", "repair-plan": "MILESTONES"},
    "BUILD": {"returned": "PROVE", "repair-plan": "MILESTONES"},
    "PROVE": {"proved-milestone": "CHECK-IN", "repair-build": "BUILD", "repair-plan": "MILESTONES"},
    "LEAD-NEXT": {"next-milestone": "BUILD", "last-milestone": "C"},
    "ARCHITECT": {"outlined": "DETAIL", "scope": "ALIGN"},
    "DETAIL": {"detailed": "REVIEW", "contract-gap": "ARCHITECT"},
    "REVIEW": {"reviewed": "B", "planned": "EXECUTE", "gap": "REPAIR"},
    "REPAIR": {"area-gap": "DETAIL"},
    "B": {"approve": "EXECUTE", "revise": "REPAIR"},
    "EXECUTE": {"finished": "WAVE-VERIFY"},
    "WAVE-VERIFY": {"passed": "FLOW-JUDGE", "rework": "EXECUTE", "plan-gap": "ARCHITECT"},
    "CHECK-IN": {"next": "ARCHITECT", "last": "PRODUCT-JUDGE"},
    "FLOW-JUDGE": {"plan-gap": "ARCHITECT", "satisfied": "CHECK-IN", "gap": "EXECUTE"},
    "PRODUCT-JUDGE": {"plan-gap": "ARCHITECT", "satisfied": "C", "gap": "EXECUTE"},
    "C": {"approve": "ACCEPTED", "scripted": "SCRIPTED_C"},
    "ACCEPTED": {}, "SCRIPTED_C": {}, "STOPPED": {},
}
RUN.update({state: {} for state in LEAD2_RUN if state not in RUN})
LEAD = {
    ("A", "approve"): "MILESTONES",
    ("B", "approve"): "BUILD",
    ("B", "revise"): "MILESTONES",
    ("CHECK-IN", "approve"): "LEAD-NEXT",
    ("CHECK-IN", "steer"): "MILESTONES",
    ("C", "steer"): "MILESTONES",
}
UNIT = {
    "NEW": {"create": "WAITING"},
    "WAITING": {"ready": "READY", "recover": "WAITING", "asked": "ASKED"},
    "READY": {"start": "WORKING", "recover": "READY", "asked": "ASKED"},
    "WORKING": {"returned": "PROVING", "recover": "REWORK", "asked": "ASKED",
                "reopen": "WORKING"},
    "PROVING": {"proven": "JUDGING", "recover": "REWORK", "asked": "ASKED"},
    "JUDGING": {"approved": "INTEGRATING", "recover": "REWORK", "asked": "ASKED"},
    "INTEGRATING": {"integrated": "DONE", "recover": "REWORK", "asked": "ASKED"},
    "DONE": {"recover": "REWORK", "asked": "ASKED", "extend": "WAITING"},
    "REWORK": {"retry": "WORKING"},
    "ASKED": {"again": "REWORK", "drop": "DROPPED"}, "DROPPED": {},
}


def advance(store, event, cause, unit=None, *, transitions=RUN, **updates):
    with store.transaction():
        row = store.unit(unit) if unit else store.cursor()
        table = UNIT if unit else transitions
        target = ("STOPPED" if not unit and event == "stop" and row.state not in TERMINAL else
                  "ARCHITECT" if not unit and event == "steer" and row.state in
                  ("ARCHITECT", "DETAIL", "REVIEW", "REPAIR", "PRODUCT-JUDGE", "C") else
                  table[row.state].get(event))
        if not unit and (row.state, event) in LEAD and store.read(row.kickoff).get("mode") == "lead":
            target = LEAD[row.state, event]
            if row.state == "A" and (vision := updates.get("vision")):
                if draft := store.read(vision)["answer"].get("microSpec"):
                    from seldon.orchestrator.lead import record_plan
                    updates["leadPlan"] = record_plan(store, replace(row, vision=vision), vision, [draft])
                    target = "LEAD-REVIEW"
            if event == "steer":
                updates.update(wave=row.wave + 1, B=None, repairs=0, leadBuild=None, leadReturn=None)
        if target is None:
            raise ValueError(f"Illegal {'unit' if unit else 'run'} move: {row.state} + {event}")
        if "state" in updates:
            raise ValueError("State is owned by the transition table")
        value = replace(row, state=target, **updates)
        if unit:
            if event == "integrated" and row.lineage == "unit:" + unit:
                history = store.recovery(row.lineage)
                history["resolved"] = cause
                store.recovery(row.lineage, history)
            store.unit(unit, value)
        else:
            if event == "passed" or event == "satisfied" or event == "approve" and row.state == "B":
                prefix = ("gap:check:" if event == "passed" else
                          "gap:" + row.state.split("-")[0] + ":" if event == "satisfied" else "planning:")
                for key, in store.db.execute("SELECT id FROM recovery WHERE id LIKE ?", (prefix + "%",)):
                    history = store.recovery(key)
                    history["resolved"] = cause
                    store.recovery(key, history)
            store.cursor(value)
        store.record("transition", {"unit": unit, "input": row.state, "event": event,
                                    "next": target, "cause": cause})
        return value
