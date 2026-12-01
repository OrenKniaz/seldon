"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions, inference
from . import build_brief
from seldon.lead2.common import chat
from seldon.lead2.common.views import changed_promises


def _scope_question(store, spec):
    head = spec.snapshot()
    declined = {row["proposal"] for _, _, row in store.records("lead2_scope_declined")}
    proposals = (p for p in spec.proposals() if p.parent == head.revision and p.revision not in declined)
    if proposal := next(proposals, None):
        chat.request(
            store,
            "scope",
            proposal.revision,
            [chat.gate_group("scope")],
            proposal="\n".join(changed_promises(head.graph, proposal.graph, detailed=True)),
            summary="Change the agreed scope during the build",
        )
    return proposal is not None


def _answer(store, spec, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    revision = item["subject"]["lead2_revision"]
    with store.transaction():
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if item["gate"] == "Build question":
            field = item["subject"].get("field_question")
            store.record(
                "lead2_build_direction",
                {
                    "source": item["subject"]["source"],
                    "reply": raw,
                    "work": "" if field else words,
                    "field_question": field,
                    "ids": item["subject"].get("work_ids", []),
                },
            )
        elif (
            spec.snapshot(revision).parent == spec.snapshot().revision
            and not reply.get("words")
            and not any(c["text"] for c in choices)
            and any(c["group"] == chat.ROUND and c["optionId"] == chat.APPROVE for c in choices)
        ):
            setup = store.read(store.cursor().kickoff)["setup"]
            approval = store.record(
                "approval",
                {
                    "request": ref,
                    "subject": item["subject"],
                    "userWords": raw,
                    "effect": "approve",
                    "scripted": setup.get("scriptedUser", False),
                },
            )
            spec.bind_decision("scope", revision, approval)
        else:
            store.record("lead2_scope_declined", {"proposal": revision, "reply": raw})


def _task(store, provider, last, snapshot, fields, deferred, new_spec):
    source = store.cursor().leadReturn
    directions = [row for _, _, row in store.records("lead2_build_direction")]
    spent = set(last.get("spentWork", ())) | {key for row in directions for key in row.get("ids", [])}
    local = {
        row["id"]: row["check"]
        for row in last.get("remaining", ())
        if row["id"] and row["check"] and row["id"] not in fields
    }
    remaining = {row["id"] for row in last.get("remaining", ())}
    blocked = last["outcome"] == "blocked"
    if blocked and remaining and remaining <= deferred.keys():
        return {}
    if advice := next((row for row in reversed(directions) if row["source"] == source), None):
        work = {key: f"{local[key]}\n{advice['work']}" for key in advice.get("ids", []) if key in local}
    else:
        unspent = {key: check for key, check in local.items() if key not in spent}
        if not blocked:
            return unspent
        asked = {key for row in directions for key in row.get("field_question") or ()}
        work = _steer(store, provider, last, snapshot, fields, deferred, unspent, source, asked)
    if work is None or work or not blocked:
        return work
    if new_spec:
        # Send the new accepted spec to the builder. This still requires a builder return.
        return {}
    if local:
        summary = "How should we continue the blocked local work?"
        options = chat.options(("continue", "Continue within approved scope",
                                "Send the listed local work back to the same builder."))
        chat.request(
            store,
            "Build question",
            snapshot.revision,
            [chat.group(chat.ROUND, summary, options)],
            proposal="\n".join((last["note"], *(f"{key}: {check}" for key, check in local.items()))),
            summary=summary,
            source=source,
            field_question=[],
            work_ids=list(local),
        )
        return None
    store.cursor(replace(
        store.cursor(),
        failure="Build is blocked and has no local work IDs to continue. Use stop to end this run.",
    ))
    raise decisions.Waiting()


def _steer(store, provider, last, snapshot, fields, deferred, local, source, asked):
    facts = {
        "Builder report": last["note"],
        "Local work": local,
        "Field checks": fields,
        "Field IDs already deferred at B": list(deferred),
        "Field IDs the owner already answered": sorted(asked),
        "Accepted spec": list(snapshot.graph.nodes.values()),
    }
    task = (
        "Choose only shown local work IDs for newly actionable implementation or executable proof. "
        "Leave the independent walk to the walker. Ask only for an owner decision essential to chosen work "
        "or to a blocked delivery. Give its field_id when it is a field decision. "
        "Carry field checks deferred at B or already answered to C without asking about them again."
    )
    _, answer = inference.call(
        store,
        provider,
        build_brief.question("LEAD2-STEER", build_brief.STEER, task, **facts),
        normalise=build_brief.normalise,
    )
    questions = [row for row in answer["questions"] if row["field_id"] not in deferred and row["field_id"] not in asked]
    fields_asked = {row["field_id"] for row in questions if row["field_id"] in fields}
    ids = [] if fields_asked else list(dict.fromkeys(key for key in answer["work"] if key in local))
    groups = [g for g in chat.product_groups(questions) if len(g["options"]) >= 2]
    if groups:
        chat.request(
            store,
            "Build question",
            snapshot.revision,
            groups,
            proposal=last["note"],
            summary=groups[0]["question"],
            source=source,
            field_question=sorted(fields_asked),
            work_ids=ids,
        )
        return None
    store.record("lead2_build_direction", {"source": source, "work": "", "ids": ids})
    return {key: local[key] for key in ids}
