"""C15/C16: hand a builder delivery and affected repair stories to the independent walk."""

from seldon.shared.states import advance


def _walk(store, delivery, repair_refs=(), change=None, *, qa_now=False, interim=()):
    job = store.read(delivery).get("mission")
    request = {"delivery": delivery}
    if interim:
        request.update(interim=True, instruction={"only": sorted(interim)})
    if qa_now and (not job or job["final"]):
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
