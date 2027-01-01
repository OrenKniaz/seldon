"""C4/C9: read-only feedback on the planner's draft."""

import json
import os
import re
import shlex
import sys
from pathlib import Path

from seldon.shared import coaching
from seldon.shared.answers import Mismatch
from seldon.shared.questions import decode
from . import align_expansion, dream_map, review_options
from seldon.lead2.common.delivery_plan import place, placements, wave_label
from seldon.lead2.common.field_access import access_fields, access_ids, merge_access
from seldon.lead2.store.contracts import normalise_edits, story_fields, typed_reply
from seldon.lead2.store.graph import Graph, edited
from seldon.shared.schema import declared_fields, validation_errors


def step_ids(data):
    return [row["id"] for row in data.get("named", ()) if row["kind"] == "step"] + [
        row["id"] for row in data.get("map", {}).get("tiles", ())]


def check_context(spec, snapshot, references, owner_answer, align):
    graph, pins = snapshot.graph, spec.pins()
    return dict(nodes=graph.nodes, links=graph.links, references=references, owner_answer=owner_answer,
                agreed=sorted(spec.snapshot(pins.get("B", pins.get("A", 0))).graph.nodes), steps=step_ids(align),
                surfaces=sorted(dream_map.surface_ids(align.get("map", {}))),
                tile_surfaces={t["id"]: t.get("surface") for t in align.get("map", {}).get("tiles", [])},
                align=dict(ideas=[{"id": row["id"], "status": row["status"]} for row in align.get("ideas", [])],
                           newDirection=bool(align.get("newDirection")), newChoices=bool(align.get("newChoices"))))


def resolve(rows, references):
    def ids(labels):
        keys = (label.strip().lstrip("$") for label in labels)
        return list(dict.fromkeys(references.get(key, key) for key in keys))

    return [{**row, "stories": ids(row["stories"]), "after": ids(row.get("after", ()))} for row in rows]


def plan_access(previous, answer, references, errors):
    access = merge_access(previous, answer.get("access", []), references)
    fields = access_fields({"access": access})
    order = answer.get("build_order") or previous.get("build_order", [])
    for i, wave in enumerate(order):
        for key in access_ids(wave):
            if key in fields:
                continue
            fix = "Use a declared ID in this wave's access list."
            if "access" in answer:
                fix = f"Add a declaration with id {key!r} to answer.access or correct the wave's access ID."
            errors.append(f"answer.build_order[{i}]: {wave_label(i + 1, wave)} names access {key!r} "
                          f"without a declaration. {fix}")
    return access


def owner_corrections(answer, snapshot):
    requests = snapshot.get("requests", {})
    reply = snapshot.get("owner_answer") or snapshot.get("align", {}).get("reply")
    for index, row in enumerate(answer.get("story_edits", [])):
        if row.get("priority"):
            if not row["request"] and reply and len(requests) == 1:
                row["request"] = reply
            if not requests.get(row["request"], "").strip():
                yield f"answer.story_edits[{index}]: Cite the owner request ID or leave priority empty."
    # Reserve the attribution for the message attached by inbox.record, including on repaired drafts.
    for field in ("story", "story_edits", "scope_changes", "option_story"):
        for index, row in enumerate(answer.get(field, [])):
            for key in ("story", "decision", "sentence", "nice_why", "core_job_why"):
                text = row.get(key, "")
                if re.search(r"\bas requested\b", text, re.I) and text not in requests.values():
                    yield (f"answer.{field}[{index}]: State the change without 'as requested'. "
                           "Seldon attaches the owner message.")
                    break


