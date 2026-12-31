"""C11: offer review choices and route unresolved review findings."""

from seldon.lead2.common import chat, inbox
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common import repeated_work as loop
from seldon.shared import rule_hits
from seldon.shared.states import advance


def focused_findings(store):
    review = store.cursor().review
    if not review:
        return {}
    answer = store.read(review)["answer"]
    issue = answer.get("unresolved_issue", "").strip()
    if not issue:
        return {}
    # One verdict has one focus. Read its recorded binding, including after an owner offer.
    for _, _, row in reversed(store.records(loop.ATTEMPT)):
        if row["source"] == review:
            return {key: issue for key, item in row["items"].items() if item["still_open"]}
    return {answer.get("finding_id", "").strip() or review: issue}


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
    issue = answer.get("unresolved_issue", "").strip()
    key = answer.get("finding_id", "").strip()
    verified = previous.keys() & answer.get("verified", ())
    if previous and (answer.get("same_as_previous") or not verified):
        # A new label does not discharge the pending focus. The reviewer judges resolution.
        key = next(iter(previous))
    if issue and not key:
        key = answer_ref
    repeated = key in previous
    fields = access_fields(store.read(cursor.leadPlan) if cursor.leadPlan else {})
    deferred = fields.get(key, {}).get("deferred")
    cycle = scope(store)
    if not source:
        open_issues = {key: issue} if issue and not deferred else {}
        assigned = previous.keys() | open_issues.keys()
        loop.record(store, cycle, answer_ref, assigned, answer, tried=answer["findings"],
                    failed=open_issues, count_withheld=True)
        loop.round_result(store, cycle, "review", answer_ref, assigned, verified - open_issues.keys())
    limits = loop.limits(store, cycle)
    blocked = {row["id"]: row for row in answer.get("cannot_complete", ())
               if not fields.get(row["id"], {}).get("deferred")}
    limits.update(blocked)
    offered = {group["id"] for group in groups}
    groups = [group for group in groups
              if group["id"] not in limits and not (group["id"] == key and deferred)]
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
    if issue and not deferred and not source:
        if key not in limits and key not in loop.exhausted_counts(store, cycle, [key]):
            advance(store, "focus", answer_ref, review=answer_ref, requestedChange=None)
            return
        limits.setdefault(key, dict(reason=issue, environment_bound=False))
    for finding, limit in limits.items():
        reason = issue if finding == key and issue else limit["reason"]
        store.record("lead2_planning_note", {
            "id": finding, "reason": " ".join(reason.split()), "review": answer_ref,
            "environment_bound": limit["environment_bound"], "limited": True,
        })
    # Only the successful question's inputs count. More notes can arrive during the call.
    if not issue:
        attempt = store.read(store.read(answer_ref)["attempt"])
        if notes := store.read(attempt["question"])["facts"].get(inbox.INPUT):
            store.record("owner_notes_reviewed", dict(review=answer_ref, notes=list(notes)))
    advance(store, "reviewed", source or answer_ref, review=answer_ref, requestedChange=None)


def review_scope(store, provider, item):
    """C11: check each displayed change once, before its reply can take effect."""
    from seldon.lead2.build.build_brief import question
    from seldon.lead2.common.views import planning_facts
    from seldon.lead2.store import SpecStore
    from seldon.shared import inference, owner_cards
    from seldon.shared.processes import reconcile_call
    from seldon.shared.schema import REFS, obj
    from . import thread

    revision = item["subject"]["lead2_revision"]
    if any(row.get("binding") == {"scope": revision} for _, _, row in store.records("answer")):
        return
    reconcile_call(store)
    snapshot = SpecStore(store).snapshot(revision)
    words = store.read(store.cursor().kickoff)["words"]
    proposal, _, _ = planning_facts(snapshot.graph, words)
    draft = question("REVIEW", obj(findings=REFS),
                     "Compare this draft and changes with the owner's words. Return one short finding per "
                     "lost or reversed wish or silent addition. Return [] when there are none.",
                     **{"Owner's words": words, "Raw owner replies": thread.replies(store),
                        "Current proposal": proposal, "Changes": item["ask"]["proposal"]})

    def deliver(source, answer):
        # Check both submission paths in the transaction that records this verdict.
        if answer["findings"]:
            cursor = store.cursor()
            _, _, processing = owner_cards.visible(store, cursor)
            if cursor.decision in processing:
                store.record("late_scope_review", {"answer": source})

    inference.call(store, provider, draft, binding={"scope": revision}, consume=deliver)
