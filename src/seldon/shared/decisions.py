"""C8/C20: record the current owner decision request and validate option IDs."""

import time
from dataclasses import replace

from .states import advance


class Waiting(Exception):
    """The next words belong to a future chat turn."""

def stop(store, words):
    with store.transaction():
        outcome = store.record("outcome", {"accepted": False, "verification_complete": False,
                                           "reason": words})
        advance(store, "stop", outcome, decision=None, failure="")

def options_for(group):
    """Every question has one Other, including frame-specific wording on saved offers."""
    choices = {o["id"]: o for o in group["options"]}
    other = choices.pop("other", dict(id="other", label="Other", means="Your own words"))
    return [*choices.values(), dict(other, note=True)]


def offered(ask):
    """Map rows have a targeted Other action, without a ballot for every step."""
    return [*ask["groups"], *({"id": key, "question": title, "options": []}
                              for key, title in ask.get("corrections", {}).items())]


def label_pick(groups, words):
    def key(text):
        return text.strip().removesuffix(".").casefold()

    label = key(words)
    matches = [dict(groupId=group["id"], optionId=option["id"])
               for group in groups for option in group["options"]
               if option["id"] != "other" and key(option["label"]) == label]
    return matches if len(matches) == 1 else None


def picked_options(groups, selections, *, gate):
    if not selections:
        raise ValueError("Expected at least one selected option; got an empty reply.")
    options = {g["id"]: {o["id"]: o for o in options_for(g)} for g in groups}
    picked = {}
    for selection in selections:
        group, choice, text = (selection.get(k, "") for k in ("groupId", "optionId", "text"))
        if gate == "Mockups" and group == "mockup" and choice == "unclear":
            choice = "other" if text else "redraw"
        known = group in options and choice in options[group]
        if known and gate in {"scope", "B"} and group == "round" and choice == "revise" and text:
            choice = "other"
        note = (gate in {"A", "Stack"} or gate in {"C", "Walk decision"} and choice == "revise"
                or known and options[group].get(choice, {}).get("note"))
        valid = (isinstance(text, str) and bool(text.strip()) if choice == "other"
                 else known and (text == "" or note and isinstance(text, str) and bool(text.strip())))
        if group not in options or group in picked or not valid:
            raise ValueError(f"Expected one displayed option per group or nonempty Other text. "
                             f"Got group {group!r}, option {choice!r}, text {text!r}.")
        picked[group] = {"optionId": choice, "text": text}
    return picked


def request(store, gate, subject, *, ask, background=False):
    with store.transaction():
        cursor = store.cursor()
        if cursor.decision and not background:
            return
        ref = store.record("decision_request", {
            "gate": gate, "subject": subject, "offeredAt": time.time(), "ask": ask,
            "origin": store.read(cursor.kickoff)["setup"].get("userOrigin", "user"),
        })
        if not background:
            store.cursor(replace(cursor, decision=ref))
        return ref
