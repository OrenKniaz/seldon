"""R15: ask once about open work the builder keeps returning or cannot do here."""

from dataclasses import replace

from seldon.lead2.common import chat
from seldon.lead2.common import repeated_work as loop
from seldon.shared import decisions, rule_hits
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


def offer(store, revision, source, report, local, answered):
    if report["revision"] != revision or report["outcome"] == "done" and not local:
        return False
    needs = prerequisites(report)
    blockers = {row["id"]: row for row in report.get("remaining", ()) if row.get("status") == items.BLOCKED}
    history, capped, answered_ids = loop.work_guard(store, revision, local)
    repeats = set(report.get("repeats", ()))
    guard = local.keys() & (repeats | capped)
    guard = {key for key in guard if history[key]}
    affected = guard | local.keys() & needs.keys() | {key for key in blockers.keys() & local if history[key]}
    if source in answered:
        affected -= set(answered[source]["ids"])
    if not affected:
        return False
    choices = (loop.work_options((history[key] for key in affected), answered_ids & guard & affected)
               if guard & affected else chat.options(
        ("provide", "I'll provide it, then continue", "Pause until the builder can do the listed work."),
        ("field", "Make it an owner check at C", "Continue with this item unverified."),
        ("drop", "Drop it from this delivery", "Continue and disclose the exclusions at C."),
    ))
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
    with store.transaction():
        ref = chat.request(store, GATE, revision, [chat.group(chat.ROUND, question, choices)],
                           proposal=loop.owner_history(store, revision, affected, "\n".join(lines), work=True),
                           summary=question, source=source, work_ids=sorted(affected),
                           threshold=sorted(capped & affected))
        if ref:
            for key in sorted(affected):
                rule = ("build-attempts" if key in capped else "build-same-approach" if key in guard
                        else "build-prerequisite" if key in needs else "build-blocked")
                rule_hits.hit(store, rule, key, len(history[key]), "ask-owner", source, request=ref)
    return True


def answer(store, spec, provider, ref, item, reply, words, choices):
    subject = item["subject"]
    ids = subject["work_ids"]
    picked = next(row["optionId"] for row in choices if row["group"] == chat.ROUND)
    text = chat.reply_text(reply, choices)
    if picked == "other":
        options = item["ask"]["groups"][0]["options"]
        if not any(row["id"] == "continue" for row in options):
            options += chat.options(("continue", "Follow the owner's instructions", "Apply an alternative."))
        direction = loop.owner_direction(store, provider, "LEAD2-BUILD-DIRECTION", options, text,
                                    work_ids=ids, **{"Unfinished work": item["ask"]["proposal"]})
        ids = sorted(set(ids).intersection(direction["work_ids"]))
        picked = direction["option"] if ids and direction["option"] != "other" else "clarify"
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
            if picked in {"report", "field"}:
                report = store.read(subject["source"])
                checks = remaining(report)
                loop.defer(store, revision, raw, {key: report.get("repeats", {}).get(key) or checks[key]
                                                 for key in ids}, field=picked == "field")
            store.record("lead2_build_direction", {
                "source": subject["source"], "revision": revision, "reply": raw,
                "disposition": picked, "ids": ids, "work": work,
                "threshold": sorted(set(ids) & set(subject.get("threshold", ()))),
            })
            action = {"continue": "keep-going", "provide": "pause-for-prerequisite",
                      "field": "owner-field-check", "drop": "owner-dropped", "report": "carry-unverified"}[picked]
            rule_hits.resolve(store, ref, raw, {key: action if key in ids else "keep-going"
                                               for key in subject["work_ids"]})
            store.cursor(replace(cursor, decision=None, failure=pause_reason))
    if paused or picked == "clarify":
        raise decisions.Waiting()
