"""C8/C23: keep product questions and their recorded answers addressable across offers."""

from itertools import count

from seldon.lead2.common import chat


def _id(value):
    value = value.strip()
    return value if not value or value.startswith("q") else "q-" + value


def answered_ids(current):
    return set(current.get("answered", [])) | {receipt.rpartition("/")[2] for receipt in current.get("choices", {})}


def suppress(current, matches):
    receipts = current.get("choices", {})
    matched = (row["question"].strip() for row in matches if row["receipt"].strip() in receipts)
    return answered_ids(current) | {key if key.startswith("gap:") else _id(key) for key in matched}


def groups(rows, current, answered):
    ids = [_id(row.get("id", "")) for row in rows]
    # Earlier replies may omit IDs. Allocate fresh ones without mistaking a new
    # first question for the first question on a previous offer.
    reserved = answered | set(ids) | {row["id"] for row in current.get("questions", [])}
    available = (f"q{i}" for i in count(1) if f"q{i}" not in reserved)
    seen = set(answered)
    questions = []
    for row, key in zip(rows, ids, strict=True):
        key = key or next(available)
        if key not in seen:
            questions.append({**row, "id": key})
            seen.add(key)
    return chat.product_groups(questions)
