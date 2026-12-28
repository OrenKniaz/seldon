"""C4/C10: apply a planner's correction to its rejected draft by record ID."""

import re
from collections import Counter, defaultdict
from time import time

from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store.contracts import CITED, NODE_BODIES, REF_GUIDE, TITLE, cited_row
from seldon.shared import rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.decisions import Waiting
from seldon.shared.questions import AnswerRejected
from seldon.shared.states import advance
from seldon.shared.schema import array, choice, obj, validation_errors

PENDING = "lead2_correction_open"


def scope(store):
    # One planning turn can span several calls and owner directions.
    return f"correction:{store.records('transition')[-1][0]}"


def pending(store, cycle):
    return next((row for _, _, row in reversed(store.records(PENDING)) if row["scope"] == cycle), {})


def _issues(reason):
    # Removing an earlier row can move the same broken reference to a different offset.
    return {"draft:" + re.sub(r"^(answer\.\w+)\[\d+\]", r"\1", line): line
            for line in reason.splitlines() if line}


def failed(store, cycle, draft, reason, previous, revision):
    """Charge a repair only to the problems it was asked to fix."""
    with store.transaction():
        cause = store.record(PENDING, dict(scope=cycle, draft=draft, reason=reason))
        if not previous:
            return
        issues = _issues(reason)
        loop.record(store, cycle, store.read(draft)["attempt"], _issues(store.read(previous)["reason"]),
                    {}, tried="Update the plan", failed=issues)
        exhausted = loop.exhausted_counts(store, cycle, issues)
        if not exhausted:
            return
        if requested := store.cursor().requestedChange:
            from .release_change import owner_words

            words = owner_words(store, store.read(requested))
            request = loop.offer(store, revision, cycle, issues, correction="\n\n".join(words))
            for key, count in exhausted.items():
                rule_hits.hit(store, "planning-correction-attempts", key, count, "ask-owner", cause,
                              request=request)
    if requested:
        raise Waiting()
    raise AnswerRejected(reason.splitlines(), True)


def accepted(store, cycle):
    if pending(store, cycle):
        store.record(PENDING, {"scope": cycle})


def recover(store, rejected, question, accept):
    """Retry consumption of a legacy draft under today's contract before asking for a patch."""
    from .planner_check import planning_reply

    failed = store.read(rejected)
    if failed["kind"] != question["kind"]:
        return False
    reply = planning_reply(failed["answer"], question["schema"])
    if validation_errors(reply, question["schema"]):
        return False
    with store.transaction():
        source = store.record("answer", dict(attempt=failed["attempt"], kind=failed["kind"], unit=None,
                                            answer=reply["answer"], binding=None, recoveredFrom=rejected))
        accept(source, reply["answer"])
        store.record("attempt_end", dict(attempt=failed["attempt"], result=source, finishedAt=time()))
    return True


def reply(store, spec, user, ref, item):
    from . import release_change
    from .planning_edits import _finish_plan

    def apply(choice, words, raw, subject):
        if choice == "skip":
            accepted(store, subject["loop_scope"])
            requested = store.cursor().requestedChange
            if change := release_change.direction(store, requested):
                advance(store, "keep-" + change["subject"]["originState"], raw, requestedChange=None)
            elif requested:
                _finish_plan(store, subject["lead2_revision"], raw)
        elif words:
            store.record("lead2_correction_direction", {"scope": subject["loop_scope"], "words": words})
    return loop.reply(store, spec, user, ref, item, apply)


def _addresses(draft) -> dict[str, dict[str, int | None]]:
    """Map IDs under their owning field to original row offsets, or None for a scalar."""
    addresses = {}
    for field, value in draft.items():
        if not isinstance(value, list):
            addresses[field] = {field: None}
            continue
        rows = {f"{field}:{offset + 1}": offset for offset in range(len(value))}
        names = [row.get("ref") or row.get("id") if isinstance(row, dict) else row for row in value]
        counts = Counter(names)
        # Positional IDs retain their meaning even if a draft name collides with one.
        rows.update({name: offset for offset, name in enumerate(names)
                     if isinstance(name, str) and name and counts[name] == 1 and name not in rows})
        addresses[field] = rows
    return addresses


