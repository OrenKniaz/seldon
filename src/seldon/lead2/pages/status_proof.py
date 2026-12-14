"""C15/C20: read candidate proof, acceptance and defect history for the status page."""

from seldon.lead2.walk.check_results import uses_current_qa
from seldon.lead2.walk.owner_guide import owner_steps, owner_text
from .status_common import _cell, record_number
from . import status_checks
from .status_walk import observed_row, walk_history, walk_sequence
from seldon.lead2.walk.observations import observations
from seldon.lead2.walk.walk_digest import RECORD as DIGEST_RECORD
from seldon.lead2.walk.walk_record import evidence_link, release_notes


def read_proof(store, spec, revision, run):
    history = walk_history(store, revision, run)
    if not history:
        return None
    shown = run or history[-1]
    rows = observations(store, shown)
    target = store.read(shown["target"])
    delivery = store.read(target["delivery"])
    steps, defects = walk_sequence(store, history, shown, rows)
    notes = release_notes(store, shown)
    checks = status_checks.project(store, shown, history, notes, delivery)
    approval, offer = _acceptance(store, shown["ref"])
    recheck = _later_replay(store, revision, shown["ref"])
    graph = spec.snapshot(revision).graph
    people = {}
    for node in graph.nodes.values():
        if node["kind"] == "person" and node.get("name"):
            people.setdefault(node["role"], []).append(node["name"])
    stories = {
        ref: {
            **story,
            "people": [
                {"name": name, "role": role} for role in story["roles"] for name in people.get(role, [role])
            ],
        }
        for ref, story in shown["stories"].items()
    }
    rows = [observed_row(store, row) for row in rows.values()] if uses_current_qa(shown) else []
    for ref, story in stories.items():
        story["status"], story["walked"] = status_checks.story_status(ref, story, checks, [
            row for row in rows if row["candidate"] == shown["candidate"] and row["revision"] == revision
            and (row["story"] == ref or ref in (row["stories"] or ()))
        ])
    design = {}
    for ref, node in graph.nodes.items():
        if node["kind"] != "design":
            continue
        upstream = graph.follow(ref, upstream=True)
        design[ref] = {
            **_cell(node, "decision", "reason", "words"),
            "decision": node["decision"],
            "ownerChoice": node.get("owner_choice") is True,
            **{
                name: sorted(key for key in upstream if graph.nodes[key]["kind"] == kind)
                for name, kind in (("stories", "story"), ("promises", "promise"))
            },
        }
    return dict(
        revision=revision,
        candidate=shown["candidate"],
        current=run is not None,
        walk=shown["ref"],
        evidenceIndex=evidence_link(delivery, shown["ref"]),
        **({"digest": f"walk-digest/{shown['ref']}/"}
           if any(row["walk"] == shown["ref"] for _, _, row in store.records(DIGEST_RECORD)) else {}),
        approval=approval,
        launch=bool(shown["launch"]),
        guide=owner_steps(shown["guide_text"], store.cursor().scratch),
        stories=stories,
        notes=notes,
        checks=checks,
        design=design,
        steps=steps,
        offer=offer,
        map=delivery["code_map"],
        fixes=delivery.get("fixes", {}),
        changed=target.get("changed", []),
        gaps=notes["gaps"] if notes else [],
        rows=rows,
        replay=owner_text(recheck.get("reason", ""), store.cursor().scratch),
        defects=defects,
    )


def _acceptance(store, walk_ref):
    accepted = next(
        (
            row
            for _, _, row in reversed(store.records("approval"))
            if row.get("subject", {}).get("walk") == walk_ref and row.get("effect") == "approve"
        ),
        {},
    )
    offer_ref, offer = next(
        (
            (ref, row)
            for ref, _, row in reversed(store.records("decision_request"))
            if row["gate"] == "C" and row["subject"].get("walk") == walk_ref
        ),
        ("", {}),
    )
    replies = reversed(store.records("user_words")) if accepted and offer_ref else ()
    accepted_at = next(
        (
            row.get("receivedAt")
            for _, _, row in replies
            if row.get("request") == offer_ref and not row.get("rejected")
        ),
        None,
    )
    label = ""
    if accepted:
        label = "Scripted acceptance" if accepted.get("scripted") else "Accepted by you"
    return label, accepted_at or offer.get("offeredAt")


def _later_replay(store, revision, walk_ref):
    walk_number = record_number(walk_ref)
    for ref, _, row in reversed(store.records("lead2_replay")):
        if (
            record_number(ref) > walk_number
            and row["candidate"] == store.cursor().candidate
            and row["revision"] == revision
        ):
            return row
    return {}