def validate(answer, snapshot, apply=None):
    """Resolve edits, decisions and delivery IDs through the same planning rules."""
    graph = Graph(snapshot["nodes"], tuple(map(tuple, snapshot["links"])))
    references = snapshot["references"]
    removed = {row["id"].strip() for row in answer.get("remove_map", []) if row["collection"] == "surfaces"}
    surfaces = (set(snapshot.get("surfaces", [])) | dream_map.surface_ids(answer.get("map", {}))) - removed
    answer = {**answer, **{
        key: [{**row, "surface": dream_map.story_surface(row["surface"], surfaces, row["ref"])}
              if "surface" in row else row for row in answer[key]]
        for key in ("story", "option_story") if key in answer
    }}
    issues = list(owner_corrections(answer, snapshot))
    if issues and apply:
        raise Mismatch("answer", "\n".join(issues))
    merges, errors = people_merges(graph, answer, references)
    errors.extend(issues)
    steps = snapshot.get("steps", []) + step_ids(answer) + answer["build_work"] if "build_work" in answer else []
    before, inherited = graph, []
    edits, edit_errors = normalise_edits(graph, answer, references, steps=steps, inherited=inherited)
    # Owner additions through story_edits have no surface field. Keep an unambiguous placement.
    if answer.get("placements"):
        tiles = {**snapshot.get("tile_surfaces", {})}
        tiles.update((t["id"], t.get("surface")) for t in answer.get("map", {}).get("tiles", []))
        homes = {}
        for row in answer["placements"]:
            key = row["tile"].strip().lstrip("$")
            surface = tiles.get(key, key)
            if surface in surfaces and row["scope"] in {"in", "later"}:
                for label in row["stories"]:
                    homes.setdefault(label.strip().lstrip("$"), set()).add(surface)
        for edit in edits:
            if edit["op"] == "add" and edit["node"]["kind"] == "story" and not edit["node"].get("surface"):
                candidates = homes.get(edit["name"].lstrip("$"), ())
                if len(candidates) == 1:
                    edit["node"]["surface"] = next(iter(candidates))
    errors.extend(edit_errors)
    for index, row, key, value in story_fields(answer):
        if key != "timing":
            continue
        ref = references.get(row["ref"].strip().lstrip("$"))
        if (snapshot.get("mode") != "scope-proposal" or row["request"] not in snapshot.get("requests", {})
                or graph.nodes.get(ref, {}).get("kind") != "promise"):
            errors.append(f"answer.story_edits[{index}]: Use timing with an existing promise "
                          "and its exact owner request ID.")
        elif any(e["op"] == "retire" and e["id"] == ref for e in edits):
            errors.append(f"answer.story_edits[{index}]: Choose one timing change or remove the promise, "
                          "never both.")
    for row in answer.get("beads", ()):
        for edge in row["after"]:
            if edge["kind"] == "contract" and not edge["contract"].strip():
                errors.append(f"answer.beads: {edge['id']} -> {row['id']} requires a contract line, got blank. "
                              "Supply the fields, key and uniqueness scope. Use ordering only for sequence alone.")
    if merges:
        moved = [(merges.get(a, a), merges.get(b, b)) for a, b in graph.links if a in merges or b in merges]
        edits = [*(dict(op="link", source=a, target=b) for a, b in moved), *edits,
                 *(dict(op="retire", id=ref) for ref in merges)]
    owner_answer = snapshot["owner_answer"]
    offered = {question[key].strip() for question in answer.get("questions", ())
               for key in ("recommended_id", "alternative_id") if question.get(key)}
    attached = {references.get(row["ref"].strip().lstrip("$")) for row in answer.get("option_retire", ())
                if row["option_id"].strip() in offered}
    edits = [edit for edit in edits if edit["op"] != "retire" or edit["id"] not in attached]
    retired = {edit["id"] for edit in edits if edit["op"] == "retire" and edit["id"] in snapshot["agreed"]
               and graph.nodes[edit["id"]]["kind"] in {"story", "promise"}}
    if retired and not owner_answer and snapshot.get("mode") != "scope-proposal":
        names = ", ".join(label for label, ref in references.items() if ref in retired)
        raise Mismatch("retire", f"Keep the agreed behavior at {names}. Ask the owner to choose between keeping it and changing it.")
    if edits:
        graph, names = apply(edits, owner_answer) if apply else edited(graph, {"edits": edits})
        references = references | {name.lstrip("$"): ref for name, ref in names.items()} | merges
    if owner := answer.get("owner_person", "").strip().lstrip("$"):
        node = graph.nodes.get(references.get(owner), {})
        if node.get("kind") != "person" or not node.get("name"):
            errors.append("answer.owner_person: Use the named owner's person ID, or leave owner_person empty.")
    groups = review_options.offer(graph, answer, references, errors) if "findings" in answer else []
    order = resolve(answer.get("build_order", ()), references)
    if inherited:
        start = snapshot.get("start", 1)
        waves = place(graph, order or snapshot.get("order", []), start, before)
        scheduled = placements(graph, {"build_order": waves}, start)
        for path, row, value in inherited:
            label = row["ref"].strip().lstrip("$")
            ref = references.get(label, label)
            if value != scheduled.get(ref):
                errors.append(f"{path}: {label!r} is a promise. Set wave {value} on its "
                              "feature or link the promise to a feature in that wave.")
            else:
                row["wave"] = 0
    return references, groups, order, errors


def people_merges(graph, answer, references):
    rows = answer.get("merge_people", [])
    if not rows:
        return {}, []

    def resolve(label):
        key = label.strip().lstrip("$")
        return references.get(key, key)

    people = {ref for ref, node in graph.nodes.items() if node["kind"] == "person"}
    retiring = {resolve(label) for label in answer.get("retire", [])}
    sources = {resolve(row["source"]) for row in rows}
    merges, errors = {}, []
    for row in rows:
        source, target = resolve(row["source"]), resolve(row["target"])
        if (source not in people or target not in people
                or source in retiring or target in sources | retiring or source in merges):
            errors.append(f"answer.merge_people: Merge {row['source']!r} into {row['target']!r}: "
                          "use two distinct existing people, one merge per source and a final surviving target.")
        else:
            merges[source] = target
    return merges, errors


