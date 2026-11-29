"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace
from functools import partial
from pathlib import Path
import re
from urllib.parse import quote

from .. import gitwork, inference
from ..desktop import MOCK, SHOT
from ..processes import reconcile_call
from ..schema import REFS, TEXT, array, choice, obj
from ..states import LEAD2_RUN, advance as advance_run
from . import build_brief, chat
from .build_brief import BOOLEAN, STRING as S
from .graph import PROOF
from .walk_record import CATEGORIES, current_walk, release_notes, review_findings, save_walk

WRONG_RESULT = dict(wrong_result_why=TEXT, wrong_or_lost_result=BOOLEAN)
LOOK = dict(look_screenshot=S, matches_approved_look_why=TEXT, matches_approved_look=BOOLEAN)
WALK = obj(
    stories=array(obj(story=TEXT, outcome=choice("works", "broken", "can't-test-here"),
                      reason=TEXT, screenshot=S, defect=S, **WRONG_RESULT)),
    notes=array(obj(kind=choice(*CATEGORIES), stories=REFS, reason=TEXT, finding=S, screenshot=S, **WRONG_RESULT)),
    guide_path=S,
)
ACTIONS = obj(notes=array(obj(id=TEXT, sentence=TEXT, is_problem_why=TEXT, is_problem=BOOLEAN,
                              surprise_later_why=TEXT, surprise_later=BOOLEAN)))
advance = partial(advance_run, transitions=LEAD2_RUN)
BRIEF = """Walk each assigned story on the real app with disposable data. Try main paths, must hard cases and
invalid or interrupted actions that could change saved results. For each multi-user story, try simultaneous
changes and check what open sessions see without Refresh. Record agreed limits. Look for stubs or missing behavior.
Give one observed verdict per story. Name the same defect consistently. Use can't-test-here for an unavailable
story; name untested variants as notes. Return the tracked guide and a PNG basename for each visual story.
Launch via checks/kit/serve.cjs with {preview: true}, 127.0.0.1, {port} and {data}. Keep SELDON_EVIDENCE_DIR.
Try review findings and rechecks; report each exact ID and observed result even when fixed. New notes use finding "".
Link visual notes to affected story IDs. Give why before wrong_or_lost_result: yes for a lost saved order, no for cramped spacing."""
LOOK_BRIEF = """Compare the screens at 390px with the approved look. Use the key screen for look_screenshot on a full walk.
Check layout, type, signed-in name, dates and controls. Open grouped actions and try a rejection and a success.
Raw dates, clipped controls, misleading colours or secondary controls crowding the first view need a visual fix.
Give one visual note per screen with a 390px PNG. Save PNGs directly in 'Save screenshots here'
and return their basenames. Leave a screenshot field blank if unavailable. Put taste in quality notes.
Give why before matches_approved_look. Use the same finding IDs to say what was fixed."""
STEER_BRIEF = """Write one plain owner-facing sentence per exact ID. Say who can do what and what fails.
Preserve observed outcomes and limits. Mark fixed notes and working screens as is_problem no; mark clear visual gaps yes.
Explain before each yes/no. Bakery list: is_problem yes if a clerk can change another clerk's orders;
surprise_later yes if offline orders disappear on reconnect, no if a sort control is visibly absent."""


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision:
        return _reply(store, spec, user, cursor.decision)
    target, _, request = store.records("lead2_walk_target")[-1]
    snapshot = spec.snapshot()
    run = current_walk(store, snapshot.revision)
    reconcile_call(store)
    if not run or run["target"] != target or "results" not in run:
        if cursor.state == "C":
            return advance(store, "repair", target)
        return _walk(store, snapshot, provider, target, request)
    if run["missing"]:
        raise ValueError("The walk did not return verdicts for " + ", ".join(run["missing"]))
    notes = release_notes(store, run)
    if not notes:
        return _plan(store, provider, run)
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
    final = last["outcome"] == "done"
    if not final and (point := request["demo"]):
        plan = store.read(store.read(store.cursor().B)["subject"]["plan"])["build_order"]
        demo = store.read(point)
        through = demo.get("index") or next((i for i, _ in enumerate(plan, 1)
                                              if f"delivery-{i}" == demo.get("delivery")), 0)
        shown = {ref for row in plan[:through] for ref in row.get("stories", ())}
        mapped = {row["promise"] for row in last.get("code_map", ())}
        stories = {ref: row for ref, row in stories.items() if ref in shown or
                   not shown and (not mapped or mapped.intersection(row["promises"]))}
    prior = store.read(request["prior"]) if request.get("prior") else {}
    if prior.get("revision") != snapshot.revision:
        prior = {}
    touched = set(request.get("stories", ())) if prior else stories.keys()
    chosen = {ref: row for ref, row in stories.items() if ref in touched or ref not in prior.get("results", {})}
    workspace = gitwork.admit(store.root.parent, store.cursor().scratch, last["candidate"])
    evidence = Path(store.cursor().scratch) / "walk" / Path(workspace).name
    evidence.mkdir(parents=True)
    scratch = Path(store.cursor().scratch)
    look = [str(scratch / path) for path in (MOCK, SHOT) if (scratch / path).is_file()]
    scope = ("Recheck only the selected screens at 390px. No new browser test is needed. Use one recheck PNG for "
             "look_screenshot. Give one note per selected finding ID, including fixed findings. Use stories [] "
             "in each note and at the top level; Seldon keeps the original links. Set guide_path to ''."
             if request.get("visual") and prior and not chosen else BRIEF)
    question = build_brief.question("LEAD2-WALK", obj(**WALK["properties"], **LOOK) if look else WALK,
                                    scope + ("\n" + LOOK_BRIEF if look else ""), **{
        "Owner's words": [node["words"] for node in graph.nodes.values() if node["kind"] == "dream"],
        "Candidate": last["candidate"],
        "Save screenshots here": str(evidence),
        "Stories to walk": chosen,
        "Agreed behaviors": {ref: graph.nodes[ref] for row in chosen.values() for ref in row["promises"]},
        "Scenarios": {ref: graph.nodes[ref] for row in chosen.values()
                      if row["priority"] == "must" for ref in row["walks"]},
        "Review findings": review_findings(store, last["candidate"]) if not prior else {},
        "Notes selected for this fix": {ref: store.read(ref)["reason"] for ref in request.get("items", [])
                                        if ref in prior.get("notes", [])},
        "Previous outcomes for these stories": {
            story: {key: row[key] for key in ("outcome", "reason", "defect")}
            for story, ref in prior.get("results", {}).items() if story in chosen and (row := store.read(ref))},
    })
    if look:
        question["facts"]["Approved look"] = look
    question["execution"] = {"walk": workspace, "evidence": str(evidence)}
    try:
        inference.call(store, provider, question, consume=lambda ref, reply: save_walk(
            store, target, snapshot, last, stories, chosen, prior, request, evidence, ref, reply))
    finally:
        reconcile_call(store)
        gitwork.git(store.root.parent, "worktree", "remove", "--force", workspace)


