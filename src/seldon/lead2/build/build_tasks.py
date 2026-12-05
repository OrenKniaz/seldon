"""C8/C16: route remaining builder work and owner decisions."""

from dataclasses import replace

from seldon.shared import decisions, inference
from . import build_brief
from .build_walk import _walk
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


def _progress(report):
    ids = {row["id"] for row in report["remaining"] if row["id"]}
    return ids, *(report[key] for key in ("candidate", "note", "field_checks", "fixes"))


def _ask(store, revision, source, proposal, groups=(), field="", ids=(), models=False):
    if not groups:
        question = "How should we continue this delivery?"
        choices = chat.options(
            ("continue", "Continue as is", "Return the open work to the same builder."),
            ("pause", "Pause this build", "Save the build here. You can resume it when ready."),
        )
        if models:
            choices += chat.options(("models", "Change builder models", "Try a stronger model or higher effort."))
        groups = [chat.group(chat.ROUND, question, choices)]
    chat.request(store, "Build question", revision, groups, proposal=proposal,
                 summary=groups[0]["question"], source=source, field_question=[field] if field else [],
                 work_ids=list(ids))


def _task(store, provider, last, snapshot, fields, deferred, new_spec, change, plan):
    source = store.cursor().leadReturn
    directions = [row for _, _, row in store.records("lead2_build_direction")]
    local = {
        row["id"]: row["check"]
        for row in last.get("remaining", ())
        if row["id"] and row["id"] not in fields
    }
    blocked = last["outcome"] == "blocked"
    if advice := next((row for row in reversed(directions) if row["source"] == source), None):
        ids, words = local.keys() & advice["ids"] or local.keys(), advice["work"]
        return {key: f"{check}\n{words}" if words and key in ids else check
                for key, check in local.items()}, words if not local else ""
    remaining = {row["id"] for row in last.get("remaining", ())}
    if (not remaining or not remaining <= fields.keys()) and (prior := store.records("lead2_return")[-2:-1]):
        if _progress(last) == _progress(prior[0][2]):
            settings = store.records("provider_setup")
            if settings and int(settings[-1][0][1:]) > int(source[1:]):
                return local, "Continue with the owner's updated provider setup."
            return _ask(store, snapshot.revision, source,
                        "The builder returned the same open work and evidence.\n" + last["note"],
                        models=bool(settings))
    if new_spec or (local and not blocked):
        return local, ""
    asked = {key for row in directions for key in row.get("field_question") or ()}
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
    return _ask(store, snapshot.revision, source, last["note"])
