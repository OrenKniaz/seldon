"""C8/C20: present fresh Lead choices through the existing bound chat records."""

import os
import shlex
import sys
import time
from dataclasses import replace
from pathlib import Path

from seldon.shared import decisions
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.providers import role_for
from seldon.shared.states import ACCEPTED_RELEASE
from seldon.shared.states import LEAD2_BUILT as BUILT
from seldon.shared.states import LEAD2_MODE as MODE
from seldon.shared.states import LEAD2_READY as READY
from seldon.shared.states import LEAD2_WALK as WALK
from seldon.lead2.store import SpecStore, project_pages
from . import inbox, priorities
from .delivery_plan import _deliveries
from .views import SPEC_COMPARISON, decision_view, render_person

QUESTION_GROUP_LIMIT = 4
ROUND = "round"
SIZE = "size"
APPROVE = "approve"
REVISE = "revise"
CHANGE = "change"
FIX = dict(id=REVISE, label="Fix these findings",
           means="Fix all listed faults, or say which ones and how to fix them.")
RELAY = ("Show the proposal and options. Relay exact choices and words with a fresh replyId reused on retry. "
         "Relay approval as Approve, with the exact condition if qualified.")


def follow_next(run):
    # A background shell may start outside the checkout with no MCP environment.
    source = str(Path(__file__).resolve().parents[3])
    if os.name == "nt":
        def quote(path):
            return "'" + path.replace("'", "''") + "'"

        shell = "PowerShell"
        command = (f"$env:PYTHONPATH={quote(source)}; & {quote(sys.executable)} "
                   f"-P -m seldon.shared.cli wait {quote(run)}")
    else:
        shell = "sh"
        args = [sys.executable, "-P", "-m", "seldon.shared.cli", "wait", run]
        command = f"PYTHONPATH={shlex.quote(source)} {shlex.join(args)}"
    return (f"Run seldon wait in the background ({shell}) unless a wait is already active for this run. "
            f"Use `{command}`. On exit, call state and show the owner the card or status. "
            "If your host has a notification tool, you may notify the owner on their phone. "
            "Without background support, tell the owner how to check state later.")


def legacy_b(item):
    return item["gate"] == "B" and "priorities" not in item["ask"]


def visible_groups(groups):
    return [{**group, "options": [{k: v for k, v in option.items() if k != "edits"}
                                  for option in group["options"]]} for group in groups]


def manually_paused(store):
    changes = store.records("lead2_pause")
    return bool(changes and changes[-1][2]["paused"])


def set_paused(store, value):
    with store.transaction():
        if manually_paused(store) != value:
            store.record("lead2_pause", {"paused": value})


def current_activity_attempts(store, attempts):
    """Show foreground work since the last published pause."""
    attempts = [a for a in attempts if a[2]["operation"] != "LEAD2-PREVIEW"]
    pause = next((ref for ref, _, row in reversed(store.records("lead2_pause")) if row["paused"]), None)
    if pause is None:
        return attempts
    boundary = int(pause[1:])
    return [attempt for attempt in attempts if int(attempt[0][1:]) > boundary]


