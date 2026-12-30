"""C8/C20/C29: one immutable request and its preceding reply, shared by all A readers."""

from seldon.lead2.store import SpecStore
from seldon.lead2.common.views import scope_text
from . import align_expansion, align_questions, dream_map, map_view, revisions, skeleton


def settled(current):
    return [*([current["ambition"]] if current.get("lockedBy") else []), *current.get("settled", []),
            *(align_questions.display(row) for _, row in align_questions.decisions(current).values())]


def attention(current):
    people = {r["id"] for r in current["map"]["roles"]} - set(current["missingWalks"])
    topics = {r["id"] for r in current.get("topics", [])}
    lines = ["Missing walk · " + r["label"] for r in current["map"]["roles"] if r["id"] not in people]
    for row in current.get("named", []):
        covered = row["person"] in people if row["kind"] == "user" else row["id"] in topics
        if "features" not in row and row["kind"] in {"user", "topic"} and not covered and not row["reason"]:
            lines.append(f"Uncovered {row['kind']} · {row['quote']}")
    return lines


def proposal(current, stage):
    if stage == "expand" or stage == "understand" and current.get("revised"):
        return "\n".join([current["ambition"], scope_text(current), *current.get("thin", [])])

    sections = [f"### Product ambition\n{current['ambition']}", scope_text(current)]
    mapped = current["map"]
    for surface in dream_map.journeys(mapped):
        if surface["label"]:
            sections.append(f"### {surface['label']}\n{surface['outcome']}")
        for role in surface["roles"]:
            steps = "\n".join(f"{i}. {step}" for i, step in enumerate(role["steps"], 1))
            if steps:
                sections.append(f"#### {role['label']}\n{steps}")
    for heading, rows in (
        ("Development work", current.get("build_work", [])),
        ("Outside this tranche", [row["label"] for row in current["map"]["outOfScope"]]),
        ("Named by you", [row["quote"] for row in current.get("named", [])]),
        ("Settled choices", settled(current)),
        ("Walks to complete", [row["label"] for row in mapped["roles"]
                              if row["id"] in current.get("missingWalks", [])]),
        ("Expansion decisions", [row["story"] for row in current.get("ideas", [])
                                 if row["status"] == "accepted"]),
        ("Quality bar", current.get("quality", [])),
        ("Still thin", current.get("thin", [])),
    ):
        if rows:
            sections.append(f"### {heading}\n" + "\n".join(f"- {row}" for row in rows))
    return "\n\n".join(sections)


def approval_label(items):
    return "Yes, with these open" if items else "Yes, that’s it"


def owner_items(current):
    yield from open_items(current).values()
    yield from current.get("openDecisions", [])
    yield from current.get("ownerAlerts", [])
    yield from current.get("unboundConcerns", [])
    if (effect := current.get("noteEffect")) and effect["effect"] in {"uncertain", "defer"}:
        yield effect["why"]
    for row in current.get("named", []):
        if row.get("features") == [] and not row.get("deferred"):
            yield map_view.missing_item(row)
    for idea in current.get("ideas", []):
        if idea["status"] == "editing":
            yield f"Still to change · {idea['title']} — {idea['direction']}"


def review(current):
    readiness = current.get("readiness")
    issues = current["issues"]
    blockers = [g["id"] for g in issues if g.get("material")]
    if readiness and not readiness["ready"]:
        blockers.append("readiness")
    if not readiness and any(not (g.get("assumed") or g.get("carriedBy")) for g in issues):
        blockers.append("readiness")
    if any(i["status"] == "editing" for i in current.get("ideas", [])):
        blockers.append("editing")
    deferred = [g["question"] + " — " + g["why"] for g in current.get("laterQuestions", [])]
    unresolved = list(current.get("openDecisions", []))
    for parked, item in [*align_expansion.outstanding(current), *map_view.deferrals(current)]:
        (deferred if parked else unresolved).append(item)
    current.update(blockers=blockers, deferred=deferred, unresolved=unresolved,
                   thin=current.get("plannerRisks", []))


