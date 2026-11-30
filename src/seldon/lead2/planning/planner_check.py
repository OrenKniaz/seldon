"""C4/C9: read-only feedback on the planner's draft."""

import json
from collections import Counter
from pathlib import Path

from seldon.shared.answers import Mismatch
from . import review_options
from seldon.lead2.store.contracts import normalise_edits, typed_reply
from seldon.lead2.store.graph import Graph, edited
from seldon.shared.schema import validation_errors


def agreed_ids(spec):
    pins = spec.pins()
    return sorted(spec.snapshot(pins.get("B", pins.get("A", 0))).graph.nodes)


def check_context(spec, snapshot, references, owner_answer):
    graph = snapshot.graph
    return dict(nodes=graph.nodes, links=graph.links, references=references, agreed=agreed_ids(spec),
                owner_answer=owner_answer)


def validate(answer, snapshot, apply=None):
    """Resolve edits, decisions and delivery IDs through the same planning rules."""
    graph = Graph(snapshot["nodes"], tuple(map(tuple, snapshot["links"])))
    references = snapshot["references"]
    edits, errors = normalise_edits(graph, answer, references)
    owner_answer = answer.get("owner_answer")
    if owner_answer and owner_answer != snapshot["owner_answer"]:
        errors.append("Use the ID of the current owner's answer.")
        owner_answer = None
    offered = {question[key].strip() for question in answer.get("questions", ())
               for key in ("recommended_id", "alternative_id") if question.get(key)}
    attached = {references.get(row["ref"].strip().lstrip("$")) for row in answer.get("option_retire", ())
                if row["option_id"].strip() in offered}
    edits = [edit for edit in edits if edit["op"] != "retire" or edit["id"] not in attached]
    retired = {edit["id"] for edit in edits if edit["op"] == "retire" and edit["id"] in snapshot["agreed"]
               and graph.nodes[edit["id"]]["kind"] in {"story", "promise"}}
    if retired and not owner_answer:
        names = ", ".join(label for label, ref in references.items() if ref in retired)
        raise Mismatch("retire", f"Keep the agreed behavior at {names}. Ask the owner to choose between keeping it and changing it.")
    if edits:
        graph, names = apply(edits, owner_answer) if apply else edited(graph, {"edits": edits})
        references = references | {name.lstrip("$"): ref for name, ref in names.items()}
    if owner := answer.get("owner_person", "").strip().lstrip("$"):
        node = graph.nodes.get(references.get(owner), {})
        if node.get("kind") != "person" or not node.get("name"):
            errors.append("Use the named owner's person ID, or leave owner_person empty.")
    groups = review_options.offer(graph, answer, references, errors) if "findings" in answer else []
    order, issues = delivery_plan(answer["build_order"], graph, references) if answer.get("build_order") else ([], [])
    return references, groups, order, issues, errors + issues


def delivery_plan(rows, graph, references):
    stories = {ref: node["story"] for ref, node in graph.nodes.items() if node["kind"] == "story"}
    order = [dict(outcome=row["outcome"], stories=[references.get(label.lstrip("$"), label)
                  for label in row.get("stories", ())]) for row in rows]
    assigned = Counter(ref for row in order for ref in row["stories"])
    issues = [f"{ref!r}: use an exact story ref once." for ref, n in assigned.items() if ref not in stories or n != 1]
    issues += [f"Delivery {row['outcome']!r} needs its story refs." for row in order if not row["stories"]]
    if missing := stories.keys() - assigned:
        issues.append("Include these stories once in build_order: " + "; ".join(stories[ref] for ref in sorted(missing)))
    return ([dict(outcome="Complete product", stories=list(stories))] if issues else order), issues


def check(draft, question):
    schema = question["schema"]
    reply = typed_reply(draft, schema)
    if errors := validation_errors(reply, schema, "draft"):
        return errors
    if not (snapshot := question.get("renderContext", {}).get("answerCheck")):
        return ["Use the question.json from the planner call that asked for this draft."]
    return validate(reply["answer"], snapshot)[-1]


def main(file, question_file):
    try:
        draft = json.loads(Path(file).read_text(encoding="utf-8-sig"))
        question = json.loads(Path(question_file).read_text(encoding="utf-8-sig"))
        issues = check(draft, question)
    except (OSError, ValueError, TypeError, KeyError) as error:
        issues = [f"Could not check the draft. {error}"]
    print("\n".join(issues) if issues else "The draft passes the schema and plan ID checks.")
    return int(bool(issues))
