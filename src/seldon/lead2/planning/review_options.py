"""C8/C10: attach ordinary spec edits to the options the owner sees."""

from collections import defaultdict

from seldon.lead2.common import chat
from seldon.lead2.store.contracts import SPEC_EDITS, normalise_edits
from seldon.lead2.store.graph import edited
from seldon.lead2.common.views import changed_promises


def offer(graph, answer, references, errors):
    patches = defaultdict(dict)
    for kind in SPEC_EDITS:
        for row in answer[f"option_{kind}"]:
            key = row["question_id"].strip(), row["option_id"].strip()
            patches[key].setdefault(kind, []).append(row["ref"] if kind == "retire" else row)
    groups, group_ids = [], set()
    for index, question in enumerate(answer["questions"]):
        group_id, title = question["id"].strip(), question["question"].strip()
        if not (group_id and title) or group_id in group_ids:
            continue
        options, option_ids = [], {"other", "unclear"}
        for role in ("recommended", "alternative"):
            ref, label = question[f"{role}_id"].strip(), question[role].strip()
            if not (ref and label) or ref in option_ids:
                continue
            rows = patches.pop((group_id, ref), {})
            edits, issues = normalise_edits(graph, rows, references, prefix=f"{len(groups)}-{len(options)}-")
            errors.extend(f"answer.questions[{index}]: option {ref!r}, {issue}" for issue in issues)
            option, _ = edited(graph, {"edits": edits})
            changes = changed_promises(graph, option, detailed=True)
            means = "\n".join((question[f"{role}_means"], *changes))
            options.append({"id": ref, "label": label, "means": means, "edits": edits})
            option_ids.add(ref)
        if options:
            group_ids.add(group_id)
            groups.append(chat.group(group_id, title, options))
    errors.extend(f"answer.option_{kind}: Attach edits to a displayed question and option: {q!r}, {o!r}."
                  for (q, o), rows in patches.items() for kind in rows)
    return groups


def apply(spec, revision, approval, groups, picked, words):
    selected = [option for group in groups for option in group["options"]
                if option["id"] == picked.get(group["id"], {}).get("optionId") and option["edits"]]
    if not selected:
        return spec.snapshot(revision), []
    edits = [edit for option in selected for edit in option["edits"]]
    edits.sort(key=lambda edit: edit["op"] == "retire")
    edits.append(dict(op="add", name=None, node=dict(kind="dream", words=words)))
    result = spec.apply(dict(revision=revision, mode="substantive", edits=edits,
                             reason=f"Apply the owner's review choices ({approval})"), author="owner")
    changes = []
    for option in selected:
        refs = [result.names.get(edit[key], edit[key]) for edit in option["edits"]
                for key in ("name", "id", "source", "target") if edit.get(key)]
        consequence = option["means"].partition("\n- ")[0].strip() or option["label"]
        changes.append(dict(sentence=consequence, refs=refs))
    return spec.snapshot(result.revision), changes