def planning_reply(draft, schema):
    reply = typed_reply(draft, schema)
    answer = reply["answer"]
    if isinstance(answer, dict) and isinstance(answer.get("screens"), list):
        fields = schema["properties"]["answer"]["properties"]
        if "drawings" in fields["screens"]["items"]["properties"]:
            for row in answer["screens"]:
                if not isinstance(row, dict):
                    continue
                row.setdefault("width", 1440)
                row.setdefault("height", 900)
                if "html" in row and "drawings" not in row and isinstance(answer.get("mockups"), list):
                    html = row.pop("html")
                    # Keep a shared draft available to direction repair even if its palette list is absent.
                    looks = answer["mockups"] or [{"id": "main"}]
                    row["drawings"] = [{"look": m.get("id"), "html": html}
                                       for m in looks if isinstance(m, dict)]
    if isinstance(answer, dict) and "build_action" in answer:
        answer["build_action"] = answer["build_action"] or "build"
    if isinstance(answer, dict) and "lock_intent" in answer:
        answer["lock_intent"] = answer["lock_intent"] or "unchanged"
        if isinstance(answer.get("step_coverage"), list):
            for row in answer["step_coverage"]:
                if isinstance(row, dict):
                    row.setdefault("decision", "")
        if isinstance(answer.get("named"), list):
            answer["named"] = [{"source": "", **row} if isinstance(row, dict) else row for row in answer["named"]]
        moves = answer["turn"]
        if isinstance(moves, list) and all(isinstance(m, dict) for m in moves):
            fields = schema["properties"]["answer"]["properties"]
            answer["turn"] = []
            for move in moves:
                if move.get("kind") == "answer":
                    continue  # Answers belong to named owner questions only.
                target = "challenges" if move.get("kind") == "challenge" else "turn"
                keys = fields[target]["items"]["properties"]
                if isinstance(answer[target], list):
                    answer[target].append({k: move[k] for k in keys if k in move})
    if isinstance(answer, dict) and "pick" in answer and answer["pick"] is None:
        answer["pick"] = {"id": "", "reason": ""}
    return declared_fields(reply, schema)


def check(draft, question):
    schema = question["schema"]
    reply = planning_reply(draft, schema)
    if errors := validation_errors(reply, schema, "draft"):
        return errors
    if not (snapshot := question.get("renderContext", {}).get("answerCheck")):
        return ["Use the question.json from the planner call that asked for this draft."]
    answer = reply["answer"]
    references, _, _, issues = validate(answer, snapshot)
    if "build_order" in answer:
        previous = snapshot.get("plan", {})
        if snapshot.get("mode") == "scope-proposal" and answer["build_order"]:
            previous = {}  # A revised remaining order has a complete live access list.
        plan_access(previous, answer, references, issues)
    align = snapshot.get("align", {})
    if answer.get("topics") and not (answer["reopenUnderstanding"].strip()
                                     and (align.get("newChoices") or align.get("newDirection"))):
        ideas = align_expansion.known_ideas(align)
        rows = align_expansion.proposals(answer, align, references, snapshot["nodes"])
        ideas.update({row["id"]: row["id"] for row in rows if row["id"]})
        issues.extend(align_expansion.feedback(align_expansion.coverage(answer["topics"], ideas)))
    return issues


def local_instruction(folder):
    """Bind the provider-shell checker to this installation and recorded question."""
    script = folder.resolve() / "check-answer.py"
    source = Path(__file__).resolve().parents[3]
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(source)!r})\n"
        "from seldon.lead2.planning.planner_check import main\n"
        "raise SystemExit(main(sys.argv[1], Path(__file__).with_name('question.json')))\n",
        encoding="utf-8",
    )
    argv = [Path(sys.executable).as_posix(), "-I", "-B", script.as_posix()]
    shell = shlex.join(argv)
    if os.name == "nt":
        powershell = "& " + " ".join("'" + part.replace("'", "''") + "'" for part in argv)
        return (f"To check a draft in PowerShell, run {powershell} DRAFT_FILE. "
                f"In Bash, run {shell} DRAFT_FILE. Substitute the draft's path.")
    return f"To check a draft, run {shell} DRAFT_FILE. Substitute the draft's path."


def main(file, question_file):
    draft, question, syntax = None, {}, None
    try:
        draft = decode(Path(file).read_text(encoding="utf-8-sig"))
        question = json.loads(Path(question_file).read_text(encoding="utf-8-sig"))
        issues = check(draft, question)
        if issues:
            reply = planning_reply(draft, question["schema"])
            draft = reply if issues[0].startswith("draft.") else reply["answer"]
    except (OSError, ValueError, TypeError, KeyError) as error:
        issues = [f"Could not check the draft. {error}"]
        if isinstance(error, json.JSONDecodeError):
            syntax = error
    print(coaching.message(question, draft, issues, syntax=syntax) if issues else
          "The draft passes the schema and plan ID checks.")
    return int(bool(issues))
