"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace
from functools import partial
from pathlib import Path
import re
from urllib.parse import quote

from seldon.shared import gitwork, inference
from seldon.shared.desktop import MOCK, SHOT
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.shared.states import LEAD2_RUN, advance as advance_run
from seldon.skills import pointers
from seldon.lead2.build import build_brief
from seldon.lead2.common import chat
from seldon.lead2.common.delivery_plan import _deliveries, delivery_index
from . import replay
from seldon.lead2.build.build_brief import BOOLEAN, STRING as S
from seldon.lead2.store.graph import PROOF
from seldon.lead2.common.field_access import access_fields
from .walk_record import (
    CATEGORIES, RELEASE_SECTIONS, current_walk, matches_offer, observation, release_notes, review_findings, save_walk,
)

OBSERVED = dict(outcome=choice("works", "broken", "can't-test-here"), reason=TEXT,
                screenshot=S, promises=REFS, script=S, wrong_result_why=TEXT, wrong_or_lost_result=BOOLEAN)
WALK = obj(
    stories=array(obj(story=TEXT, **OBSERVED)),
    notes=array(obj(kind=choice(*CATEGORIES), stories=REFS, finding=S, **OBSERVED)),
    guide_path=S,
)
advance = partial(advance_run, transitions=LEAD2_RUN)
BRIEF, LOOK_BRIEF = (Path(__file__).with_name(name).read_text("utf-8")
                     for name in ("walk-brief.txt", "walk-look.txt"))

def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        return _reply(store, spec, user, cursor.decision)
    target, _, request = store.records("lead2_walk_target")[-1]
    snapshot = spec.snapshot()
    run = current_walk(store, snapshot.revision)
    reconcile_call(store)
    if not run or run["target"] != target:
        if cursor.state == "C":
            return advance(store, "repair", target)
        return _walk(store, snapshot, provider, target, request)
    if run["missing"]:
        raise ValueError("The walk did not return verdicts for " + ", ".join(run["missing"]))
    notes = release_notes(store, run)
    broken = [item for item in notes["items"] if item["blocked"]]
    if cursor.state == "C":
        return advance(store, "repair", target) if broken else _offer(store, run, notes)
    ids = [row["id"] for row in notes["items"] if row["repair"] and not row["repeated"]]
    if ids:
        return _repair(store, run, notes, ids)
    if broken:
        choices = chat.options(("retry", "Try a different approach", "Tell the builder what to try."),
                               ("stop", "Stop here", "End with the current build."))
        return _offer(store, run, notes, gate="Walk decision", options=choices)
    advance(store, "proved" if run["final"] else "continue", target)

def _stories(graph):
    stories = {}
    for ref, node in graph.nodes.items():
        if node["kind"] != "story":
            continue
        promises = {p for p in graph.follow(ref) if graph.nodes[p]["kind"] == "promise"}
        walks = {w for p in promises for w in graph.follow(p, PROOF) if graph.nodes[w]["kind"] == "walk"}
        walks |= {b for a, b in graph.links if a == ref and graph.nodes[b]["kind"] == "walk"}
        roles = {p["role"] for a, b in graph.links if b in walks | {ref}
                 and (p := graph.nodes[a])["kind"] == "person"}
        stories[ref] = dict(title=node.get("title") or node["story"], story=node["story"],
                            priority=node.get("priority", "must"), roles=sorted(roles),
                            promises=sorted(promises), walks=sorted(walks))
    return stories

