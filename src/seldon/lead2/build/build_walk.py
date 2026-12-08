"""C15/C16: hand a builder delivery and affected repair stories to the independent walk."""

from seldon.shared.states import advance


def _walk(store, delivery, repair_refs=(), change=None, *, qa_now=False):
    request = {"delivery": delivery, "demo": None}
    if qa_now:
        request["qaNow"] = True
    repairs = [store.read(ref) for ref in repair_refs]
    if repairs:
        request.update(prior=repairs[-1]["prior"],
                       items={key: obs for row in repairs for key, obs in row["observations"].items()})
    elif change:
        request["prior"] = store.read(change)["subject"]["walk"]
    elif prior := next((ref for ref, _, row in reversed(store.records("lead2_walk")) if "results" in row), None):
        request["prior"] = prior
    with store.transaction():
        target = store.record("lead2_walk_target", request)
        advance(store, "walk", target, failure="")
