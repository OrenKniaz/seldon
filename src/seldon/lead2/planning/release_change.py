"""C8/C10/C23: edit the living spec against the owner's displayed release."""

from dataclasses import replace

from seldon.shared import inference
from seldon.lead2.common import chat
from seldon.lead2.common.views import promise_notices, promise_sections
from seldon.lead2.store.graph import Delta, edited
from .planner_check import validate
from seldon.shared.states import advance


def direction(store, ref):
    receipt = store.read(ref) if ref else {}
    return receipt if "originState" in receipt.get("subject", {}) else None


def approved_change(store, spec, snapshot):
    ref = spec.decision("scope", snapshot.revision)
    return store.read(ref)["subject"].get("change") if ref else None


def scope_notices(store, after, promises, answer, refs):
    """Show the earliest actual delivery for each requested outcome, including shared promises."""
    cursor = store.cursor()
    order = store.read(store.read(cursor.B)["subject"]["plan"])["build_order"]
    start = store.read(cursor.checkin)["through"] + 1 if cursor.checkin else 1
    waves = {story: max(start, i) for i, row in enumerate(order, 1) for story in row["stories"]}
    for story, promise in after.links:
        if story in waves and after.nodes[promise]["kind"] == "promise":
            waves[promise] = min(waves.get(promise, len(order)), waves[story])

    lines = []
    if requests := answer.get("requests"):
        lines.append("You asked → What changed")
        for row in requests:
            labels = row["promises"] or [row["story"]]
            placements = {waves[ref] for label in labels if (ref := refs.get(label.strip().lstrip("$"))) in waves}
            where = " · ".join(f"Wave {n}" for n in sorted(placements)) or "No wave assigned"
            lines.append(" ".join(f"{row['asked']} → {row['changed']} · {where}".split()))
    lines.extend(promise_notices(promises))
    return lines


def build_proposal(store, spec, before, source, answer, context):
    """Present the build's existing scope question with the planner's request mapping."""
    from seldon.lead2.build.build_tasks import _scope_question

    proposed = None

    def apply(edits, owner_answer):
        nonlocal proposed
        proposed = spec.apply(dict(revision=before.revision, mode="scope-proposal",
                                   reason=answer["reason"], edits=edits), author="planner")
        return spec.snapshot(proposed.revision).graph, proposed.names

    refs, _, _, errors = validate(answer, context, apply)
    inference.correct(store, source, answer, errors)
    if not proposed or proposed.accepted:
        store.record("lead2_build_direction", dict(source=store.cursor().leadReturn, revision=before.revision,
                                                   option="keep", words=answer["reason"], planner=source))
    else:
        after = spec.snapshot(proposed.revision).graph
        promises = Delta(before.graph, after).promises()
        _scope_question(store, spec, scope_notices(store, after, promises, answer, refs))


def owner_words(store, receipt):
    words = []
    while receipt:
        words.append(store.read(receipt["userWords"])["words"])
        previous = receipt.get("previousDirection")
        receipt = store.read(previous) if previous else None
    return words[::-1]


def facts(store, change, refs, requested):
    reply = store.read(change["userWords"])
    subject = change["subject"]
    walk = store.read(subject["walk"])
    result = {
        "Owner answer ID": requested, "Release change": reply["words"],
        "Spec ID by displayed handle": refs.copy(), "Displayed release": subject,
        "Prior walk": {story: store.read(ref) for story, ref in walk["results"].items()},
    }
    if change.get("previousDirection"):
        result.update({"Refining this scope": store.read(reply["request"])["ask"]["proposal"],
                       "Previous requests": owner_words(store, change)[:-1]})
    return result


def propose(store, spec, before, source, answer, context):
    change = store.cursor().requestedChange
    receipt = direction(store, change)
    words = owner_words(store, receipt)
    answer = {**answer, "owner_answer": change}
    proposed = None

    def apply(edits, owner_answer):
        nonlocal proposed
        graph, names = edited(before.graph, {"edits": edits})
        names_by_id = {ref: name for name, ref in names.items()}
        touched = Delta(before.graph, graph).affected_stories() & graph.nodes.keys()
        batch = list(edits)
        for index, message in enumerate(words):
            name = f"$release-{change}-owner-words-{index}"
            batch.append({"op": "add", "name": name, "node": {"kind": "dream", "words": message}})
            batch.extend({"op": "link", "source": name, "target": names_by_id.get(ref, ref)}
                         for ref in sorted(touched))
        result = spec.apply({"revision": before.revision, "mode": "scope-proposal",
                             "reason": answer["reason"], "edits": batch},
                            author="planner", owner_answer=owner_answer)
        proposed = spec.snapshot(result.revision)
        return proposed.graph, result.names

    refs, _, _, errors = validate(answer, context, apply)
    if proposed is None:
        apply([], change)
    inference.correct(store, source, answer, errors)
    promises = Delta(before.graph, proposed.graph).promises()
    lines = ["\n\n".join(words), *promise_sections(promises, kept=True)]
    if promises["added"] or promises["changed"]:
        lines.append("New and changed promises will need independent evidence at release.")
    choices = chat.options(
        (chat.APPROVE, "Build this change", "Apply the displayed scope and continue building."),
        (chat.REVISE, "Refine it", "Describe what should change in this proposal."),
        ("keep", "Keep the current release", "Return to the release you started from."),
    )
    chat.request(store, "scope", proposed.revision, [chat.group(chat.ROUND, "How should we continue?", choices)],
                 proposal="\n".join(lines), summary=answer["reason"], change=change, plan_answer=source,
                 details={"notices": scope_notices(store, proposed.graph, promises, answer, refs)})


def reply(store, spec, cursor, item, envelope, words, picks):
    subject = item["subject"]
    revision = subject["lead2_revision"]
    change = direction(store, subject["change"])
    picked = picks.get(chat.ROUND, {}).get("optionId")
    text = chat.reply_text(envelope, list(picks.values()))
    approve = picked == chat.APPROVE and not text
    with store.transaction():
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"]})
        event = store.record("approval", {
            "request": cursor.decision, "subject": subject, "words": raw, "userWords": raw,
            "effect": "approve" if approve else "direct", "scripted": change["scripted"],
        })
        if approve:
            spec.bind_decision("scope", revision, event)
            base = store.read(change["subject"]["walk"])
            delivery = store.read(base["target"])["delivery"]
            advance(store, "build-change", event, decision=None, requestedChange=None,
                    leadReturn=delivery, candidate=base["candidate"], failure="")
        elif picked == "keep":
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            advance(store, "keep-" + change["subject"]["originState"], event,
                    requestedChange=None, decision=None, failure="")
        elif text:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            refined = store.record("approval", {**change, "userWords": raw, "words": raw,
                                                "previousDirection": subject["change"]})
            advance(store, "revise", refined, requestedChange=refined, decision=None, failure="")
        else:
            store.cursor(replace(cursor, decision=None))
            chat.request(store, "scope", revision, item["ask"]["groups"], proposal=item["ask"]["proposal"],
                         summary="What should change in this proposal?", change=subject["change"],
                         plan_answer=subject["plan_answer"], details={"notices": item["ask"].get("notices", [])})