def passage(current, answer, ideas, refs, prior_ids):
    moves = []
    known = {row["id"] for row in current["issues"] + current["map"]["tiles"] + current.get("ideas", [])}
    known.update("gap:" + gap["id"] for gap in current["map"]["gaps"])
    steps = {row["id"]: row for row in current["named"] if row["kind"] == "step"}
    challenged = current.setdefault("challenges", [])
    decisions = {row["group"]: key for key, (_, row) in align_questions.decisions(current).items()}
    concerns = {f"concern-{i + 1}": i for i in range(len(challenged))}
    concerns.update((decisions[k], i) for i, row in enumerate(challenged) for k in row["focus"]
                    if k in decisions)
    latest = not current.get("previous") or bool(current.get("newDirection"))
    for row in [*answer["turn"], *(dict(c, kind="challenge") for c in answer["challenges"])]:
        targets = [k for key in row["focus"] if (k := key.strip().lstrip("$"))]
        focus = [k if k in known else ideas.get(k, refs.get(k)) for k in targets]
        focus = [k for k in focus if k in known or k in refs.values()]
        if row["kind"] == "reflect":
            reflected = steps.keys() & set(targets)
            if not latest or (reflected and reflected <= prior_ids):
                continue
            for key in reflected:
                if focus:
                    steps[key]["targets"] = focus
        if row["kind"] == "challenge":
            prior = next((concerns[k] for target in targets
                          if (k := decisions.get(target, target)) in concerns), None)
            if prior is None:
                if row in challenged:
                    continue
                challenged.append(row)
            elif f"concern-{prior + 1}" in answer["new_evidence"]:
                challenged[prior] = {**row, "focus": challenged[prior]["focus"]}
            else:
                continue
        moves.append({**row, "focus": focus})
    for row in current["named"]:
        if row["kind"] == "question" and row.get("source") == current.get("trigger", "brief"):
            response = row["reason"].strip()
            if not response:
                response = "Still unanswered · " + row["quote"]
                current["readiness"] = {"ready": False, "why": response}
            moves.append(dict(kind="answer", text=response, focus=[]))
    return sorted(moves, key=lambda move: move["kind"] != "answer")


def open_items(current):
    result = {}
    for row in align_questions.open_groups(current):
        text = row["question"]
        if row.get("assumed"):
            text += f" · {row['options'][0]['label']} (assumed — change anytime)"
        else:
            text = "Still open · " + text
        result[row["id"]] = text + (" — " + row["why"] if row.get("why") else "")
    return result


def progress(current, stage, reason, attention):
    lines = [m["text"] for m in current["moves"] if m["kind"] == "answer"]
    lines.extend([*current.get("changes", []), reason, *attention])
    if stage in {"expand", "lock"}:
        lines.extend(owner_items(current) if stage == "lock" else open_items(current).values())
        if attention:
            lines.append("Revisit these open items before Lock.")
        optional = sum(r["status"] == "proposed" for r in current["ideas"])
        if optional:
            lines.append(f"Optional ideas can wait ({optional} remaining). Only additions you choose enter scope.")
    return "\n".join(lines)


