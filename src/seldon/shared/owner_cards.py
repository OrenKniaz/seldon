"""C8/C23/C29: reserve owner replies and deliver them to the decision consumer."""

import os
import re
import time
from pathlib import Path
from uuid import uuid4

from seldon.lead2.common import chat, priorities
from seldon.lead2.store import SpecStore

from . import decisions, desktop, rule_hits
from .states import TERMINAL

SUBMISSION = "owner_card_submission"


def enabled():
    return "cards" in {name.strip() for name in os.environ.get("SELDON_ON", "").split(",")}


def enabled_for(store):
    return bool(store.read(store.cursor().kickoff)["setup"].get("ownerCards"))


def submission(store, request, reply_id=None):
    return next(((ref, row) for ref, _, row in reversed(store.records(SUBMISSION))
                 if (row["request"] == request or request and row.get("originalRequest") == request)
                 and (reply_id is None or row["replyId"] == reply_id)), None)


def folded(store, envelope, ref):
    raw = chat.reply_receipt(store, envelope["request"], envelope["replyId"])
    if raw or "simple" not in envelope:
        return raw
    # The pre-review lane recorded simple words without the transport ID.
    return next((raw for raw, _, row in store.records("user_words") if int(raw[1:]) > int(ref[1:])
                 and row["request"] == envelope["request"] and "replyId" not in row
                 and row["words"] == envelope["payload"]["words"]), None)


def queued_message(gate):
    return (f"Submitted · waiting for the controller to record your queued {gate} reply. "
            "Check state for confirmation. If paused, resume without resending.")


def receipt(store, entry, *, occupied=False):
    ref, envelope = entry
    raw = folded(store, envelope, ref)
    approval_ref, approval = (next(((key, row) for key, _, row in store.records("approval")
                                   if row.get("userWords") == raw), (None, {})) if raw else (None, {}))
    record = store.read(raw) if raw else {}
    gate = store.read(envelope["request"]).get("gate", "owner")
    owner_words = record.get("ownerWords", record.get("verbatim", "") if gate == "Mockups" else None)
    rejected = record.get("rejected") or record.get("effect") == "ignored" or ("simple" in envelope and not approval)
    disposition = approval.get("effect", record.get("effect"))
    status = ("rejected" if rejected else "recorded") if raw else "submitted"
    if occupied:
        status = "occupied"
        message = ("Your new reply was not saved. The controller must finish recording the earlier reply "
                   "to this question first. Check state before answering again.")
    elif not raw:
        message = queued_message(gate)
    elif rejected:
        reason = record.get("reason") or "The reply did not match the pending choices"
        message = f"Reply rejected. {reason.rstrip('.')}. Check state and answer the current question again."
    else:
        outcome = "Approved" if disposition == "approve" else "Recorded your reply"
        message = f"{outcome}. Check state for the next step."
        if gate == "Mockups" and approval_ref:
            applied = next((row for _, _, row in store.records("lead2_approved_mock")
                            if row["source"] == approval_ref), None)
            if applied:
                message = " · ".join(filter(None, ("Look applied", applied["label"], applied["reason"])))
    return {"id": ref, "replyId": envelope["replyId"], "request": envelope["request"],
            "status": status, "message": message, "disposition": disposition,
            "userWords": raw, "revision": envelope.get("revision"),
            "submittedAt": envelope.get("submittedAt"), "receivedAt": record.get("receivedAt"),
            **({"owner": {"words": owner_words, "picks": record.get("picks", [])}}
               if raw and owner_words is not None and not rejected else {})}


def pending(store, request):
    if entry := submission(store, request):
        if not folded(store, entry[1], entry[0]):
            return entry[1]["payload"]
    return None


PROCESSING = "Answered, processing"


