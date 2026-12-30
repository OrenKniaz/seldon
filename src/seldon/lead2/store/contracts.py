"""C4/I3: compact provider answers compiled into strict spec edits."""

import re

from seldon.shared.schema import REFS, TEXT, array, choice, obj

NODE_BODIES = {
    "dream": obj(words=TEXT),
    "person": obj(role=TEXT),
    "story": obj(story=TEXT),
    "promise": obj(action=TEXT, result=TEXT, not_met_if=TEXT),
    "design": obj(decision=TEXT, reason=TEXT, words=TEXT),
    "interface": obj(contract=TEXT),
    "check": obj(action=TEXT, expected=TEXT),
    "walk": obj(scenario=TEXT, interruption=TEXT),
}
LINK_ROWS = array(obj(source=TEXT, targets=REFS))
EDIT_LABELS = {"story": "title", "promise": "title", "walk": "title", "person": "name"}
TITLED = EDIT_LABELS | {"design": "title", "check": "title"}
TITLE = {"type": "string"}
PRIORITY = choice("must", "should", "nice")
YES_NO = {"type": "boolean"}
WAVE = {"type": "integer", "minimum": 1}
TIMING = {"hold": "On hold, waiting for your go-ahead", "later": "Not in this release",
          "resume": "Back in active delivery"}
STORY_EDIT = obj(request=TITLE, ref=TITLE, priority=choice("", *PRIORITY["enum"]),
                 wave={"type": "integer", "minimum": 0}, story=TITLE, acceptance=REFS,
                 action=TITLE, result=TITLE, not_met_if=TITLE, decision=TITLE, remove=YES_NO, defer=TITLE)
EMPTY_EDIT = dict.fromkeys(STORY_EDIT["properties"], "") | dict(wave=0, acceptance=[], remove=False)
SPEC_EDITS = {
    **{kind: array(obj(ref=TEXT, **body["properties"], **({EDIT_LABELS[kind]: TITLE} if kind in EDIT_LABELS else {})))
       for kind, body in NODE_BODIES.items() if kind != "dream"},
    "retire": REFS, "link": LINK_ROWS, "unlink": LINK_ROWS, "replaces": LINK_ROWS,
}
CITED = ("promise", "check", "walk")
REF_GUIDE = ("ref = an existing ID to revise or a short local label for a new node. "
             "Leave it empty to mint an ID. Put commit:path citations in evidence, never in ref.")
for kind in CITED:
    fields = SPEC_EDITS[kind]["items"]["properties"]
    fields.update(ref={**TITLE, "description": REF_GUIDE}, evidence=TITLE)
    if kind == "check":
        fields["owner_try"] = TITLE
    SPEC_EDITS[kind] = array(obj(**fields))

SPEC_EDITS["story"] = array(obj(**SPEC_EDITS["story"]["items"]["properties"], surface=TITLE))
SPEC_STORY = array(obj(**SPEC_EDITS["story"]["items"]["properties"],
                       core_job_why=TEXT, core_job=YES_NO, nice_why=TITLE, nice=YES_NO))
OPTION_FIELDS = {
    f"option_{kind}": array(obj(question_id=TEXT, option_id=TEXT, **(
        {"ref": TEXT} if kind == "retire" else field["items"]["properties"])))
    for kind, field in SPEC_EDITS.items()
}

NODE = {"anyOf": [
    obj(kind=choice(kind), **body["properties"]) for kind, body in NODE_BODIES.items()
]}
for kind, contract in zip(NODE_BODIES, NODE["anyOf"], strict=True):
    if kind in CITED:
        contract["properties"]["evidence"] = TITLE  # Optional provenance, never proof of a passing check.
    if kind in TITLED:
        contract["properties"][TITLED[kind]] = TITLE
    if kind == "story":
        contract["properties"].update(priority=PRIORITY, wave=WAVE, planner_priority=PRIORITY, priority_reason=TITLE, surface=TITLE)
    if kind == "promise":
        contract["properties"]["timing"] = choice("hold", "later")
    if kind == "check":
        contract["properties"]["owner_try"] = TITLE
    if kind == "design":
        contract["properties"]["owner_choice"] = YES_NO