def state(store, cursor, run, active, full_spec=False):
    from seldon.shared import owner_cards
    from . import disk

    current, background, processing = owner_cards.visible(store, cursor)
    pending = [visible_request(ref, item) for ref, item in background.items()]
    result = {"mode": MODE, "reason": cursor.failure.partition(";")[0].split("\n", 1)[0],
              "run": str(Path(run).resolve()), "status": "RUNNING" if active else "PAUSED",
              "state": cursor.state, "controller": "running" if active else "idle",
              "disk": disk.line(store), "units": {}, "outcome": None, "waitingFor": None,
              "pendingRequests": pending}
    if processing:
        result["processing"] = processing
    metrics = {row["attempt"]: row for _, _, row in store.records("lead2_call_metric")}
    attempts = store.records("attempt")
    result["calls"] = [metrics.get(ref, {"attempt": ref, "kind": row["operation"],
                                       "elapsedSeconds": None, "freshPlusOutputTokens": None})
                       for ref, _, row in attempts]
    from seldon.lead2.walk.walk_record import current_walk, release_notes, superseded_qa_offer

    if cursor.B:
        approval = store.read(cursor.B)
        subject = approval["subject"]
        plan, _, demos = _deliveries(store, approval, cursor.leadPlan)
        result.update(approvedSpec={
            "revision": subject["lead2_revision"], "approval": cursor.B, "scripted": approval["scripted"],
            "buildOrder": plan["build_order"], "accessNeeds": plan.get("access", []),
            "demonstrations": demos,
        })
        spec = SpecStore(store)
        result["build"] = spec.build_status()
        result["approvedSpec"]["revision"] = spec.snapshot().revision
        walk = current_walk(store, spec.snapshot().revision)
        result["releaseNotes"] = release_notes(store, walk) if walk else None
    if discovered := store.records("lead2_plan_work"):
        result["discoveredWork"] = [{"id": ref, **row} for ref, _, row in discovered]
    if cursor.state == BUILT:
        result.update(status="BUILT", next="The builder returned the candidate and its code map.")
    elif cursor.state in ("ACCEPTED", "SCRIPTED_C"):
        address = accepted_release(store)
        result["reason"] = inbox.change_status(store, cursor) or result["reason"]
        result.update(status=cursor.state, next=f"Acceptance recorded. To change this release, use answer with request {address}.",
                      releaseApproval=address,
                      outcome={"acceptedByPerson": cursor.state == "ACCEPTED"})
    elif cursor.state == "STOPPED":
        outcomes = store.records("outcome")
        result.update(status="STOPPED", next="Use start with a new folder for your next dream.",
                      outcome=outcomes[-1][2] if outcomes else None)
    elif current and not (
        cursor.state in {WALK, "C"} and superseded_qa_offer(store, cursor.decision)
    ):
        item = owner_cards.read_offer(store, cursor.decision)
        result["waitingFor"] = visible_request(cursor.decision, item)
        ask, subject = item["ask"], result["waitingFor"]["subject"]
        if not full_spec and (item["gate"] == "scope" or item["gate"] == "B" and not legacy_b(item)):
            view = result["waitingFor"]["ask"]
            view["proposal"] = decision_view(store, item)
            if subject.get("mock_screens"):
                subject.pop("mock_screens")
            view.pop("projectPages", None)
            view.get("changes", {}).pop(SPEC_COMPARISON, None)
            if subject.get("scope_review"):
                view.pop("notices", None)
                view.get("changes", {}).pop(inbox.HEADING, None)
        if "alignment" in subject:
            from seldon.lead2.planning import align_turn

            result["waitingFor"]["ask"].update(align_turn.read(store, cursor.decision, offer=item))
        if cursor.B and item["gate"] in {"C", "Walk decision"}:
            from seldon.lead2.walk.engine import release_summary
            from seldon.lead2.walk.walk_record import matches_offer

            notes = result["releaseNotes"]
            if matches_offer(walk, notes, subject):
                waiting = result["waitingFor"]
                view = waiting["ask"]
                view.update(release_summary(store, walk, notes, detail=full_spec,
                                            findings=ask.get("scopeFindings", ())))
                if full_spec:
                    waiting["recordedProposal"] = ask["proposal"]
                else:
                    view.pop("notices")
                    view.pop("frames", None)
                    view["groups"] = [g for g in view["groups"] if not g["id"].startswith("frame:")]
                    view["delta"] = "Guide and checks · Use full_spec=true or seldon status."
        more = (" Use state with full_spec=true for the full spec." if item["gate"] in {"scope", "B"} else "")
        if ask.get("priorities"):
            more += " Show the feature priority table with its codes, picks and reasons."
        if not active and not manually_paused(store):
            result["status"] = "WAITING"
        from seldon.lead2.planning.alignment import legacy_offer

        result["next"] = ("Use resume to refresh the earlier plan at B." if legacy_b(item) else
                          "Use resume to refresh this earlier alignment offer." if legacy_offer(item) else
                          f"{RELAY} Use answer with request {cursor.decision}.{more}")
    else:
        if active:
            _show_attempt(store, cursor, result, attempts)
            result["next"] = (f"{RELAY} Use answer with request {pending[0]['request']}." if pending
                              else follow_next(result["run"]) + " Use pause to pause this run.")
        else:
            try:
                reconcile_call(store)
                result["next"] = "Use resume to continue this run."
            except UncertainCleanup:
                result["next"] = "Wait for the previous planner attempt to finish cleaning up."
    if processing:
        result["reason"] = " · ".join(filter(None, [owner_cards.PROCESSING, result["reason"]]))
    if full_spec:
        revision = store.read(cursor.decision)["subject"]["lead2_revision"] if cursor.decision else None
        result["spec"] = render_person(SpecStore(store), revision=revision, detailed=True)
        if cursor.leadPlan:
            result["buildOrder"] = store.read(cursor.leadPlan)["build_order"]
    if cursor.state not in {"STOPPED", "ACCEPTED", "SCRIPTED_C", BUILT}:
        result["next"] += " " + inbox.HINT
    return result