def read_offer(store, ref):
    """Keep previously issued Retry and Pause codes usable on the original request."""
    from seldon.lead2.common import repeated_work as loop
    from seldon.lead2.planning import preview_job

    item = store.read(ref)
    preview_job.include_questions(store, item)
    previous = max((int(old[1:]) for old, _, _ in store.records("decision_request")
                    if int(old[1:]) < int(ref[1:])), default=0)
    late = {row["answer"]: int(key[1:]) for key, _, row in store.records("late_scope_review")}
    findings = [line for answer, key in late.items() if previous < key < int(ref[1:])
                for line in store.read(answer)["answer"]["findings"]]
    if item["gate"] == "scope":
        for key, _, row in store.records("answer"):
            if key not in late and row.get("binding") == {"scope": item["subject"]["lead2_revision"]}:
                lines = row["answer"]["findings"]
                findings.extend([lines] if isinstance(lines, str) else lines)
    if findings:
        item["ask"].setdefault("notices", []).extend(findings)
        if item["gate"] in {"Walk decision", "C"}:
            item["ask"]["scopeFindings"] = findings
    if any(row.get("restored") and previous < int(key[1:]) < int(ref[1:])
           for key, _, row in store.records("attempt")):
        item["ask"].setdefault("notices", []).append("The planner resumed from the saved conversation.")
    if item["gate"] == "B":
        for group in item["ask"]["groups"]:
            if group["id"] == "priorities":
                group["question"] = priorities.QUESTION
                for option in group["options"]:
                    if option["id"] == "change":
                        option["means"] = priorities.CODES
    if item["gate"] == "C":
        for option in item["ask"]["groups"][0]["options"]:
            if option["id"] == chat.REVISE:
                option.update(chat.FIX)
                option.pop("note", None)
    if item["gate"] == loop.GATE and "loop_scope" in item["subject"] and "notices" not in item["ask"]:
        subject, ask = item["subject"], item["ask"]
        scope = subject["loop_scope"]
        ask["notices"] = loop.notices(store, scope, subject["loop_issues"], before=ref)
        if scope.startswith("correction:"):
            group = loop.edit_group()
            ask.update(groups=[group], delta=group["question"], proposal="")
    return item


def visible(store, cursor):
    """Only unanswered offers are actionable, even between controller leases."""
    from .frontdoor import read_answer, side

    current = cursor.decision if cursor.state not in TERMINAL else None
    background = chat.background_requests(store)
    processing = []
    if current:
        reply = read_answer(side(store.project) / "answer.json")
        if pending(store, current) or (reply and reply["request"] == current and not legacy_folded(store, reply)):
            processing.append(current)
            current = None
    for ref in list(background):
        if pending(store, ref):
            processing.append(ref)
            del background[ref]
    return current, background, processing


def release(store, subject):
    from seldon.lead2.walk.walk_record import current_walk, matches_offer, release_notes

    walk = current_walk(store, SpecStore(store, readonly=True).snapshot().revision)
    notes = release_notes(store, walk) if walk else None
    return notes if matches_offer(walk, notes, subject) else None


def bound(store, item):
    from seldon.lead2.build import environment
    from seldon.lead2.planning.alignment import legacy_offer

    if item["gate"] == environment.GATE:
        return item in chat.background_requests(store).values()
    if legacy_offer(item):
        return False
    subject, gate = item["subject"], item["gate"]
    if (revision := subject.get("lead2_revision")) is None:
        return True
    spec = SpecStore(store, readonly=True)
    if gate in {"C", "Walk decision"}:
        return bool(release(store, subject))
    expected = spec.snapshot(revision).parent if gate == "scope" else revision
    return spec.snapshot().revision == expected and (
        gate != "B" or store.cursor().leadPlan == subject["plan"])


def coded_groups(groups):
    """Codes belong to one immutable offer, independent of folding and map order."""
    for number, group in enumerate(groups, 1):
        *options, other = decisions.options_for(group)
        options.sort(key=lambda o: o["id"] != group["default"])
        coded = [dict(o, code=f"{number}{chr(65 + index)}") for index, o in enumerate(options)]
        coded.append(dict(other, code=str(number)))
        yield group, coded


def chat_pick(ask, words):
    match = re.fullmatch(r"([0-9]+)\s*([a-zA-Z]?)(?:\s*\+\s*(.*))?", words.strip(), re.S)
    if not match:
        return None
    number, letter, note = match.groups()
    if not letter and note is None:
        return None  # Plain numbers can be ordinary replies.
    for group, options in coded_groups(ask["groups"]):
        for option in options:
            if option["code"] == number + letter.upper():
                if (option.get("note") or note is not None) and not (note and note.strip()):
                    raise ValueError("Add + and your note after this choice.")
                pick = {"groupId": group["id"], "optionId": option["id"]}
                if note is not None:
                    pick["text"] = note
                return {"selections": [pick]}
    raise ValueError("Check the current card and say the choice code again, or use your own words.")


def normalise(store, item, payload):
    ask, gate = item["ask"], item["gate"]
    selections = payload["selections"]
    if len(selections) == 1 and payload.get("words"):
        pick = selections[0]
        if pick.get("optionId") == "other" and not pick.get("text"):
            selections = [dict(pick, text=payload["words"])]
            payload = {"selections": selections}
    picked = decisions.picked_options(decisions.offered(ask), selections, gate=gate)
    if gate == "B":
        priorities.normalise(ask, picked)
    if gate == "Mockups":
        files = item["subject"].get("mock_files", {})
        if any(pick["optionId"] in files and not mock(store, item, pick["optionId"])
               for pick in selections):
            raise ValueError("That preview is missing. Choose another option or use Other.")
    return payload


