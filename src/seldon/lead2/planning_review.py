"""C11: offer review choices and route unresolved review findings."""

from . import chat
from .planning_state import advance


def _finish_review(store, revision, answer_ref, groups=(), *, source=None):
    answer = store.read(answer_ref)["answer"]
    if groups:
        options = store.record(
            "lead2_review_options",
            {
                "patches": {
                    group["id"]: {option["id"]: option["edits"] for option in group["options"]}
                    for group in groups
                }
            },
        )
        chat.request(
            store,
            "Review choices",
            revision,
            groups,
            proposal="",
            summary=answer["findings"],
            review=answer_ref,
            options=options,
        )
        return
    earlier = set()
    for _, _, row in reversed(store.records("transition")):
        if row["event"] == "planned" and row["next"] == "L2-REVIEW":
            break
        if row["event"] == "focus":
            previous = store.read(row["cause"]).get("answer", {})
            earlier.add((previous.get("unresolved_issue") or "").strip())
    issue = (answer.get("unresolved_issue") or "").strip()
    more = bool(issue and issue not in earlier)
    advance(
        store, "focus" if more else "reviewed", source or answer_ref, review=answer_ref, requestedChange=None
    )
