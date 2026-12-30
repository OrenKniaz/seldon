"""C8/C10/C23: edit the living spec against the owner's displayed release."""

from dataclasses import replace

from seldon.shared import decisions, inference
from seldon.lead2.common import beads, chat, inbox, owner_decisions
from seldon.lead2.common.delivery_plan import place
from seldon.lead2.common.views import kept_results, scope_review
from seldon.lead2.store.graph import Delta, edited
from seldon.lead2.walk.observations import read_walk
from seldon.lead2.walk.walk_record import release_notes
from .planner_check import validate
from seldon.shared.states import advance


def direction(store, ref):
    receipt = store.read(ref) if ref else {}
    return receipt if "originState" in receipt.get("subject", {}) else None


def approved_change(store, spec, snapshot):
    ref = spec.decision("scope", snapshot.revision)
    return store.read(ref)["subject"].get("change") if ref else None


def proposal_plan(store, before, graph, source, rows=None, pending=None):
    cursor = store.cursor()
    base = pending or cursor.leadPlan
    plan = store.read(base)
    start = store.read(cursor.checkin)["through"] + 1 if cursor.checkin else 1
    order = place(graph, plan["build_order"], start, before)
    if rows:
        return store.record("lead2_plan", dict(plan, source=source, build_order=order, beads=rows))
    return (base if order == plan["build_order"] else
            store.record("lead2_plan", {**plan, "source": source, "build_order": order}))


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
    walk = read_walk(store, subject["walk"], store.read(subject["walk"]))
    notes = release_notes(store, walk)
    handles = {ref: key for key, ref in refs.items()}
    result = {
        "Owner answer ID": requested, "Release change": reply["words"],
        "Spec ID by displayed handle": refs.copy(), "Displayed release": subject,
        "Open walk findings": {
            row["id"]: dict(symptom=row["symptom"] or row["text"], expected=row["expected"],
                            mustFix=row["mustFix"], features=[handles[key] for key in row["stories"] if key in handles])
            for row in notes["items"] if row["fixable"]},
    }
    if change.get("previousDirection"):
        result["Previous requests"] = owner_words(store, change)[:-1]
    return result


def _direct(store, revision, source, answer, *, change=None, approval=None, rows=None, note=None):
    action = answer.get("build_action", "build")
    if change:
        subject = store.read(change)["subject"]
        if action == "answer" and not approval:
            return advance(store, "keep-" + subject["originState"], source,
                           requestedChange=None, decision=None, failure="")
        walk = store.read(subject["walk"])
        advance(store, "build-change", approval or source, decision=None, requestedChange=None,
                leadReturn=walk["source"], candidate=walk["candidate"], failure="")
        action = "build"
    if action == "stop":
        return decisions.stop(store, answer["reason"])
    advice = dict(source=store.cursor().leadReturn, revision=revision, option=action,
                  words=answer["reason"], planner=source)
    if change:
        advice["change"] = change
        advice["notes"] = [note] if note else []
    if rows is not None:
        advice["beads"] = rows
    store.record("lead2_build_direction", advice)