def visible_request(ref, item):
    ask = item["ask"]
    if item["gate"] == "Stack" and ask["proposal"] != ask["delta"]:
        ask = {**ask, "proposal": ask["delta"] + "\n\n" + ask["proposal"]}
    groups = visible_groups(ask["groups"])
    for group in groups:
        group["options"] = decisions.options_for(group)
    if ask.get("priorities"):
        ask = dict(ask, priorities=[dict(row, codes=" / ".join(codes))
                                    for row, codes in priorities.story_codes(ask["priorities"])])
    if setup := ask.get("modelSetup"):
        other = groups[0]["options"][-1]
        if setup["signIn"]:
            groups[0]["options"].pop()
        else:
            other.update(label="Change models", means="Use the models tool to choose settings for each role.")
            other.pop("note")
    hidden = {"review_groups", "verification", "loop_issues", "loop_scope", "scope_updates", "scope_notes"}
    subject = {k: v for k, v in item["subject"].items() if k not in hidden}
    return {"request": ref, "gate": item["gate"], "subject": subject, "ask": {**ask, "groups": groups}}


def background_requests(store):
    if store.cursor().state not in {"L2-READY", "L2-WALK", "C"}:
        return {}
    from seldon.lead2.build.environment import pending

    return pending(store, SpecStore(store, readonly=True).snapshot().revision)


def accepted_release(store):
    if store.cursor().state in ACCEPTED_RELEASE:
        return last_acceptance(store)


def last_acceptance(store):
    return next((row["cause"] for _, _, row in reversed(store.records("transition"))
                 if row["input"] == "C" and row["event"] in {"approve", "scripted"}), None)


def reply_receipt(store, request, reply_id):
    return next((ref for ref, _, row in store.records("user_words")
                 if row["request"] == request and row.get("replyId") == reply_id), None)


def reply_text(reply, choices):
    return reply.get("words") or next((c["text"] for c in choices if c["group"] == ROUND), "")


def pause_run(store, reason):
    store.cursor(replace(store.cursor(), failure=reason))
    raise decisions.Waiting()


def latest_attempts(attempts):
    start = attempts[-1][2].get("beadStart") if attempts else None
    return {(row["operation"], row.get("bead")): (ref, row) for ref, _, row in attempts
            if row.get("beadStart") == start}.values()


def _show_attempt(store, cursor, result, attempts):
    actor = ("builder" if cursor.state == READY else "walker" if cursor.state == WALK else
             "reviewer" if cursor.state == "L2-REVIEW" and not cursor.requestedChange else "planner")
    if cursor.state in ("ALIGN", "A"):
        expansions = {r.get("ask", {}).get("expansion", ref)
                      for ref, _, r in store.records("decision_request") if r["gate"] == "A"}
        round_number = 1 + len(expansions)
        result["reason"] = f"The planner is working on round {round_number}."
    else:
        result["reason"] = inbox.change_status(store, cursor) or f"The {actor} is working."
    ended = {row["attempt"] for kind in ("attempt_end", "lead2_call_metric", "provider_failure")
             for _, _, row in store.records(kind)}
    latest = latest_attempts(current_activity_attempts(store, attempts))
    row = max((body for ref, body in latest if ref not in ended),
              key=lambda body: body["startedAt"], default=None)
    if not row:
        return
    elapsed = max(0, int(time.time() - row["startedAt"]))
    duration = f"{elapsed // 60} min" if elapsed >= 60 else f"{elapsed} s"
    number = row.get("number", 1)
    role = role_for(row["operation"], {})
    result["attempt"] = {"number": number, "elapsedSeconds": elapsed,
                         "role": "builder" if role == "build" else role}
    if "silenceWindowSeconds" in row:
        result["attempt"]["silenceWindowSeconds"] = row["silenceWindowSeconds"]
    result["reason"] += f" Attempt {number}, {duration} elapsed."


def answer(request, words, reply_id, selections, refusal):
    if not reply_id or (words is None and not selections):
        raise refusal(f"Use answer request {request} with a replyId and words or selections")
    return {"request": request, "replyId": reply_id,
            **({"words": words} if words is not None else {}),
            **({"selections": selections} if selections else {})}


def group_page(groups):
    slots = QUESTION_GROUP_LIMIT - 1  # Leave one slot for the round action.
    return groups[:slots], groups[slots:]


def group(ref, question, options):
    return {"id": ref, "question": question, "options": options, "default": options[0]["id"]}


def options(*items):
    return [{"id": ref, "label": label, "means": means} for ref, label, means in items]


def walk_options():
    return options(
        ("another", "Try a different approach", "Exercise the blocked action directly with disposable data."),
        ("owner", "Run the check yourself", "Pause so you can try the blocked step and share what you see."),
        ("pause", "Pause", "Resume later from this check and its diagnosis."),
    )


def product_groups(questions):
    groups = []
    for i, row in enumerate(questions, 1):
        picks = options(*((f"o{j}", row[role].strip(), row[f"{role}_means"])
                          for j, role in enumerate(("recommended", "alternative"), 1) if row[role].strip()))
        if picks:
            groups.append(group(row.get("id") or f"q{i}", row["question"].strip(), picks))
    return groups


