"""R15: ask once about open work the builder keeps returning or cannot do here."""

from dataclasses import replace

from seldon.lead2.common import chat
from seldon.lead2.common import repeated_work as loop
from seldon.shared import decisions
from . import items

GATE = "Unfinished build work"


def remaining(report):
    return {row["id"]: row["check"] for row in report.get("remaining", ()) if row["id"]}


def prerequisites(report):
    return {row["id"]: row["why"] for row in report.get("prerequisites", ()) if row["why"]}


def owner_items(store, revision, disposition):
    items = {}
    for _, _, row in store.records("lead2_build_direction"):
        if row.get("revision") != revision or row.get("disposition") != disposition:
            continue
        report = store.read(row["source"])
        work, needs = remaining(report), prerequisites(report)
        items.update({key: {"check": work[key], "why": needs.get(key) or "The owner will check this at C."}
                      for key in row["ids"]})
    return items


def same_remaining(store, report, answered=(), *, revision=None):
    ids = remaining(report).keys()
    rounds = [row for ref, _, row in store.records("lead2_return")[-loop.ROUTE_AFTER:] if ref not in answered]
    return loop.repeated_rounds(rounds, lambda row: row["outcome"] == report["outcome"]
                           and (revision is None or row["revision"] == revision) and remaining(row).keys() == ids)


def offer(store, revision, source, report, local, answered):
    if report["revision"] != revision or report["outcome"] == "done" and not local:
        return False
    needs = prerequisites(report)
    blockers = {row["id"]: row for row in report.get("remaining", ()) if row.get("status") == items.BLOCKED}
    capped = loop.exhausted(store, revision, local)
    boundary = next((ref for ref, _, row in reversed(store.records("lead2_build_direction"))
                     if row.get("revision") == revision), None)
    rounds = loop.stagnant(store, revision, report.get("loopPhase", "build"), boundary)
    affected = (local.keys() & (needs.keys() | blockers.keys())) | capped
    if rounds:
        affected |= local.keys()
    if source in answered:
        affected -= set(answered[source]["ids"]) - capped
    if not affected:
        return False
    choices = chat.options(
        ("field", "Make it an owner check at C", "Continue and show the listed work as unverified at C."),
        ("drop", "Drop it from this delivery", "Continue and disclose the exclusions at C."),
    )
    if not capped & affected:
        choices[:0] = chat.options(("provide", "I'll provide it, then continue",
                                    "Pause. Resume when the builder can do the listed work."))
    question = "How should we handle this unfinished build work?"
    labels = {ref: row["label"] for ref, _, row in store.records(items.ITEM)}
    lines = []
    for key, check in local.items():
        if key not in affected:
            continue
        text = f"{key}: {check}" + (f" — Needs {needs[key]}" if key in needs else "")
        if blocker := blockers.get(key):
            dependency = blocker["blocked_by"]
            label = f" ({labels[dependency]})" if dependency in labels else ""
            text += f" — Blocked by {dependency}{label}. {blocker['reason']}"
        lines.append(text)
    chat.request(store, GATE, revision, [chat.group(chat.ROUND, question, choices)],
                 proposal=loop.owner_history(store, revision, affected | rounds, "\n".join(lines)),
                 summary=question, source=source, work_ids=sorted(affected))
    return True


def answer(store, spec, provider, ref, item, reply, words, choices):
    subject = item["subject"]
    ids = subject["work_ids"]
    picked = next(row["optionId"] for row in choices if row["group"] == chat.ROUND)
    text = chat.reply_text(reply, choices)
    if picked == "other":
        options = item["ask"]["groups"][0]["options"]
        if not loop.exhausted(store, subject["lead2_revision"], ids):
            options += chat.options(("continue", "Follow the owner's instructions", "Apply an alternative."))
        direction = loop.owner_direction(store, provider, "LEAD2-BUILD-DIRECTION", options, text,
                                    work_ids=ids, **{"Unfinished work": item["ask"]["proposal"]})
        ids = sorted(set(ids).intersection(direction["work_ids"]))
        picked = direction["option"] if ids else "clarify"
    paused = picked == "provide"
    pause_reason = ""
    if paused:
        report = store.read(subject["source"])
        needs, work = prerequisites(report), remaining(report)
        pending = " ".join(needs.get(key) or work[key] for key in ids)
        pause_reason = f"Waiting for the owner to supply what the builder needs and resume. {pending}"
    with store.transaction():
        cursor = store.cursor()
        if ref != cursor.decision:
            return
        revision = spec.snapshot().revision
        if (subject["source"], subject["lead2_revision"]) != (cursor.leadReturn, revision):
            store.cursor(replace(cursor, decision=None))
            return
        if picked == "clarify":
            store.record("user_words", {**reply, "words": words, "origin": item["origin"], "rejected": True})
            store.cursor(replace(cursor, failure="Choose an option or describe what to do with the listed work."))
        else:
            raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
            work = text or ("The owner asked to retry after providing the prerequisite." if paused else "")
            store.record("lead2_build_direction", {
                "source": subject["source"], "revision": revision, "reply": raw,
                "disposition": picked, "ids": ids, "work": work,
            })
            store.cursor(replace(cursor, decision=None, failure=pause_reason))
    if paused or picked == "clarify":
        raise decisions.Waiting()