BATCH_SCHEMA = obj(
    revision={"type": "integer", "minimum": 0},
    reason=TEXT,
    mode=choice("substantive", "wording-only", "scope-proposal"),
    edits=array({"anyOf": [
        obj(op=choice("add"), name={"anyOf": [TEXT, {"type": "null"}]}, node=NODE),
        obj(op=choice("amend"), id=TEXT, node=NODE),
        obj(op=choice("retire"), id=TEXT),
        obj(op=choice("link", "unlink", "replace"), source=TEXT, target=TEXT),
    ]}, 1),
)
"""References are stable IDs or batch-local $names. Amend supplies the full node of the same kind."""

def bind_edit_references(fields, nodes, references):
    """Bind fields whose references must already exist when the planner is called."""
    editable = [label for label, ref in references.items()
                if nodes[ref]["kind"] != "dream" and "owner_choice" not in nodes[ref]]
    promises = [label for label, ref in references.items() if nodes[ref]["kind"] == "promise"]
    fields = dict(fields)
    for field, key, labels in (("retire", None, editable), ("option_retire", "ref", editable),
                               ("replaces", "source", promises), ("option_replaces", "source", promises)):
        if field not in fields:
            continue
        if not labels:
            fields[field] = {**array({"type": "null"}), "maxItems": 0}
            continue
        ref = choice(*labels)
        fields[field] = array(obj(**{**fields[field]["items"]["properties"], key: ref}) if key else ref)
    return fields


def _reference(value):
    return value.strip().lstrip("$") if isinstance(value, str) else value


def cited_row(row):
    """A Git object and path cite a source. They cannot identify an edit."""
    ref = row.get("ref", "")
    if (isinstance(row.get("evidence", ""), str) and isinstance(ref, str)
            and re.fullmatch(r"[0-9a-fA-F]{7,64}:[^\n]+", ref.strip())):
        return {**row, "ref": "", "evidence": "; ".join(dict.fromkeys(filter(None, [row.get("evidence"), ref])))}
    return row


def _merge_rows(rows):
    """Join fragments before required-field validation. Keep conflicts addressable for correction."""
    result, by_name = [], {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("ref"), str):
            result.append(row)
            continue
        name = _reference(row["ref"])
        row = {**row, "ref": name}
        if not name and row in result:
            continue
        previous = name and by_name.get(name)
        if previous and all(row[k] == previous[k] for k in row.keys() & previous.keys()):
            previous.update(row)
        else:
            result.append(row)
            by_name[name] = row
    return result