def gate_group(gate, *, recommend=True):
    approved = {
        "A": ("Yes, that’s it", "Accept the displayed vision and any unanswered defaults."),
        "Stack": ("Approve this stack", "Use these tools and deployment choices in the spec."),
        "B": ("Approve",
              "Accept the spec, build order, chosen demonstrations and any displayed testing limits."),
        "scope": ("Accept this change", "Update the agreed scope as shown."),
    }
    approved_label, approved_means = approved[gate]
    revise = ("Keep shaping this", "Tell us what needs to change.")
    choices = options((APPROVE, approved_label, approved_means), (REVISE, *revise))
    choices[1]["note"] = True
    return group(ROUND, "How should we continue?", choices if recommend else choices[::-1])


def request(store, gate, revision, groups, *, proposal, summary, details=None, background=False,
            built=None, summarized=(), **subject):
    if gate == "A" and store.records("provider_setup") and not any(
            row["gate"] == "A" for _, _, row in store.records("decision_request")):
        from seldon.shared.model_settings import announcement

        details = dict(details or {})
        details["notices"] = [announcement(store), *details.get("notices", ())]
    if gate in {"B", "scope"}:
        cursor = store.cursor()
        draft = project_pages.offer(store, SpecStore(store, readonly=True), cursor, gate, revision)
        if draft is not None:
            pages, notices = draft
            subject["pageBase"] = cursor.candidate
            details = dict(details or {}, projectPages=pages)
            details["notices"] = [*details.get("notices", ()), *notices]
    if gate in ("C", "Walk decision", "Build blocker"):
        for option in groups[0]["options"]:
            if option["id"] == CHANGE:
                option["note"] = True
    plan = subject.get("proposed_plan") or subject.get("plan") or store.cursor().leadPlan
    if rows := inbox.since_card(store, revision, plan, built or {}, summarized):
        details = {**(details or {})}
        details["changes"] = {**details.get("changes", {}), inbox.HEADING: rows}
    return decisions.request(store, gate, {"lead2_revision": revision, **subject}, background=background,
                      ask={"proposal": proposal, "delta": summary, "groups": groups, "retained": [],
                           **(details or {})})


def selection(group, optionId, text=""):
    option = next((o for o in group["options"] if o["id"] == optionId), None)
    return dict(group=group["id"], question=group["question"], optionId=optionId, text=text,
                label=option["label"] if option else "Other",
                meaning=option["means"] if option else text)


def read_reply(store, user, ref, item):
    if item["gate"] == "A":
        from seldon.lead2.planning.alignment import legacy_offer

        if legacy_offer(item):
            raise decisions.Waiting()
    if user is None:
        raise decisions.Waiting()
    reply = user({"request": ref, **item})
    if not isinstance(reply, dict) or reply.get("request") != ref or not reply.get("replyId"):
        raise decisions.Waiting()
    if reply_receipt(store, ref, reply["replyId"]):
        raise decisions.Waiting()
    ask = item["ask"]
    groups = {g["id"]: g for g in decisions.offered(ask)}
    words = reply.get("words")
    reply = dict(reply, verbatim=reply.get("verbatim", words or ""))
    try:
        if words is not None and (not isinstance(words, str) or not words.strip()):
            raise ValueError("Use the person's nonempty words.")
        if words and not reply.get("selections"):
            from seldon.shared import owner_cards

            pick = decisions.label_pick(ask["groups"], words)
            wire = {"selections": pick} if pick else owner_cards.chat_pick(ask, words)
            if wire:
                reply = {**reply, **owner_cards.normalise(store, item, wire)}
                del reply["words"]
                words = None
        if reply.get("selections"):
            picked = decisions.picked_options(groups.values(), reply["selections"], gate=item["gate"])
            if item["gate"] == "B":
                priorities.normalise(ask, picked)
        elif words:
            picked = {ROUND: {"optionId": "other", "text": words}}
        else:
            raise ValueError("Relay the person's selection or words.")
    except ValueError as error:
        with store.transaction():
            store.record("user_words", {**reply, "words": words or "", "origin": item["origin"],
                                        "rejected": True, "reason": str(error)})
            store.cursor(replace(store.cursor(), failure=str(error)))
        raise decisions.Waiting() from error
    choices = [selection(groups.get(key, {"id": key, "question": "What should change?", "options": []}),
                         **pick) for key, pick in picked.items()]
    reply["picks"] = choices if reply.get("selections") else []
    if item["gate"] == "A":
        # Keep the original note distinct from the nonempty display text required by the pin.
        reply["ownerWords"] = reply_text(reply, choices)
    material = [c for c in choices if c["group"] != ROUND or c["optionId"] == "other"]
    return {**reply, "receivedAt": time.time()}, words or "\n".join(c["text"] or c["label"] for c in (material or choices)), choices