def question(original, reason, draft):
    addresses = _addresses(draft)
    fields = original["schema"]["properties"]["answer"]["properties"]
    operations = []
    guide = "changes[].id = a shown address to revise, or empty to add. " + REF_GUIDE
    for field, schema in fields.items():
        if field in loop.RETURN_FIELDS:
            continue
        value = schema.get("items", schema)
        operations.append(obj(field=choice(field), id=TITLE, value={"anyOf": [value, {"type": "null"}]}))
    schema = obj(answer=obj(changes={**array({"anyOf": operations}), "description": guide},
                            correction_note={"type": "string"}))
    # Each row shows its preferred ID. The consumer also accepts its original positional ID.
    shown = {field: list({offset: ref for ref, offset in rows.items()}.values())
             for field, rows in addresses.items() if rows}
    prompt = f"""{guide}\n{reason}\nCorrect only the reported items. Use the address under each field as id and the new record as value.
Use null to remove a list item or an empty id to add one. If a fix is impossible, omit the bad record and explain
in correction_note. Otherwise leave correction_note empty."""
    facts = {"Owner's words": "", "Rejected draft addresses": shown}
    links = {ref: row for field, handles in shown.items() if isinstance(draft[field], list)
             for ref, row in zip(handles, draft[field], strict=True)
             if isinstance(row, dict) and "targets" in row}
    if links:
        facts["Draft links"] = links
    for field, handles in shown.items():
        if isinstance(draft[field], list):
            conflicts = {key: row for key, row in zip(handles, draft[field], strict=True)
                         if isinstance(row, dict) and row.get("ref") and row["ref"] not in addresses[field]}
            if conflicts:
                facts.setdefault("Duplicate references", {})[field] = conflicts
    if direction := original["facts"].get("Owner correction direction"):
        facts["Owner correction direction"] = direction
    request = {**original, "prompt": prompt, "schema": schema, "renderContext": {"lead2": True}, "facts": facts}
    context = original.get("renderContext", {}).get("answerCheck", {})
    return request, lambda patch: _apply(draft, addresses, patch, context)


def _apply(draft, addresses, patch, context):
    answer = {**draft, "correction_note": patch["correction_note"]}
    replacements, additions = defaultdict(dict), defaultdict(list)
    scalars = set()
    nodes, references = context.get("nodes", {}), context.get("references", {})
    for index, change in enumerate(patch["changes"]):
        field, ref, value = change["field"], change["id"], change["value"]
        if isinstance(draft[field], list):
            if field in CITED and value is not None:
                value = cited_row(value)
                name = value["ref"]
                target = nodes.get(references.get(name, name))
                if ref in addresses[field]:
                    # A positional address can disambiguate two conflicting draft names.
                    old = draft[field][addresses[field][ref]]["ref"]
                    if old in addresses[field]:
                        value = {**value, "ref": old}
                elif ref and ref not in references and ref not in nodes and target and target["kind"] != field:
                    # An addition supplied its local name in id and a plan handle in ref.
                    value, ref = {**value, "ref": ref}, ""
                elif not ref and not target:
                    # Let the compiler merge identical additions and separate unbound local names.
                    if value not in draft[field] and value not in additions[field]:
                        additions[field].append(value)
                    continue
            if not ref and value is not None:
                # Adding a row under a unique draft name revises that row.
                name = value["ref"] if field in NODE_BODIES else None
                if name not in addresses[field] or draft[field][addresses[field][name]].get("ref") != name:
                    additions[field].append(value)
                    continue
                ref = name
            if ref in addresses[field]:
                replacements[field][addresses[field][ref]] = value
                continue
        elif ref in addresses[field] and field not in scalars and (value is not None or isinstance(draft[field], str)):
            answer[field] = "" if value is None else value  # A cleared text field is empty, not missing.
            scalars.add(field)
            continue
        raise Mismatch(field, f"answer.changes[{index}].id: expected a shown {field} address, got {ref!r}.")
    for field in replacements.keys() | additions.keys():
        retained = (replacements[field].get(offset, row) for offset, row in enumerate(draft[field]))
        answer[field] = [row for row in retained if row is not None] + additions[field]
    return answer