def read(store, request, *, plan=None, revision=None, offer=None):
    """Read within this run. Only the approved offer can be overlaid with a selected plan frame."""
    item = offer or store.read(request)
    subject, ask = item["subject"], item["ask"]
    current = store.read(subject["alignment"])
    spec = SpecStore(store, readonly=True)
    displayed = subject["lead2_revision"]
    previous, old_nodes = {}, {}
    if earlier := current.get("previous"):
        prior = store.read(earlier)["subject"]
        if "alignment" in prior:
            previous = store.read(prior["alignment"])
            old_nodes = spec.snapshot(prior["lead2_revision"]).graph.nodes
    pin = spec.pins().get("A")
    approval = spec.decision("A", pin) if pin else None
    locked = bool(approval and store.read(approval)["request"] == request)
    if locked:
        current = next((row for _, _, row in reversed(store.records("lead2_alignment"))
                        if row.get("lockedBy") == request), current)
    if not locked or not plan:
        plan, revision = None, pin if locked else displayed
    nodes = spec.snapshot(revision or displayed).graph.nodes
    view = map_view.project(current, nodes, previous, old_nodes, store.read(plan) if plan else {})
    first = not previous and subject["alignStage"] == "understand"
    if first:
        # Keep the named steps for expansion. A reflection is the planner's prose, not another request.
        view["unplaced"] = [r for r in view["unplaced"] if r.get("stories") or r.get("idea")]
    view["tree"] = skeleton.breakdown(view, current.get("moves", []))
    raw = current.get("trigger")
    reply = store.read(raw) if raw else {}
    owner = dict(receipt=raw, words=reply.get("ownerWords", ""), picks=reply.get("picks", []),
                 replyId=reply.get("replyId")) if raw else dict(words=store.read(store.cursor().kickoff)["words"], picks=[])
    groups = [g["id"] for g in ask["groups"] if g["id"] not in {"size", "round"}]
    old = {g["issueId"] for g in previous.get("issues", [])}
    carried = {g["id"] for g in current["issues"] if g["issueId"] in old}
    carried.update(i["id"] for i in previous.get("ideas", []) if i in current.get("ideas", []))
    fresh = [key for key in groups if key not in carried]
    groups = fresh + [key for key in groups if key in carried]
    shown = min(3, len(fresh))
    agreed = [*settled(current), *(i["title"] + " · " + i["status"] for i in current.get("ideas", [])
                                   if i["status"] in {"accepted", "rejected"})]
    later = [f"{i['title']} · {i['story']} · {i['cost']}" for i in current.get("ideas", [])
             if i["status"] in {"later", "passed"}]
    superseded = {r.get("supersedes") for r in current.get("choices", {}).values()}
    decisions = [{**row, "id": key, "status": "superseded" if key in superseded else "answered"}
                 for key, row in current.get("choices", {}).items()]
    risks = [*current.get("thin", []), *current.get("unresolved", [])]
    reason = current["reason"]
    if rows := ask.get("changes", {}).get(revisions.HEADING):
        lines = [r["title"] + (f", because {r['summary']}" if r["summary"] != reason else "") for r in rows]
        reason = "\n".join([revisions.HEADING + ":", *lines, reason])
    turn = dict(request=request, alignment=subject["alignment"], revision=displayed, stage=subject["alignStage"],
                previous=current.get("previous"), owner=owner, locked=locked, moves=current.get("moves", []),
                pin=pin if locked else None, changes=current.get("changes", []), decisions=decisions,
                noteEffect=current.get("noteEffect"), reason=reason, quality=current.get("quality", []),
                readiness=current.get("readiness"), risks=[*risks, *current.get("deferred", [])],
                issues=current["issues"], required=current.get("blockers", []),
                ownerItems=list(owner_items(current)),
                ambition=current["ambition"], inScope=current["inScope"], uses=current.get("uses", []), settled=settled(current),
                size=dict(value=current["size"], reason=current["sizeReason"], chosen=current.get("sizeChosen", False)),
                round=current.get("round", 1), agreed=agreed, deferred=[*current.get("deferred", []), *later],
                open=[*open_items(current).values(), *risks],
                later=later,
                visible=groups[:shown], remaining=groups[shown:])
    if first:
        turn["unlinked"] = sum(bool(r.get("unplaced")) for r in current.get("named", []))
    turn["visible"].extend(key for key in turn["remaining"] if key.startswith("day:"))
    turn["remaining"] = [key for key in turn["remaining"] if not key.startswith("day:")]
    turn["outstanding"] = []
    if turn["stage"] == "lock":
        turn["outstanding"] = [
            ("Open at lock · " if locked else "") + ("Material · " if g.get("material") else "") + text
            for g, text in zip(current["issues"], open_items(current).values(), strict=True)]
        turn["outstanding"].append("Readiness · " + (turn["readiness"]["why"] if turn["readiness"]
                                                       else "No planner verdict. Review unresolved choices."))
    return {"turn": turn, "mapView": {**view, "plan": plan, "revision": revision or displayed}}
