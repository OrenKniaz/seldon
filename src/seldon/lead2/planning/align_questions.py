"""C8/C23: bind local options to run-local issues and immutable decision receipts."""

import logging

from seldon.lead2.common import chat
from . import dream_map

LOG = logging.getLogger(__name__)


def question_id(value):
    value = value.strip()
    return value if not value or value.startswith("q") else "q-" + value


def key_for(value):
    value = value.strip()
    return value if value.startswith("gap:") else question_id(value)


def decisions(current):
    """Handles follow receipt order, including superseded answers. Never recycle one."""
    choices = current.get("choices", {})
    obsolete = {row.get("supersedes") for row in choices.values()}
    return {row.get("handle", f"d{i}"): (key, row) for i, (key, row) in enumerate(choices.items(), 1)
            if key not in obsolete}


def picked_label(row):
    if row.get("optionId") == "other":
        return row["text"]
    return " · ".join(filter(None, [row["label"], row["text"]]))


def display(row):
    return f"{row['question']} · {picked_label(row)}"


def receipt(row):
    return display(row) + (f" — {row['meaning']}" if row.get("meaning") and row.get("optionId") != "other" else "")


def open_groups(current):
    if "issues" in current:
        return current["issues"]
    return [*current.get("questions", []), *dream_map.groups(current.get("map", {"gaps": []}))]


def save(current, ref, pick, raw, revision, issue):
    saved = current.setdefault("choices", {})
    saved[ref] = {**pick, "revision": revision, "receipt": raw, "issueId": issue.get("issueId"),
                  "handle": f"d{len(saved) + 1}", "supersedes": issue.get("supersedes")}
    current.setdefault("newChoices", []).append(ref)


def record(current, choices, request, raw, revision):
    groups = {row["id"]: row for row in open_groups(current)}
    for key, pick in choices.items():
        save(current, f"{request}/{key}", pick, raw, revision, groups[key])
    current["issues"] = [row for key, row in groups.items() if key not in choices]


def reconcile(current, answer, mapped, source):
    """Only explicit links carry a decision or replace an open issue across offers."""
    prior = decisions(current)
    old = {g["id"]: g for g in current.get("issues", []) + current.get("laterQuestions", [])}
    by_issue = {g["issueId"]: g for g in old.values()}
    links = {key_for(row["question"]): row for row in answer["matched_answers"] if row["why"].strip()}
    answered = {row["group"]: row["issueId"] for _, row in prior.values()
                if row.get("issueId") and (row["receipt"] == current.get("trigger")
                                          or row["group"].startswith("gap:"))}
    incoming = chat.product_groups([{**q, "id": question_id(q["id"]) or f"q{i}"}
                                    for i, q in enumerate(answer["questions"], 1)])
    gaps = mapped["gaps"]
    fresh = {g["id"].strip() for g in answer.get("map", {}).get("gaps", [])}
    aliases = duplicate_gaps([g for g in gaps if g["id"] in fresh], old.keys() | {g["id"] for g in incoming})
    for gap in gaps:
        if gap["id"] in fresh:
            gap["sameAs"] = aliases.get(gap["id"], "")
    incoming.extend(g for g in dream_map.groups(mapped) if g["id"][4:] in fresh)
    incoming = {g["id"]: g for g in incoming}.values()
    for gap, key in aliases.items():
        if link := links.get("gap:" + gap):
            links.setdefault(key, link)

    changes, bound = {}, {}
    removed = {"gap:" + r["id"].strip() for r in answer.get("remove_map", []) if r["collection"] == "gaps"}
    issues = {k: g for k, g in old.items() if k not in removed}
    for i, group in enumerate(incoming, 1):
        key = group["id"]
        link = links.get(key, {})
        action, target = link.get("action"), link.get("decision", "").strip().lstrip("$")
        if action == "continue" and target in prior:
            action = "match"
        if key in answered and (action in {"continue", "answer"} or not action and key.startswith("gap:")):
            bound[key] = answered[key]
            continue
        previous = None
        if action in {"continue", "answer", None} or action != "new" and target not in prior:
            previous = old.get(key) or by_issue.get(target)
            if previous and target and target != previous["issueId"]:
                previous.update(material=True, assumed=False, why="Please clarify this choice.")
                continue
        if previous:
            issues.pop(previous["id"], None)
            group = {**previous, **group}
            group.pop("carriedBy", None)
        if action in {"match", "reopen"} and target in prior:
            receipt, choice = prior[target]
            if action == "match":
                bound[key] = choice.get("issueId")
                changes[receipt] = f"Already answered · {display(choice)} — {link['why']}"
                continue
            group.update(supersedes=receipt, material=True, why=link["why"])
            changes[receipt] = f"Revisit · {display(choice)} — {link['why']}"
        if key in issues:
            other = issues.pop(key)
            alias = "q-" + other["issueId"]
            issues[alias] = {**other, "id": alias}
        if action in {"match", "reopen", "continue"} and not previous and target not in prior:
            group.update(material=True, why=link["why"])
        group["issueId"] = (previous or {}).get("issueId") or f"i{source[1:]}-{i}"
        issues[key] = group
        bound[key] = group["issueId"]

    for row in answer["alternatives"]:
        if group := issues.get(key_for(row["question"])):
            group["options"].append(dict(id=f"o{len(group['options']) + 1}", label=row["label"], means=row["means"]))
    by_issue = {g["issueId"]: g for g in issues.values()}
    unbound = []
    for row in answer["concerns"]:
        ref = row["question"].strip().lstrip("$")
        key = key_for(ref)
        group = issues.get(key) or by_issue.get(ref)
        if group:
            group.pop("carriedBy", None)
            group.update(later=row["disposition"] == "later",
                         material=row["disposition"] == "material", why=row["why"],
                         assumed=row["disposition"] == "assume" and bool(group["options"]))
        elif key not in bound and row["disposition"] == "material":
            unbound.append(row["question"] + " · " + row["why"])
    current["unboundConcerns"] = unbound
    if unbound:
        current["readiness"] = {"ready": False, "why": "\n".join(unbound)}
    current["laterQuestions"] = [g for g in issues.values() if g.get("later")]
    current["issues"] = [g for g in issues.values() if not g.get("later")]
    for gap in gaps:
        if gap["id"] in fresh:
            key = gap.get("sameAs") or "gap:" + gap["id"]
            gap["issueId"] = bound.get(key) or old.get(key, {}).get("issueId")
    return changes


def duplicate_gaps(gaps, question_ids):
    """Resolve only planner-declared aliases. Unknown IDs leave the gap answerable."""
    aliases = {}
    for gap in gaps:
        key = question_id(gap.get("sameAs", "") or gap["id"])
        if key in question_ids:
            aliases[gap["id"]] = key
        elif gap.get("sameAs"):
            LOG.warning("Dropped unknown question ID %r from gap %r", key, gap["id"])
    return aliases
