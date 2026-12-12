"""C8/C23: keep product questions and their recorded answers addressable across offers."""

import logging
from itertools import count

from seldon.lead2.common import chat


LOG = logging.getLogger(__name__)


def question_id(value):
    value = value.strip()
    return value if not value or value.startswith("q") else "q-" + value


def decisions(current):
    """Handles follow receipt order, including superseded answers. Never recycle one."""
    choices = current.get("choices", {})
    obsolete = {row.get("supersedes") for row in choices.values()}
    return {row.get("handle", f"d{i}"): (key, row) for i, (key, row) in enumerate(choices.items(), 1)
            if key not in obsolete}


def display(row):
    return f"{row['question']} · {row['text'] or row['label']}"


def reconcile(current, answer, mapped):
    prior = decisions(current)
    links = {}
    for row in answer.get("matched_answers", []):
        ref = row["decision"].strip().lstrip("$")
        key = row["question"].strip()
        if row["action"] != "new" and ref in prior and row["why"].strip():
            links[key if key.startswith("gap:") else question_id(key)] = row, prior[ref]

    questions = {row["id"]: row for row in current.get("questions", [])}
    reserved = set(questions) | {row["group"] for _, row in prior.values() if "group" in row}
    reserved.update(question_id(row["id"]) for row in answer["questions"])
    available = (f"q{i}" for i in count(1) if f"q{i}" not in reserved)
    for row in answer["questions"]:
        key = question_id(row["id"]) or next(available)
        for group in chat.product_groups([{**row, "id": key}]):
            questions[key] = group

    aliases = duplicate_gaps(mapped["gaps"], questions)
    changes = {}
    reopen = dict(current.get("reopen", {}))
    matched = set()
    for key in [*questions, *("gap:" + gap["id"] for gap in mapped["gaps"])]:
        if key not in links:
            continue
        row, (receipt, choice) = links[key]
        again = row["action"] == "reopen"
        target = aliases.get(key[4:], key) if key.startswith("gap:") else key
        if again:
            reopen[target] = receipt
            changes[receipt] = f"Revisit · {display(choice)} — {row['why']}"
        else:
            changes.setdefault(receipt, f"Already answered · {display(choice)} — {row['why']}")
            matched.add(target)
    matched.difference_update(reopen)
    for key in matched:
        questions.pop(key, None)
    mapped["gaps"] = [{**gap, "sameAs": aliases.get(gap["id"], "")} for gap in mapped["gaps"]
                      if "gap:" + gap["id"] not in matched and aliases.get(gap["id"]) not in matched]
    return list(questions.values()), reopen, changes


def duplicate_gaps(gaps, question_ids):
    """Resolve only planner-declared aliases. Unknown IDs leave the gap answerable."""
    aliases = {}
    for gap in gaps:
        if key := question_id(gap.get("sameAs", "")):
            if key in question_ids:
                aliases[gap["id"]] = key
            else:
                LOG.warning("Dropped unknown question ID %r from gap %r", key, gap["id"])
    return aliases