def _walk(store, snapshot, provider, target, request):
    last = store.read(request["delivery"])
    graph = snapshot.graph
    stories = _stories(graph)
    plan, order, _ = _deliveries(store, store.read(store.cursor().B))
    agreed = access_fields(plan)
    if last["outcome"] != "done" and (point := request["demo"]):
        through = delivery_index(order, store.read(point))
        shown = {ref for row in plan["build_order"][:through] for ref in row.get("stories", ())}
        stories = {ref: row for ref, row in stories.items() if ref in shown}
    prior = store.read(request["prior"]) if request.get("prior") else {}
    same_spec = prior.get("revision") == snapshot.revision
    touched = set(request.get("stories", ())) if same_spec else stories.keys()
    chosen = {ref: row for ref, row in stories.items() if ref in touched or ref not in prior.get("results", {})}
    suite = replay.checkout(store.root.parent, last["candidate"], prior)
    recovered, completed = inference.completed_call(store, target, "LEAD2-WALK", last["candidate"]) or ({}, None)
    previous = recovered.get("execution", {}).get("walk")
    present = previous and Path(previous).is_dir()
    workspace = previous if present else gitwork.admit(store.root.parent, store.cursor().scratch, suite)
    scratch = Path(store.cursor().scratch)
    evidence = Path(recovered["execution"]["evidence"]) if recovered else scratch / "walk" / Path(workspace).name
    evidence.mkdir(parents=True, exist_ok=True)
    look = [str(scratch / path) for path in (MOCK, SHOT) if (scratch / path).is_file()]
    selected = {key: observation(store, ref) for key, ref in request.get("items", {}).items()}
    save = partial(save_walk, store, target, snapshot, last, stories, chosen, prior, request, evidence, workspace,
                   field_ids=agreed)
    def observe(source, answer):
        if recovered and not present:
            for row in (*answer["stories"], *answer["notes"]):
                row["script"] = ""
        save(source, answer)
    question = build_brief.question("LEAD2-WALK", WALK, BRIEF + ("\n" + LOOK_BRIEF if look else ""), **{
        "Owner's words": [node["words"] for node in graph.nodes.values() if node["kind"] == "dream"],
        "Candidate": last["candidate"],
        "Save screenshots here": str(evidence),
        **pointers("local-app-run", "walk-kit", "local-backup-restore"),
        "Stories to walk": chosen,
        "Not tested here": build_brief.field_checks(last),
        "Field checks agreed at B": agreed,
        "Agreed behaviors": {ref: graph.nodes[ref] for row in chosen.values() for ref in row["promises"]},
        "Scenarios": {ref: graph.nodes[ref] for row in chosen.values()
                      if row["priority"] == "must" for ref in row["walks"]},
        "Review findings": review_findings(store, last["candidate"]) if not prior else {},
        "Notes selected for this fix": {key: row["reason"] for key, row in selected.items() if not row.get("story")},
        "Previous outcomes for these stories": {
            story: observation(store, ref)["reason"] for story, ref in prior.get("results", {}).items() if story in chosen},
    })
    if look:
        question["facts"]["Approved look"] = look
    question["execution"] = {"walk": workspace, "evidence": str(evidence)}
    if recovered:
        recovered["execution"].update(question["execution"])
    clean = True
    try:
        if selected and not completed:
            reason = _replay(store, prior, chosen, selected, workspace, evidence, last, save, same_spec)
            if not reason:
                return
            question["facts"]["Why the saved checks need a walker"] = reason
        inference.call(store, provider, recovered or question, consume=observe, completed=completed)
    except UncertainCleanup:
        clean = False
        raise
    finally:
        reconcile_call(store)
        if clean:
            gitwork.git(store.root.parent, "worktree", "remove", "--force", workspace)

def _replay(store, prior, chosen, selected, workspace, evidence, last, save, same_spec):
    stories = [observation(store, ref) if (ref := prior["results"].get(s)) else {"id": s} for s in chosen]
    findings = [row for row in selected.values() if not row.get("story")]
    source, reason = replay.run(store, workspace, evidence, stories + findings, last,
                                "" if same_spec else "The spec changed since the saved walk.")
    if reason:
        return reason
    def passed(row):
        fields = {key: row[key] for key in ("promises", "kind", "stories") + (("story",) if row.get("story") else ())}
        return {**fields, "finding": row["id"], "outcome": "works", "wrong_or_lost_result": False,
                "reason": "Passed the browser check on this build.", "screenshot": row.get("screenshot", ""),
                "script": replay.script(store, row)}
    with store.transaction():
        save(source, dict(stories=list(map(passed, stories)), notes=list(map(passed, findings)), guide_path=""))

