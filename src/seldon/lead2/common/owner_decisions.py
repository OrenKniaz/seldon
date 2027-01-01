"""C8/C23: one view of committed owner answers, keyed by the decision they settle."""

from seldon.lead2.store import SpecStore
from . import chat
from .field_access import access_fields

GATE = "Enable verification"
RESULT = "lead2_environment_result"


def scope_action(store, provider, item, option, text):
    """Resolve qualified owner replies before entering the transaction that pins the proposal."""
    if text and option in ("other", chat.APPROVE):
        from .repeated_work import owner_direction

        option = owner_direction(
            store, provider, "LEAD2-SCOPE-DIRECTION", item["ask"]["groups"][0]["options"], text,
            Proposal=item["ask"]["proposal"], Selection=option,
            Rule="Approve only explicit acceptance now. Keep accompanying instructions. "
                 "A condition that must be met before approval, a request to revise first or doubt "
                 "does not approve this proposal. A plain no or request to keep the current scope "
                 "chooses keep.")["option"]
    return option


def needs_for(subject):
    return subject.get("needs") or {chat.ROUND: subject}


def access(store, revision):
    results = {}
    for _, _, row in store.records(RESULT):
        results.setdefault((row["request"], row.get("id")), {}).update(row)
    plan = store.cursor().leadPlan
    planned = {key: field["need"] for key, field in access_fields(store.read(plan) if plan else {}).items()
               if not field.get("deferred")}
    latest = {}
    for ref, _, item in store.records("decision_request"):
        if item["gate"] != GATE:
            continue
        subject = item["subject"]
        for need in needs_for(subject).values():
            key = need["id"]
            result = results.get((ref, key), results.get((ref, None), {}))
            if need.get("planned") and need["planned"] != planned.get(key):
                continue
            if subject["lead2_revision"] != revision:
                # Only an unchanged, still-planned input can carry an open question.
                # A fresh need goes through the normal decision comparison before asking.
                if need.get("walkOnly") or not result and key not in planned:
                    continue
            # Remember the answer. Permission and evidence belong to the revision that received them.
            if result and result.get("revision", subject["lead2_revision"]) != revision:
                result = dict(result, status="field")
            latest[key] = ref, need, result
    return latest


def answers(store, revision):
    from seldon.lead2.planning import align_questions, alignment

    settled = align_questions.decisions(alignment.state(store))
    result = {key: align_questions.receipt(row) for key, (_, row) in settled.items()}
    if pin := store.cursor().B:
        approval = store.read(pin)
        order = store.read(store.cursor().leadPlan)["build_order"]
        result[approval["request"]] = dict(approved_waves=[wave["outcome"] for wave in order],
                                           answer=store.read(approval["userWords"])["words"])
    spec = SpecStore(store, readonly=True)
    for receipt, _, approval in store.records("approval"):
        ref = approval["request"]
        if approval["effect"] != "approve" or (item := store.read(ref)).get("gate") != "scope":
            continue
        pin = item["subject"]["lead2_revision"]
        if pin <= revision and spec.decision("scope", pin) == receipt:
            result[ref] = dict(approved=item["ask"]["proposal"], revision=pin,
                               answer=store.read(approval["userWords"])["words"])
    for receipt, _, row in store.records("lead2_directed_scope"):
        pin = row["subject"]["lead2_revision"]
        if pin <= revision:
            result[receipt] = dict(revision=pin, directed=row["reason"], answer="\n".join(row["requests"].values()))
    for _, _, row in store.records("user_words"):
        if row.get("rejected") or not (ref := row.get("request")):
            continue
        item = store.read(ref)
        subject = item.get("subject", {})
        if "blockers" in subject:
            result[ref] = dict(answer=row["words"], question=item["ask"]["proposal"],
                               details=item["ask"].get("notices", []))
        elif ref not in result and (item.get("gate") == "scope" or "threshold" in subject):
            result[ref] = dict(answer=row["words"], approved=False, proposal_revision=subject["lead2_revision"])
    for key, (ref, need, reply) in access(store, revision).items():
        if reply.get("reply"):
            result["access:" + key] = dict(request=ref, check=need["check"],
                                           answer=reply.get("limits") or store.read(reply["reply"])["words"])
    return result