def typed_reply(body, schema):
    answer = body.get("answer", body) if isinstance(body, dict) else body
    if isinstance(answer, dict):
        fields = schema["properties"]["answer"]["properties"]
        answer = {key: answer.get(key, []) if field.get("type") == "array" else answer.get(key)
                  for key, field in fields.items()}
        if "correction_note" in fields and isinstance(answer.get("changes"), list):
            # An inserted or amended row has the same defaults as the original draft.
            operations = fields["changes"]["items"]["anyOf"]
            items = {op["properties"]["field"]["enum"][0]: op["properties"]["value"]["anyOf"][0]
                     for op in operations}
            for change in answer["changes"]:
                if isinstance(change, dict) and isinstance(value := change.get("value"), dict):
                    field = change.get("field")
                    if isinstance(field, str) and field in items:
                        schema = obj(answer=obj(**{field: array(items[field])}))
                        change["value"] = typed_reply({field: [value]}, schema)["answer"][field][0]
        for kind in (*CITED, *("option_" + k for k in CITED)):
            if isinstance(answer.get(kind), list) and "evidence" in fields[kind]["items"]["properties"]:
                answer[kind] = [cited_row({"ref": "", "evidence": "", **row}) if isinstance(row, dict) else row
                                for row in answer[kind]]
        for kind in NODE_BODIES:
            if isinstance(answer.get(kind), list):
                answer[kind] = _merge_rows(answer[kind])
        if isinstance(answer.get("story_edits"), list):
            for row in answer["story_edits"]:
                if isinstance(row, dict):
                    if "timing" in fields["story_edits"]["items"]["properties"]:
                        row.setdefault("timing", "")
                    for key, default in EMPTY_EDIT.items():
                        row.setdefault(key, default)
                    if isinstance(row["priority"], str):
                        row["priority"] = row["priority"].strip().lower()
        if "findings" in fields and isinstance(answer["questions"], list):
            # An unqualified option reference is usable only when one question owns it.
            owners = {}
            for question in answer["questions"]:
                if isinstance(question, dict):
                    for key in ("recommended_id", "alternative_id"):
                        owners.setdefault(str(question.get(key)), []).append(question.get("id"))
            for field in OPTION_FIELDS:
                if isinstance(answer[field], list):
                    for row in answer[field]:
                        if isinstance(row, dict) and "question_id" not in row:
                            matches = owners.get(str(row.get("option_id")), [])
                            if len(matches) == 1:
                                row["question_id"] = matches[0]
        if isinstance(answer.get("retire"), list):
            refs = [_reference(value) for value in answer["retire"]]
            if all(isinstance(ref, str) for ref in refs):
                answer["retire"] = list(dict.fromkeys(refs))
        for field, key in (("option_retire", "ref"), ("replaces", "source"), ("option_replaces", "source")):
            if isinstance(answer.get(field), list):
                answer[field] = [{**row, key: _reference(row[key])} if isinstance(row, dict) and key in row else row
                                 for row in answer[field]]
        for row in answer.get("story", []) if isinstance(answer.get("story"), list) else ():
            if isinstance(row, dict) and row.get("core_job") is True:
                row.update(nice=False, nice_why="")
        for key in ("unresolved_issue", "finding_id", "idea_headline", "owner_person", "owner_answer",
                    "screen_css", "reopenUnderstanding"):
            if key in fields and answer[key] is None:
                answer[key] = ""
        if "topics" in fields and isinstance(answer.get("ideas"), list):
            answer["ideas"] = [{"id": "", **row} if isinstance(row, dict) else row for row in answer["ideas"]]
        if isinstance(answer.get("map"), dict) and isinstance(answer["map"].get("gaps"), list):
            answer["map"] = {**answer["map"], "gaps": [
                {"sameAs": "", **row} if isinstance(row, dict) else row for row in answer["map"]["gaps"]]}
        if "matched_answers" in fields and isinstance(answer.get("questions"), list):
            answer["questions"] = [{"id": "", **row} if isinstance(row, dict) else row
                                   for row in answer["questions"]]
        for key in ("same_as_previous", "owner_staged"):
            if key in fields and answer[key] is None:
                answer[key] = False
        if isinstance(answer.get("access"), list):
            answer["access"] = [
                {"id": "", "stand_in": "", "promises": [], "owner_line": "", **row}
                if isinstance(row, dict) else row
                for row in answer["access"]
            ]
        if isinstance(answer.get("beads"), list):
            answer["beads"] = [{"area": "", "after": [], "outcomes": [], "contracts": [], **row}
                               if isinstance(row, dict) else row for row in answer["beads"]]
            for row in answer["beads"]:
                if isinstance(row, dict) and isinstance(row["after"], list):
                    row["after"] = [dict(id=edge, kind="ordering", contract="") if isinstance(edge, str)
                                    else {"contract": "", **edge} if isinstance(edge, dict) else edge
                                    for edge in row["after"]]
        if isinstance(answer.get("build_order"), list):
            answer["build_order"] = [
                {"after": [], "access": [], "demo": "", "recommend_demo": False, **row}
                if isinstance(row, dict) else row
                for row in answer["build_order"]
            ]
        optional = {"story": "surface", "option_story": "surface", "check": "owner_try",
                    "option_check": "owner_try", "stack": "title"}
        titles = TITLED | {f"option_{k}": v for k, v in TITLED.items()}
        for kind, key in [*titles.items(), *optional.items()]:
            if (isinstance(answer.get(kind), list)
                    and key in fields.get(kind, {}).get("items", {}).get("properties", {})):
                answer[kind] = [
                    {**row, key: row[key] if isinstance(row.get(key), str) else ""}
                    if isinstance(row, dict) else row for row in answer[kind]
                ]
    return {"answer": answer}


def story_fields(answer):
    for index, row in enumerate(answer.get("story_edits", ())):
        for key, value in row.items():
            if value and key not in {"request", "ref"}:
                for item in value if key == "acceptance" else [value]:
                    yield index, row, key, item