def _repair(store, run, notes, ids, direction=""):
    with store.transaction():
        items = [row for row in notes["items"] if row["id"] in ids]
        ref = store.record("lead2_walk_repair", {
            "target": run["target"], "prior": run["ref"], "defects": [row["id"] for row in items],
            "stories": sorted({story for row in items for story in row["stories"]}),
            "observations": {row["id"]: row["observation"] for row in items},
            "direction": direction or "Fix the selected items in one batch. Keep other behavior working.",
        })
        if store.cursor().state == "C":
            advance(store, "repair", ref)
        advance(store, "repair", ref)

def _offer(store, run, notes, gate="C", options=None):
    choices = options or chat.options(
        (chat.APPROVE, "Accept as is", "Accept the walked build with these release notes."),
        (chat.REVISE, "Fix these", "Enter the item IDs you want fixed, separated by spaces."),
        ("stop", "Stop here", "End with the current build."))
    chat.request(store, gate, run["revision"], [chat.group(chat.ROUND, "How should we continue?", choices)],
                 proposal=release_proposal(store, run, notes), summary="Release notes",
                 candidate=run["candidate"], walk=run["ref"], release=notes["ref"])


def release_proposal(store, run, notes):
    from seldon.lead2.pages.status_page import registered_links

    base = registered_links(store.root.parent).get("statusPage", "")
    lines = [f"Build `{notes['candidate']}` · spec revision {notes['revision']}", "", "### What works"]
    for row in notes["works"]:
        link = f" [Screenshot]({base}walk-shot/{quote(row['artifact'])})" if row["artifact"] and base else ""
        lines.append(f"- {row['text']}{link}")
    if (run.get("launch") or run.get("guide_text")) and base:
        lines += ["", f"[Open the build and walk]({base}walk) · [Follow the proof]({base}proof)"]
    for section, title in RELEASE_SECTIONS.items():
        items = [row for row in notes["items"] if row["section"] == section]
        if not items:
            continue
        lines += ["", f"### {title}"]
        for row in items:
            provenance = ""
            if section == "history" or row["candidate"] != notes["candidate"]:
                candidate = f"build `{row['candidate']}`" if row["candidate"] else "build unknown"
                revision = f" · spec revision {row['revision']}" if row["revision"] is not None else ""
                provenance = f" ({candidate}{revision})"
            label = f"{row['label']} · " if section == "history" else ""
            lines.append(f"- {row['id']} · {label}{row['text']}{provenance}")
    if notes["gaps"]:
        lines += ["", "### Missing proof links", *(f"- {gap}" for gap in notes["gaps"])]
    return "\n".join(lines)

def _reply(store, spec, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    run = current_walk(store, spec.snapshot().revision)
    notes = release_notes(store, run) if run else None
    bound = matches_offer(run, notes, subject)
    with store.transaction():
        picked = next((row["optionId"] for row in choices if row["group"] == chat.ROUND), None)
        if bound and picked in {chat.REVISE, "other"}:
            text = reply.get("words") or next((row["text"] for row in choices if row["group"] == chat.ROUND), "")
            ids = set(filter(None, re.split(r"[\s,]+", text.strip())))
            valid = {row["id"] for row in notes["items"] if row["fixable"]}
            if not ids or not ids <= valid:
                store.record("user_words", {**reply, "words": words, "origin": item["origin"], "rejected": True})
                store.cursor(replace(store.cursor(), failure="Choose current item IDs marked Fix these."))
                return
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        if not bound:
            if store.cursor().state == "C":
                advance(store, "repair", raw)
        elif picked == "stop":
            advance(store, "stop", raw)
        elif picked == chat.APPROVE and item["gate"] == "C" and not reply.get("words"):
            scripted = store.read(store.cursor().kickoff)["setup"].get("scriptedUser", False)
            approval = store.record("approval", {"request": ref, "subject": subject,
                "userWords": raw, "effect": "approve", "scripted": scripted})
            advance(store, "scripted" if scripted else "approve", approval)
        elif picked in {chat.REVISE, "other"}:
            _repair(store, run, notes, ids)
        elif picked == "retry" and item["gate"] == "Walk decision":
            _repair(store, run, notes, [row["id"] for row in notes["items"] if row.get("blocked")], words)
        else:
            store.record("lead2_release_reply", {"release": notes["ref"], "reply": raw})
            store.cursor(replace(store.cursor(), failure="Choose a release action or give the release-note IDs to fix."))
