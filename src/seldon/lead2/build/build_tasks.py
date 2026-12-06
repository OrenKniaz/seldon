"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions, inference, rule_hits
from . import build_brief, build_exit
from .build_walk import _walk
from seldon.lead2.common import chat, repeated_work as loop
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


def _answer(store, spec, provider, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    if item["gate"] == build_exit.GATE:
        return build_exit.answer(store, spec, provider, ref, item, reply, words, choices)
    revision = item["subject"]["lead2_revision"]
    paused = item["gate"] == "Build question" and any(
        c["group"] == chat.ROUND and c["optionId"] == "pause" for c in choices
    )
    with store.transaction():
        store.cursor(replace(
            store.cursor(), decision=None, failure="Build paused by the owner." if paused else ""
        ))
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        if item["gate"] == "Build question":
            field = item["subject"].get("field_question")
            picked = next((c["optionId"] for c in choices if c["group"] == chat.ROUND), None)
            if picked:
                rule_hits.resolve(store, ref, raw, {item["subject"].get("rule_item") or revision: picked})
            direction = reply.get("words") or "\n".join(
                c["text"] or ("" if paused else c["meaning"] or c["label"]) for c in choices
            )
            store.record(
                "lead2_build_direction",
                {
                    "source": item["subject"]["source"],
                    "reply": raw,
                    "work": direction,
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
    if paused:
        raise decisions.Waiting()
    if any(c["optionId"] == "models" and c["group"] == chat.ROUND for c in choices):
        from seldon.shared import model_settings
        setup = store.read(store.cursor().kickoff)["setup"]
        model_settings.offer(store, setup.get("providerCatalog"), revision=revision,
                             reason="Try a stronger model or higher effort for the builder.")


def _ask(store, revision, source, proposal, groups=(), field="", ids=(), models=False, rule=None, rule_item=None, count=1):
    if not groups:
        question = "How should we continue this delivery?"
        choices = chat.options(
            ("continue", "Continue as is", "Return the open work to the same builder."),
            ("pause", "Pause this build", "Save the build here. You can resume it when ready."),
        )
        if models:
            choices += chat.options(("models", "Change builder models", "Try a stronger model or higher effort."))
        groups = [chat.group(chat.ROUND, question, choices)]
    with store.transaction():
        ref = chat.request(store, "Build question", revision, groups, proposal=proposal,
                           summary=groups[0]["question"], source=source, field_question=[field] if field else [],
                           work_ids=list(ids), **({"rule_item": rule_item} if rule_item else {}))
        if ref and rule:
            rule_hits.hit(store, rule, rule_item or revision, count, "ask-owner", source, request=ref)


def _task(store, provider, last, snapshot, fields, deferred, new_spec, change, plan, local, directions):
    source = store.cursor().leadReturn
    blocked = last["outcome"] == "blocked"
    if advice := directions.get(source):
        if advice.get("disposition") in {"field", "drop", "report"}:
            return local, ""
        addressed = advice["ids"]
        scoped = "disposition" in advice
        ids = local.keys() & addressed
        if not scoped and not ids:
            ids = local.keys()
        words = advice["work"]
        return {key: f"{check}\n{words}" if words and key in ids else check
                for key, check in local.items()}, words if not (local or scoped) else ""
    scope_unacknowledged = blocked and last["acknowledged"] != last["revision"]
    if scope_unacknowledged:
        settings = store.records("provider_setup")
        if settings and int(settings[-1][0][1:]) > int(source[1:]):
            return local, "Continue with the owner's updated provider setup."
        return _ask(store, snapshot.revision, source, last["note"], models=bool(settings),
                    rule="build-unacknowledged-scope")
    if new_spec or (local and not blocked):
        return local, ""
    if last["outcome"] == "partial" and not build_exit.remaining(last):
        boundaries = [records[-1][0] for kind in ("lead2_build_direction", "lead2_walk_target")
                      if (records := store.records(kind))]
        after = max((int(ref[1:]) for ref in boundaries), default=0)
        rounds = [row for ref, _, row in store.records(loop.ROUND)
                  if int(ref[1:]) > after and row["scope"] == snapshot.revision
                  and row["phase"] == "build-partial"][-loop.ROUTE_AFTER:]
        if len(rounds) == loop.ROUTE_AFTER and not any(
            row["ids"] or row["verified"] or row["changed"] for row in rounds
        ):
            return _ask(store, snapshot.revision, source, last["note"], rule="build-no-work-reported",
                        count=len(rounds))
    asked = {key for row in directions.values() for key in row.get("field_question") or ()}
    facts = {
        "Builder report": last["note"],
        "Local work": local,
        "Field checks": fields,
        "Field IDs already deferred at B": list(deferred),
        "Field IDs the owner already answered": sorted(asked),
        "Accepted spec": list(snapshot.graph.nodes.values()),
        "Accepted observations": plan.get("link_observables", {}),
    }
    task = ("What remains locally, and what decision, if any, do you need? "
            "Use the reported local work IDs. Continue with the builder when it can move, ask with "
            "two options when the owner must decide, or pause if an external condition must change. "
            "Choose walk when local implementation is delivered and only field proof remains. "
            "Actual machine restart, VM and network isolation are owner field proof. "
            "List affected observation link IDs in field_links with the owner check and procedure. "
            "Use field_id for a field decision. Leave field checks to C and local proof to the walker.")
    decision, answer = inference.call(
        store,
        provider,
        build_brief.question("LEAD2-STEER", build_brief.STEER, task, **facts),
        normalise=build_brief.normalise,
    )
    disposition, question = answer["disposition"], answer["owner_question"]
    if disposition == "walk" and not local:
        return _walk(store, source, None, last.get("repairs", ()), change, field_only=decision)
    if disposition == "pause":
        chat.pause_run(store, f"Build is waiting. {last['note']}")
    work = {key: local[key] for key in answer["open_work_ids"] if key in local}
    if disposition == "continue" and (work or not blocked):
        return work, ""
    field = question["field_id"]
    groups = (chat.product_groups([question])
              if question["question"] and field not in deferred and field not in asked else [])
    if disposition == "ask" and groups and len(groups[0]["options"]) >= 2:
        return _ask(store, snapshot.revision, source, last["note"], groups,
                    field if field in fields else "", answer["open_work_ids"])
    rule = ("build-field-already-addressed" if disposition == "ask" and field and
            (field in deferred or field in asked) else "build-option-minimum" if groups else None)
    return _ask(store, snapshot.revision, source, last["note"], rule=rule, rule_item=field if rule else None)