def _plan(store, provider, run):
    rows = {row["ref"]: row for row in run["results"].values()}
    rows.update({ref: store.read(ref) for ref in run["notes"]})
    question = build_brief.question("LEAD2-WALK-STEER", ACTIONS, STEER_BRIEF, Observations=rows,
                                    Stories=run["stories"])

    def save(source, answer):
        notes = {row["id"]: row for row in answer["notes"] if row["id"] in rows}
        inference.correct(store, source, answer, ["Use one exact shown ID per sentence."]
                          if len(notes) != len(answer["notes"]) else [])
        store.record("lead2_release_notes", {"walk": run["ref"], "source": source, "notes": notes})

    inference.call(store, provider, question, consume=save)


def _repair(store, run, notes, ids, direction=""):
    with store.transaction():
        items = [row for row in notes["items"] if row["id"] in ids]
        ref = store.record("lead2_walk_repair", {
            "target": run["target"], "prior": run["ref"], "defects": [row["id"] for row in items],
            "stories": sorted({story for row in items for story in row["stories"]}),
            "identities": [row["identity"] for row in items],
            "direction": direction or "Fix the selected items in one batch. Keep other behavior working.",
        })
        if store.cursor().state == "C":
            advance(store, "repair", ref)
        advance(store, "repair", ref)


def _offer(store, run, notes, gate="C", options=None):
    from .status_page import registered_links

    choices = options or chat.options(
        (chat.APPROVE, "Accept as is", "Accept the walked build with these release notes."),
        (chat.REVISE, "Fix these", "Enter the item IDs you want fixed, separated by spaces."),
        ("stop", "Stop here", "End with the current build."))
    base = registered_links(store.root.parent).get("statusPage", "")
    lines = ["### What works"]
    for row in notes["works"]:
        link = f" [Screenshot]({base}walk-shot/{quote(row['artifact'])})" if row["artifact"] and base else ""
        lines.append(f"- {row['text']}{link}")
    if (run["launch"] or run["guide_text"]) and base:
        lines += ["", f"[Open the build and walk]({base}walk)"]
    if notes["items"]:
        lines += ["", "### What's weaker", *(f"- {r['id']} · {r['label']}: {r['text']}"
                                               + (" *(Fix these)*" if r["fixable"] else "") for r in notes["items"])]
    chat.request(store, gate, run["revision"], [chat.group(chat.ROUND, "How should we continue?", choices)],
                 proposal="\n".join(lines), summary="Release notes",
                 candidate=run["candidate"], walk=run["ref"], release=notes["ref"])


def _reply(store, spec, user, ref):
    item = store.read(ref)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    run = current_walk(store, spec.snapshot().revision)
    notes = release_notes(store, run) if run else None
    bound = notes and (run["ref"], run["candidate"], run["revision"], notes["ref"]) == (
        subject.get("walk"), subject.get("candidate"), subject["lead2_revision"], subject.get("release"))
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