def propose(store, spec, before, source, answer, context, pending):
    if candidates := answer.get("which_promise"):
        options = []
        for handle in dict.fromkeys(candidates):
            key = context["references"].get(handle.strip().lstrip("$"))
            node = before.graph.nodes.get(key, {})
            if node.get("kind") != "promise":
                inference.correct(store, source, answer, ["Use displayed promise refs in which_promise."])
            options.append((key, node["result"], "Apply your direction to this outcome."))
        return chat.request(store, "Build blocker", before.revision, [
            chat.group(chat.ROUND, "Which outcome did you mean?", chat.options(*options))],
            proposal="\n".join(context["requests"].values()), summary="Clarify scope",
            source=store.cursor().leadReturn, clarify=True)
    change = store.cursor().requestedChange
    words = context["requests"].get(change)
    proposed = before
    draft = before if not before.accepted else None
    if draft:
        before = spec.snapshot()

    def apply(edits, owner_answer, reply=words):
        nonlocal proposed
        batch = list(edits)
        base = (draft or before).graph
        dropped = [row["id"] for row in edits if row["op"] == "retire"
                   and base.nodes.get(row["id"], {}).get("kind") == "promise"]
        if dropped:
            graph, _ = edited(base, {"edits": edits})
            # A retired promise must not leave its old test in the builder's checklist.
            for key in sorted({key for ref in dropped for key in base.follow(ref)} & graph.nodes.keys()):
                if graph.nodes[key]["kind"] in {"check", "walk"} and not any(
                        graph.nodes[k]["kind"] == "promise" for k in graph.follow(key, upstream=True)):
                    batch.append(dict(op="retire", id=key))
        result = spec.apply({"revision": before.revision, "mode": "scope-proposal",
                             "reason": answer["reason"], "edits": batch},
                            author="planner", owner_answer=owner_answer, draft=draft, reply=reply)
        proposed = spec.snapshot(result.revision)
        return proposed.graph, result.names

    refs, _, _, errors = validate(answer, context, apply)
    inference.correct(store, source, answer, errors)
    if proposed is draft and words:
        # Advice without new spec edits still belongs to the pending offer.
        apply([dict(op="add", name=None, node=dict(kind="dream", words=words))], change, reply=None)
    inbox.record(store, source, context, answer, refs, proposed.revision)
    rows = beads.resolve(answer["beads"], refs) if "beads" in answer else None
    if proposed.accepted:
        return _direct(store, proposed.revision, source, answer, change=change, rows=rows)
    plan = proposal_plan(store, (draft or before).graph, proposed.graph, source, rows, pending.get("proposed_plan"))
    review = scope_review(before.graph, proposed.graph, answer["scope_changes"], refs, release=bool(change),
                          draft=draft, previous=pending.get("scope_updates"))
    if not change:
        from seldon.lead2.build.build_tasks import _scope_question

        review.update(plan_answer=source, scope_notes=[*pending.get("scope_notes", ()), *context["requests"]])
        return _scope_question(store, spec, proposed, plan, review)
    promises = Delta(before.graph, proposed.graph).promises()
    lines = [review.pop("proposal")]
    if kept := kept_results(store, change, promises):
        lines.extend(("", "### What stays", *(f"- {result}" for result in kept)))
    if promises["added"] or promises["changed"]:
        lines.append("New and changed promises will need independent evidence at release.")
    choices = chat.options(
        (chat.APPROVE, "Build this change", "Apply the displayed scope and continue building."),
        (chat.REVISE, "Refine it", "Describe what should change in this proposal."),
        ("keep", "Keep the current release", "Return to the release you started from."),
    )
    chat.request(store, "scope", proposed.revision, [chat.group(chat.ROUND, "How should we continue?", choices)],
                 proposal="\n".join(lines), summary="Proposed changes", change=change, plan_answer=source,
                 proposed_plan=plan, **review)


def reply(store, spec, cursor, item, envelope, words, picks, provider):
    subject = item["subject"]
    revision = subject["lead2_revision"]
    change = direction(store, subject["change"])
    picked = picks.get(chat.ROUND, {}).get("optionId")
    text = chat.reply_text(envelope, list(picks.values()))
    approve = owner_decisions.accepts_scope(store, provider, item, picked, text)
    with store.transaction():
        raw = store.record("user_words", {**envelope, "words": words, "origin": item["origin"]})
        event = store.record("approval", {
            "request": cursor.decision, "subject": subject, "words": raw, "userWords": raw,
            "effect": "approve" if approve else "direct", "scripted": change["scripted"],
        })
        if approve:
            spec.bind_decision("scope", revision, event)
            note = store.record("owner_note", dict(words=text, now=True)) if text else None
            source = subject["plan_answer"]
            _direct(store, revision, source, store.read(source)["answer"],
                    change=subject["change"], approval=event, note=note)
        elif picked == "keep":
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            advance(store, "keep-" + change["subject"]["originState"], event,
                    requestedChange=None, decision=None, failure="")
        elif text:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})
            refined = store.record("approval", {**change, "userWords": raw, "words": raw,
                                                "refine": revision, "proposed_plan": subject["proposed_plan"],
                                                "scope_updates": subject.get("scope_updates"),
                                                "previousDirection": subject["change"]})
            advance(store, "revise", refined, requestedChange=refined, decision=None, failure="")
        else:
            store.cursor(replace(cursor, decision=None))
            chat.request(store, "scope", revision, item["ask"]["groups"], proposal=item["ask"]["proposal"],
                         summary="What should change in this proposal?", change=subject["change"],
                         plan_answer=subject["plan_answer"], proposed_plan=subject.get("proposed_plan"),
                         scope_updates=subject.get("scope_updates"),
                         details={k: item["ask"][k] for k in ("changes", "notices") if k in item["ask"]})
