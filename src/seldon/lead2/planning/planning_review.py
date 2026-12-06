"""C11: offer review choices and route unresolved review findings."""

from seldon.lead2.common import chat
from seldon.lead2.common.field_access import access_fields
from seldon.shared.states import advance


def focused_findings(store):
    findings = {}
    for _, _, row in reversed(store.records("transition")):
        if row["event"] == "planned" and row["next"] == "L2-REVIEW":
            break
        if row["input"] == "L2-REVIEW" and row["event"] == "focus":
            answer = store.read(row["cause"]).get("answer", {})
            if issue := answer.get("unresolved_issue"):
                findings.setdefault(answer.get("finding_id") or row["cause"], issue)
    return findings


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
    groups = [group for group in groups if not (group["id"] == key and deferred)]
    if repeated:
        earlier_choices = [item for _, _, item in store.records("decision_request")
                           if item["gate"] == "Review choices"]
        asked = {group["id"] for item in earlier_choices for group in item["ask"]["groups"]}
        if any(item["subject"].get("finding") == key for item in earlier_choices):
            groups = ()
        else:
            groups = [group for group in groups if group["id"] not in asked]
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
    if issue and not deferred and not source:
        if key and not repeated:
            advance(store, "focus", answer_ref, review=answer_ref, requestedChange=None)
            return
        store.record("lead2_planning_note", {"id": key or answer_ref, "reason": issue, "review": answer_ref})
    advance(store, "reviewed", source or answer_ref, review=answer_ref, requestedChange=None)