def _bind_typed_fields(answer, aliases, resolve):
    """Keep references in delivery, evidence and note effects on the renamed declaration."""
    def typed(label, kind):
        return aliases.get((resolve(label), kind), label)

    for row in answer.get("story_edits", ()):
        row["acceptance"] = [typed(v, "promise") for v in row.get("acceptance", ())]
        if row.get("acceptance") or any(row.get(k) for k in ("priority", "story", "wave")):
            row["ref"] = typed(row["ref"], "story")
        elif any(row.get(k) for k in NODE_BODIES["promise"]["properties"]):
            row["ref"] = typed(row["ref"], "promise")
    for field, key, kind in (("access", "promises", "promise"), ("screens", "stories", "story"),
                             ("build_order", "stories", "story"), ("build_order", "after", "story")):
        for row in answer.get(field, ()):
            row[key] = [typed(v, kind) for v in row.get(key, ())]
    for field in ("story_effort", "delivery_prices", "owner_first"):
        for row in answer.get(field, ()):
            row["story"] = typed(row["story"], "story")
    for row in answer.get("investigations", ()):
        row["ref"] = typed(row["ref"], "promise")
    if answer.get("owner_person"):
        answer["owner_person"] = typed(answer["owner_person"], "person")


def _pointers(answer):
    """Only an actual use makes a reused local name ambiguous."""
    yield from answer.get("retire", ())
    for op in ("link", "unlink", "replaces"):
        for row in answer.get(op, ()):
            yield row["source"]
            yield from row["targets"]
    for row in answer.get("story_edits", ()):
        yield row["ref"]
        yield from row["acceptance"]
    for row in answer.get("access", ()):
        yield from row["promises"]
    for row in answer.get("investigations", ()):
        yield row["ref"]


