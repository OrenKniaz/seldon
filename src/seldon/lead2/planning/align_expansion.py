"""Resolve expansion references and check the planner's declared topic coverage."""

import logging

from seldon.shared import rule_hits

LOG = logging.getLogger(__name__)


def proposals(answer, current, references, nodes):
    existing = {ref: row for row in current.get("ideas", [])
                for ref in (row["id"], *row.get("aliases", []))}
    seen = set()
    for row in answer.get("ideas", []):
        handle = row["id"].strip().lstrip("$")
        ref = row["revises"].strip().lstrip("$")
        if ref not in existing and nodes.get(references.get(ref), {}).get("kind") == "story":
            # An addition to a feature is a new idea, never an edit to the agreed feature.
            ref = ""
        prior = existing.get(ref or handle)
        if ref and (not prior or handle in existing and existing[handle] != prior):
            continue
        if prior:
            # Only an explicit revival can bring a passed idea back onto the ballot.
            if prior["status"] == "passed" and not (ref and current.get("newDirection")
                                                    and prior.get("ownerReply") != current.get("trigger")):
                continue
            if prior["status"] in {"accepted", "rejected", "later"}:
                continue
            ref = prior["id"]
        if (ref or handle) and (ref or handle) in seen:
            continue
        seen.add(ref or handle)
        yield {**row, "id": handle, "revises": ref}


def expand(current, answer, source, references, nodes):
    ideas = {row["id"]: row for row in current.get("ideas", [])}
    # Wanting to lock stops further rounds, but the owner always gets to answer the first ideas.
    hold = current.get("lockIntent") and bool(ideas)
    for number, idea in enumerate(proposals(answer, current, references, nodes), 1):
        previous = idea.pop("revises")
        key = previous or f"idea:{source}-{number}"
        status = "later" if hold and not previous else "proposed"
        aliases = ideas.get(key, {}).get("aliases", [])
        if handle := idea.pop("id"):
            aliases = list(dict.fromkeys([*aliases, handle]))
        people = [ref for label in idea["people"] if nodes.get(
            ref := references.get(label.strip().lstrip("$")), {}).get("kind") == "person"]
        ideas[key] = {**idea, "id": key, "aliases": aliases, "status": status,
                      "people": list(dict.fromkeys(people))}
    current.update(ideas=list(ideas.values()), plannerRisks=answer["thin"],
                   ownerAlerts=answer.get("owner_alerts", []))
    ids = known_ideas(current)
    incoming = coverage(answer["topics"], ids)
    topics = {r["id"]: r for r in current.get("topics", [])}
    current["topics"] = list((topics | incoming).values())
    return missing(incoming)


def outstanding(current):
    """A pass takes effect even on a local Review without a planner round."""
    active = known_ideas(current)
    named = {r["id"] for r in current.get("named", []) if r["kind"] == "topic" and "features" in r}
    for row in current.get("topics", []):
        row["ideaIds"] = [ref for ref in row["ideaIds"] if ref in active]
        if not row["ideaIds"] and row["id"] not in named:
            reason = row["reason"] or "No current proposal or assessment."
            yield bool(row["reason"]), f"{row['topic']} — {reason}"
    for row in current.get("ideas", []):
        if row["status"] == "editing":
            yield False, f"Edit still pending · {row['title']} — {row['direction']}"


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
    return {key: row["id"] for row in current.get("ideas", [])
            for key in (row["id"], *row.get("aliases", []))
            if row["status"] in {"proposed", "accepted", "later"}}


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
