"""C15/C16: hand a builder delivery and affected repair stories to the independent walk."""

from seldon.shared import rule_hits
from seldon.shared.states import advance


def _walk(store, delivery, demo, repair_refs=(), change=None, *, field_only=None):
    request = {"delivery": delivery, "demo": demo}
    if field_only:
        request["fieldOnly"] = field_only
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
        if field_only:
            rule_hits.hit(store, "build-field-only", target, 1, "walk-with-outstanding-field-checks", field_only)
        elif demo:
            rule_hits.hit(store, "build-demo-checkpoint", target, 1, "walk-selected-delivery", demo)