def loop_offer(store, request):
    from seldon.lead2.common.repeated_work import GATE

    return next((row for ref, _, row in store.records("decision_request")
                 if ref == request and row["gate"] == GATE and "loop_scope" in row["subject"]), None)


def same_work(old, current):
    if not current:
        return False
    before, now = old["subject"], current["subject"]
    return (before["loop_scope"] == now.get("loop_scope")
            and before["lead2_revision"] == now["lead2_revision"]
            and before["loop_issues"].keys() == now["loop_issues"].keys())


def submit(store, request, words, reply_id, selections, legacy, refusal):
    """Reserve the owner's exact payload once, before the controller consumes it."""
    payload = {}
    if words is not None:
        payload["words"] = words
    if selections is not None:
        payload["selections"] = selections
    with store.transaction():
        if reply_id and (entry := submission(store, request, reply_id)):
            if entry[1]["payload"] != payload:
                raise refusal("This replyId was used for different content.")
            return receipt(store, entry), False
        cursor = store.cursor()
        current = cursor.decision if cursor.state not in TERMINAL else None
        accepted = chat.accepted_release(store) if (
            not current and store.read(cursor.kickoff).get("mode") == chat.MODE) else None
        background = chat.background_requests(store).get(request)
        stale = {"status": "stale", "currentRequest": current, "state": cursor.state,
                 "message": "Not saved because the offer changed. Check state for the current question."}
        original = request
        if request != (current or accepted) and not background:
            if not (old := loop_offer(store, request)):
                return stale, False
            if not same_work(old, loop_offer(store, current)):
                stale["message"] = ("The planner has moved on. That edit is no longer waiting for an answer. "
                                    "Nothing changed. Check state for the current question.")
                return stale, False
            if any(int(ref[1:]) > int(request[1:]) and same_work(old, store.read(row["request"]))
                   for ref, _, row in store.records(rule_hits.RESOLUTION)):
                stale["message"] = "An answer has already been recorded. Your earlier reply stands."
                return stale, False
            request = current
        item = background or read_offer(store, current or store.read(accepted)["request"])
        if "ask" not in item or not bound(store, item):
            if "loop_scope" in item.get("subject", {}):
                stale["message"] = "The plan changed. Your reply can't be applied to this version."
            return stale, False
        prior = submission(store, request)
        if prior and not folded(store, prior[1], prior[0]):
            return receipt(store, prior, occupied=True), False
        if legacy and legacy["request"] == request and not legacy_folded(store, legacy):
            raise refusal("A chat reply is still pending. Use resume.")
        if words is not None and not words.strip():
            raise refusal("Enter your own words or select an offered option.")
        groups = item.get("ask", {}).get("groups")
        wire = payload
        if groups is None or accepted:
            if words is None or selections is not None:
                raise refusal("Relay the owner's words for this request.")
        else:
            try:
                if selections is None and words:
                    wire = chat_pick(item["ask"], words) or payload
                if "selections" in wire:
                    wire = normalise(store, item, wire)
            except ValueError as error:
                raise refusal(str(error)) from error
        if not payload:
            raise refusal("Relay the owner's words or selected options.")
        if groups is not None and not reply_id:
            raise refusal("Use a stable replyId with the grouped reply.")
        envelope = {"request": request, "replyId": reply_id or str(uuid4()), "payload": payload,
                    "submittedAt": time.time(),
                    "revision": item["subject"].get("lead2_revision"), "state": cursor.state}
        if original != request:
            envelope["originalRequest"] = original
        if wire != payload:
            envelope["wire"] = wire
        ref = store.record(SUBMISSION, envelope)
        return receipt(store, (ref, envelope)), True


def legacy_folded(store, envelope):
    if "replyId" in envelope:
        return chat.reply_receipt(store, envelope["request"], envelope["replyId"])
    return any(row["request"] == envelope["request"] and row["words"] == envelope["words"]
               for _, _, row in store.records("user_words"))


def deliver(store, request):
    ref = request["request"]
    if (entry := submission(store, ref)) and not folded(store, entry[1], entry[0]):
        envelope = entry[1]
        return {"request": ref, "replyId": envelope["replyId"], **envelope.get("wire", envelope["payload"]),
                "verbatim": envelope["payload"].get("words", "")}
    return None


def mock(store, item, option, surface=None):
    subject = item["subject"]
    name = (subject.get("mock_files", {}).get(option) if surface is None else next(
        (row["file"] for row in subject.get("mock_screens", {}).get(option, []) if row["id"] == surface), None))
    root = (Path(store.cursor().scratch) / "design").resolve()
    if name and Path(name).name == name:
        path = (root / name).resolve()
        if path.parent == root:
            return desktop.read_mock(path).strip()
    return ""
