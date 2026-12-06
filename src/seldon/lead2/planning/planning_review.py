"""C11: offer review choices and route unresolved review findings."""

from seldon.lead2.common import chat
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common import repeated_work as loop
from seldon.shared import rule_hits
from seldon.shared.states import advance


def focused_findings(store):
    rounds = []
    for _, _, row in reversed(store.records("transition")):
        if row["event"] == "planned" and row["next"] == "L2-REVIEW":
            break
        if row["input"] == "L2-REVIEW" and row["event"] == "focus":
            rounds.append(row["cause"])
    findings, previous = {}, None
    for source in reversed(rounds):
        answer = store.read(source).get("answer", {})
        if issue := answer.get("unresolved_issue"):
            key = previous if answer.get("same_as_previous") and previous else answer.get("finding_id") or source
            findings.pop(key, None)
            findings[key] = issue
            previous = key
    return dict(reversed(findings.items()))


def scope(store):
    cycle = next((ref for ref, _, row in reversed(store.records("transition"))
                  if row["event"] == "planned" and row["next"] == "L2-REVIEW"), None)
    return f"review:{cycle}"


def direction(store):
    return next((row["words"] for _, _, row in reversed(store.records("lead2_review_direction"))
                 if row["scope"] == scope(store)), "")


def reply(store, spec, user, ref, item):
    def apply(choice, words, raw, subject):
        review = subject["review"]
        if choice == "report":
            loop.defer(store, subject["loop_scope"], raw, subject["loop_issues"])
            _finish_review(store, subject["lead2_revision"], review, source=raw)
        elif words:
            store.record("lead2_review_direction", {"scope": subject["loop_scope"], "words": words})
    return loop.reply(store, spec, user, ref, item, apply)


def _finish_review(store, revision, answer_ref, groups=(), *, source=None):
    answer = store.read(answer_ref)["answer"]
    cursor = store.cursor()
    previous = focused_findings(store)
    key = answer.get("finding_id", "").strip()
    if answer.get("same_as_previous") and previous:
        key = next(iter(previous))
    issue = answer.get("unresolved_issue", "").strip()
    repeated = key in previous
    fields = access_fields(store.read(cursor.leadPlan) if cursor.leadPlan else {})
    deferred = fields.get(key, {}).get("deferred")
    cycle = scope(store)
    if not source:
        open_issues = {key: issue} if key and issue and not deferred else {}
        key_for_decline = {key} if key and not deferred else set()
        assigned = set(list(previous)[:1]) | open_issues.keys() | key_for_decline
        loop.record(store, cycle, answer_ref, assigned, answer, tried=answer["findings"],
                    failed={**{k: previous[k] for k in assigned & previous.keys()}, **open_issues})
        loop.round_result(store, cycle, "review", answer_ref, assigned,
                          set(answer.get("verified", ())) & previous.keys() - open_issues.keys())
    limits = loop.limits(store, cycle)
    offered = {group["id"] for group in groups}
    if key in limits:
        groups = [group for group in groups if group["id"] != key]
    groups = [group for group in groups if not (group["id"] == key and deferred)]
    if repeated:
        earlier_choices = [item for _, _, item in store.records("decision_request")
                           if item["gate"] == "Review choices"]
        asked = {group["id"] for item in earlier_choices for group in item["ask"]["groups"]}
        if any(item["subject"].get("finding") == key for item in earlier_choices):
            groups = ()
        else:
            groups = [group for group in groups if group["id"] not in asked]
    for group_id in sorted(offered - {group["id"] for group in groups}):
        rule_hits.hit(store, "review-choice-suppressed", group_id, 1, "continue-review", answer_ref)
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
            finding=key,
        )
        return
    if issue and not deferred and not source and key not in limits:
        counts = loop.exhausted_counts(store, cycle, [key])
        if key in counts:
            request = loop.offer(store, revision, cycle, {key: issue},
                                 "How should we handle this unresolved review finding?", review=answer_ref)
            if request:
                rule_hits.hit(store, "review-attempts", key, counts[key], "ask-owner", answer_ref, request=request)
            store.cursor(review_cursor(store, answer_ref))
            return
        if key:
            advance(store, "focus", answer_ref, review=answer_ref, requestedChange=None)
            return
        store.record("lead2_planning_note", {"id": key or answer_ref, "reason": issue, "review": answer_ref})
    for key, limit in limits.items():
        reason = " ".join(filter(None, (limit["reason"], limit["owner_need"])))
        store.record("lead2_planning_note", {"id": key, "reason": reason, "review": answer_ref,
                                             "environment_bound": limit["environment_bound"], "limited": True})
    advance(store, "reviewed", source or answer_ref, review=answer_ref, requestedChange=None)


def review_cursor(store, review):
    from dataclasses import replace

    return replace(store.cursor(), review=review, requestedChange=None)
