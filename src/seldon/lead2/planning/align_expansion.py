"""Resolve expansion references and check the planner's declared topic coverage."""

import logging

from seldon.shared import rule_hits

LOG = logging.getLogger(__name__)


def proposals(answer, current):
    existing = {row["id"]: row["status"] for row in current.get("ideas", [])}
    rows = []
    for row in answer.get("ideas", []):
        revised = row["revises"].strip()
        if revised and not (
            existing.get(revised) == "editing"
            or existing.get(revised) == "passed" and current.get("newDirection")
        ):
            LOG.warning("Dropped expansion revision with unavailable idea ID %r", revised)
            continue
        rows.append({**row, "id": row.get("id", "").strip(), "revises": revised})
    return rows


def coverage(topics, idea_ids):
    rows = {}
    for row in topics:
        key = row["id"].strip()
        refs = list(dict.fromkeys(ref.strip() for ref in row["ideaIds"]))
        for ref in refs:
            if ref not in idea_ids:
                LOG.warning("Dropped unknown idea ID %r from owner topic %r", ref, key)
        rows[key] = {**row, "id": key, "ideaIds": [idea_ids[ref] for ref in refs if ref in idea_ids],
                     "reason": row["reason"].strip()}
    return rows


def missing(rows):
    return {key: row for key, row in rows.items() if not (row["ideaIds"] or row["reason"])}


def feedback(rows):
    return [f"{row['topic']} ({key}): cite a covering idea ID or give a one-line reason."
            for key, row in missing(rows).items()]


def known_ideas(current):
    return {row["id"]: row["id"] for row in current.get("ideas", [])
            if row["status"] in {"proposed", "accepted"}}


def retry(store, source, draft, issues, apply):
    # Preserve the planner's original topic list if the correction omits a row.
    required = {row["id"].strip(): row for row in draft["topics"]}
    reading = draft.get("named", [])
    for key in issues:
        rule_hits.hit(store, "align-topic-coverage", f"{source}/{key}", 1, "ask-for-exact-correction", source)

    def preserve(patch):
        revised = apply(patch)
        topics = {row["id"].strip(): row for row in revised["topics"]}
        named = {row["id"].strip(): row for row in [*reading, *revised.get("named", [])]}
        return {**revised, "topics": list((required | topics).values()), "named": list(named.values()),
                "coverageRetry": source}

    return preserve