def normalise_edits(graph, answer, references, *, prefix="", steps=(), inherited=None):
    """Resolve shown references and identify edits that cannot be applied."""
    from .graph import CONTEXT, LINEAGE, PROOF

    aliases = {}
    reserved = {_reference(row["ref"]) for k in NODE_BODIES for row in answer.get(k, ())}

    def local(name):
        while name in reserved or name in references or name in graph.nodes:
            name += "-"
        reserved.add(name)
        return "$" + prefix + name

    def resolve(label, kind=None):
        name = _reference(label)
        ref = references.get(name, name if name in graph.nodes else "$" + prefix + name) if name else "$"
        return aliases.get((ref, kind), ref)

    def promise_conflict(path, label, field, first, second):
        return (f"{path}: Conflicting promise {_reference(label)!r} values for {field}: "
                f"{first!r} and {second!r}. Reconcile both requirements and use the same value "
                "in every row for this promise, keeping each request ID.")

    kinds = {ref: node["kind"] for ref, node in graph.nodes.items()}
    fixed = {ref for ref, node in graph.nodes.items() if node["kind"] == "dream" or "owner_choice" in node}
    edits, changed, errors = [], {}, []
    for kind, fields in NODE_BODIES.items():
        for number, row in enumerate(answer.get(kind, ()), 1):
            if kind in CITED:
                row = cited_row(row)
            ref = resolve(row["ref"], kind)
            if ref == "$" or kinds.get(ref, kind) != kind:
                # Empty names are independent. Foreign handles keep a typed alias for their links.
                name = local(f"{kind}-{number if ref == '$' else ref.lstrip('$')}")
                if ref != "$":
                    aliases[ref, kind] = name
                ref = name
            if ref in fixed and kinds[ref] == kind and all(
                    row.get(k) == graph.nodes[ref].get(k) for k in fields["properties"]):
                continue
            if ref in fixed:
                errors.append(f"answer.{kind}[{number - 1}]: {kind} {row['ref']!r} is locked. Propose a separate change.")
                continue
            node = {"kind": kind, **{key: row[key] for key in fields["properties"]}}
            if kind == "check" and (step := " ".join(row.get("owner_try", "").split())):
                node["owner_try"] = step
            if kind in CITED and (citation := row.get("evidence") or graph.nodes.get(ref, {}).get("evidence")):
                node["evidence"] = citation
            if kind == "promise" and ref in graph.nodes and graph.nodes[ref].get("timing"):
                node["timing"] = graph.nodes[ref]["timing"]
            if kind == "story":
                node = {"priority": "must", **graph.nodes.get(ref, {}), **node}
                if row.get("surface"):
                    node["surface"] = row["surface"]
                if "core_job" in row and ref not in graph.nodes:
                    node["priority"] = "must" if row["core_job"] else "nice" if row["nice"] else "should"
                    reason = row["nice_why"] if node["priority"] == "nice" else row["core_job_why"]
                    node["priority_reason"] = " ".join(reason.split())
            if (key := TITLED.get(kind)) and (value := row.get(key, "").strip() or graph.nodes.get(ref, {}).get(key)):
                node[key] = value
            if ref in changed:
                conflicts = [key for key in node if key in changed[ref] and node[key] != changed[ref][key]]
                if not conflicts:
                    changed[ref].update(node)
                    continue
                if (kind in CITED and ref.startswith("$") and ref not in aliases.values()
                        and all(resolve(label, kind) != ref for label in _pointers(answer))):
                    ref = local(f"{kind}-{number}")
                elif kind == "promise":
                    return [], [promise_conflict(f"answer.promise[{number - 1}]", row["ref"], key,
                                                 changed[ref][key], node[key]) for key in conflicts]
                else:
                    errors.append(f"answer.{kind}[{number - 1}]: Conflicting {kind} {row['ref']!r} "
                                  f"values for {', '.join(conflicts)}. Keep one value or give distinct nodes separate IDs.")
                    continue
            changed[ref] = node
            edits.append(dict(op="amend", id=ref, node=node) if ref in graph.nodes else
                         dict(op="add", name=ref, node=node))
            kinds[ref] = kind

    if aliases:
        _bind_typed_fields(answer, aliases, resolve)
    # Merge field edits on each node before writing a single complete amendment.
    # Only explicit writes compete. Fields inherited from the saved graph are still editable.
    written = {(ref, key): node[key] for ref, node in changed.items() if node["kind"] == "promise"
               for key in node if key != "timing"}
    # Declare local additions before resolving acceptance links in either direction.
    rows = answer.get("story_edits", ())
    for row in rows:
        ref = resolve(row["ref"])
        if ref in kinds or ref == "$":
            continue
        if row.get("story", "").strip():
            node = dict(kind="story", priority="must")
        elif row.get("action", "").strip() and row.get("result", "").strip():
            node = dict(kind="promise", not_met_if="The expected result is missing.")
        else:
            continue
        kinds[ref] = node["kind"]
        changed[ref] = node
        edits.append(dict(op="add", name=ref, node=node))
    for index, row in enumerate(rows):
        ref = resolve(row["ref"])
        if _reference(row["ref"]) and ref not in kinds:
            errors.append(f"answer.story_edits[{index}]: Unknown ref {row['ref']!r}. Use a shown ID, "
                          "give feature text or supply both action and result.")
    retire = {label: f"answer.retire[{i}]" for i, label in enumerate(answer.get("retire", ()))}
    for index, row, field, value in story_fields(answer):
        path = f"answer.story_edits[{index}]"
        ref = resolve(row["ref"])
        kind = kinds.get(ref)
        if field == "defer" or kind is None and _reference(row["ref"]):
            continue
        if field == "remove":
            retire[row["ref"]] = path
            continue
        if field == "acceptance" and kind == "story" and kinds.get(resolve(value)) == "promise":
            edits.append(dict(op="link", source=ref, target=resolve(value)))
            continue
        node = changed.get(ref, graph.nodes.get(ref, {}))
        if inherited is not None and kind == "promise" and field == "wave":
            inherited.append((path, row, value))
            continue
        if not (kind == "story" and field in {"story", "priority", "wave", "decision"}
                or kind == "promise" and (field == "timing" or field in NODE_BODIES["promise"]["properties"])
                or field == "decision" and node.get("owner_choice") is False):
            errors.append(f"{path}: {row['ref']!r} cannot use {field}={value!r}. "
                          "Use a matching feature, promise or assumption ID.")
            continue
        if kind == "promise":
            previous = written.setdefault((ref, field), value)
            if previous != value:
                return [], [promise_conflict(path, row["ref"], field, previous, value)]
        if ref not in changed:
            node = changed[ref] = node.copy()
            edits.append(dict(op="amend", id=ref, node=node))
        if field == "priority" and node.get(field) != value:
            node.pop("priority_reason", None)
        if field == "decision":
            if kind == "story":
                continue  # Fold the words into the final story after all edits to this ref.
            node.update(owner_choice=True, words=value)
        if field == "timing" and value == "resume":
            node.pop(field, None)
        else:
            node[field] = value
    for row in rows:
        node = changed.get(resolve(row["ref"]), {})
        if node.get("kind") == "story" and (words := row.get("decision")):
            if words != node["story"] and words not in node["story"].splitlines():
                node["story"] += "\n" + words
            row.update(story=node["story"], decision="")
    for label, path in retire.items():
        ref = resolve(label)
        if ref in kinds and ref not in fixed:
            edits.append(dict(op="retire", id=ref))
            del kinds[ref]
        else:
            errors.append(f"{path}: Retire {label!r}: use an existing editable ID.")
    for index, row in enumerate(answer.get("replaces", ())):
        original = resolve(row["source"])
        if graph.nodes.get(original, {}).get("kind") != "promise":
            errors.append(f"answer.replaces[{index}]: Replace {row['source']!r}: use an existing promise ID.")
            continue
        for label in row["targets"]:
            replacement = resolve(label, "promise")
            if kinds.get(replacement) == "promise":
                if original not in kinds:
                    edits.append(dict(op="replace", source=original, target=replacement))
                edits.extend(dict(op="link", source=replacement, target=target)
                             for source, target in graph.links if source == original and target in kinds
                             and graph.kinds((source, target)) in PROOF)
            else:
                errors.append(f"answer.replaces[{index}]: Replacement {label!r}: use a declared promise ID.")
    steps = {resolve(key) for key in steps} - graph.nodes.keys() - kinds.keys()
    steps |= {ref for row in answer.get("placements", ()) if resolve(row["tile"]) in steps
              for label in row["stories"] if kinds.get(ref := resolve(label)) == "story"}
    allowed = LINEAGE | CONTEXT

    def options(ref):
        return [ref, *(v for (original, _), v in aliases.items() if original == ref)]

    story_design = []
    for op in ("unlink", "link"):
        for offset, row in enumerate(answer.get(op, ())):
            for label in row["targets"]:
                source, target = resolve(row["source"]), resolve(label)
                if aliases and op == "link":
                    pairs = {(a, b) for a in options(source) for b in options(target)
                             if (kinds.get(a), kinds.get(b)) in allowed}
                    if not pairs:
                        pairs = {(b, a) for a in options(source) for b in options(target)
                                 if (kinds.get(b), kinds.get(a)) in allowed}
                    if len(pairs) > 1:
                        declared = {(a, b) for a, b in pairs if a in changed and b in changed}
                        pairs = declared or pairs
                    if len(pairs) > 1:
                        errors.append(f"answer.{op}[{offset}]: Ambiguous link {row['source']!r} to {label!r}. Give each kind a distinct ID.")
                        continue
                    if pairs:
                        source, target = pairs.pop()
                pair = kinds.get(source), kinds.get(target)
                if pair in allowed or pair[::-1] in allowed:
                    start, end = (source, target) if pair in allowed else (target, source)
                    edits.append(dict(op=op, source=start, target=end))
                elif set(pair) == {"story", "design"}:
                    story, design = (source, target) if pair[0] == "story" else (target, source)
                    story_design.append((op, offset, story, design))
                elif op == "unlink" and (source, target) in graph.links and (source not in kinds or target not in kinds):
                    errors.append(f"answer.{op}[{offset}]: Unlink {row['source']!r} from {label!r}: retiring the node already removes this link.")
                elif pair[0] is None and pair[1] is not None and source not in graph.nodes:
                    continue  # A source outside the plan (a message or document) pointing at a plan node is provenance.
                elif op == "link" and target in steps and (source in steps or pair[0] == "dream"):
                    continue  # Development order already lives in build_work.
                elif source != target or source not in kinds:
                    errors.append(f"answer.{op}[{offset}]: The plan can't {op} {row['source']!r} "
                                  f"and {label!r}. Choose two compatible items or remove this edit.")
    if story_design:
        links = set(graph.links)
        for edit in edits:
            if edit["op"] in {"link", "unlink"}:
                edge = (edit["source"], edit["target"])
                (links.add if edit["op"] == "link" else links.discard)(edge)
        for op, offset, story, design in story_design:
            promises = sorted(b for a, b in links if a == story and kinds.get(b) == "promise")
            if not promises:
                errors.append(f"answer.{op}[{offset}]: {op} {story!r} and {design!r}: "
                              "link the design to a promise for this feature.")
            edits.extend(dict(op=op, source=promise, target=design) for promise in promises)
    return edits, errors
