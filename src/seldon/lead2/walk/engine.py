"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace
from functools import partial
from pathlib import Path
from urllib.parse import quote

from seldon.shared import features, gitwork, inference, owner_cards
from seldon.shared.desktop import MOCK, SHOT
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.shared.states import ACCEPTED_RELEASE, LEAD2_RUN, advance as advance_run
from seldon.skills import pointers
from seldon.lead2.build import build_brief
from seldon.lead2.common import chat
from seldon.lead2.common.delivery_plan import _deliveries, delivery_index
from seldon.lead2.common.views import promise_sections
from . import coverage, filmstrip, replay, stalls
from seldon.lead2.build.build_brief import BOOLEAN, STRING as S
from seldon.lead2.store import SpecStore
from seldon.lead2.common.field_access import access_fields
from .observations import observation
from .walk_record import (
    CATEGORIES, RELEASE_SECTIONS, current_walk, matches_offer, release_notes, review_findings, save_walk,
)

SCOPE = obj(promise=TEXT, scenario=TEXT, role=TEXT, owner_path=BOOLEAN)
OBSERVED = dict(outcome=choice("works", "broken", "can't-test-here"), reason=TEXT,
                coverage=array(SCOPE),
                screenshot=S, script=S, wrong_result_why=TEXT, wrong_or_lost_result=BOOLEAN)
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
    if address := cursor.decision or chat.accepted_release(store):
        if cursor.decision and (item := store.read(address))["gate"] == stalls.GATE:
            return stalls.reply(store, user, address, item)
        if cursor.decision and item["gate"] == "Checker direction":
            from .checker2 import reply

            return reply(store, user, address, item)
        return _reply(store, spec, user, address)
    if cursor.state in ACCEPTED_RELEASE:
        return
    target, _, request = store.records("lead2_walk_target")[-1]
    snapshot = spec.snapshot()
    run = current_walk(store, snapshot.revision)
    if not run or run["target"] != target:
        if cursor.state == "C":
            return advance(store, "repair", target)
        try:
            return _walk(store, snapshot, provider, target, request)
        except UncertainCleanup as error:
            chat.pause_run(store, str(error))
    if run["final"] and features.enabled("bugHunt"):
        from . import bug_hunt

        if not bug_hunt.recorded(store, run["ref"]):
            plan, _, _ = _deliveries(store, store.read(cursor.B))
            try:
                bug_hunt.attach(store, provider, run, plan, request.get("prior"))
            except UncertainCleanup as error:
                chat.pause_run(store, str(error))
            return
    notes = release_notes(store, run)
    broken = [item for item in notes["items"] if item["blocked"]]
    if cursor.state == "C":
        return advance(store, "repair", target) if broken else _offer(store, run, notes)
    ids = [row["id"] for row in notes["items"] if row["repair"] and not row["repeated"]]
    if ids:
        return _repair(store, run, notes["items"], ids)
    if broken:
        retry = ("retry", "Try a different approach", "Tell the builder what to try.") if any(
            row["repair"] for row in broken) else ("retry", "Retry the independent walk", "Check the unresolved outcome.")
        choices = chat.options(retry,
                               (chat.CHANGE, "Change the agreed scope", "Describe what should change."),
                               ("stop", "Stop here", "End with the current build."))
        return _offer(store, run, notes, gate="Walk decision", options=choices)
    advance(store, "proved" if run["final"] else "continue", target)

def _walk(store, snapshot, provider, target, request):
    last = store.read(request["delivery"])
    graph = snapshot.graph
    stories = coverage.stories(graph)
    plan, order, _ = _deliveries(store, store.read(store.cursor().B))
    agreed = access_fields(plan)
    if last["outcome"] != "done" and (point := request["demo"]):
        through = delivery_index(order, store.read(point))
        shown = {ref for row in plan["build_order"][:through] for ref in row.get("stories", ())}
        stories = {ref: row for ref, row in stories.items() if ref in shown}
    prior = store.read(request["prior"]) if request.get("prior") else {}
    if prior and features.enabled("bugHunt"):
        from .bug_hunt import recorded

        if hunt := recorded(store, request["prior"]):
            prior = {**prior, "notes": [*prior["notes"], *hunt["notes"]]}
    candidate = last["candidate"]
    if features.enabled("checker2") or features.enabled("linkObservables"):
        from .checker2 import walk

        if not gitwork.has_commit(store.root.parent, candidate):
            chat.pause_run(store, f"Build {candidate} is unavailable. Restore its Git objects, then resume.")
        return walk(store, snapshot, provider, target, request, last, stories, plan, prior)
    before = SpecStore(store).snapshot(prior["revision"]).graph if prior else graph
    selected = {key: observation(store, ref) for key, ref in request.get("items", {}).items()}
    affected, checks, followup = coverage.plan(store, before, graph, prior, stories, selected)
    replay_ref, receipt = next(((ref, row) for ref, _, row in reversed(store.records("lead2_replay"))
                                if row.get("target") == target), (None, {}))
    project = store.root.parent
    if not gitwork.has_commit(project, candidate):
        chat.pause_run(store, f"Build {candidate} is unavailable. Restore its Git objects, then resume.")
    reconcile_call(store)
    stall_ref, retained_suite, guidance = stalls.prepare(store, target, candidate, snapshot.revision,
                                                         replay_ref, receipt)
    suite = replay.checkout(project, candidate, prior)
    recovered, completed = inference.completed_call(store, target, "LEAD2-WALK", candidate) or ({}, None)
    if recovered.get("execution", {}).get("stall") != stall_ref:
        recovered, completed = {}, None
    previous = recovered.get("execution", {}).get("walk")
    present = previous and Path(previous).is_dir()
    workspace = previous if present else gitwork.admit(project, store.cursor().scratch,
                                                       retained_suite or suite or candidate)
    scratch = Path(store.cursor().scratch)
    saved_evidence = recovered.get("execution", {}).get("evidence") or receipt.get("evidenceDir")
    evidence = Path(saved_evidence) if saved_evidence else scratch / "walk" / Path(workspace).name
    evidence.mkdir(parents=True, exist_ok=True)
    look = [str(scratch / path) for path in (MOCK, SHOT) if (scratch / path).is_file()]
    with stalls.attempt(store, workspace, target, candidate, snapshot.revision):
        if not completed:
            replay.stage_kit(workspace)
        passed = []
        if checks:
            if not replay_ref:
                replay_ref, _ = replay.run(store, workspace, evidence, checks, last, target=target,
                                           unavailable="" if suite else "The saved suite commit is unavailable.")
                record = store.read(replay_ref)
                stalls.check_replay_cleanup(replay_ref, record)
                if record.get("walkStall"):
                    return
            passed = coverage.observed(store, replay_ref, checks, followup)
        due = coverage.assignment(graph, stories, passed, followup, affected)
        chosen = {story: stories[story] for story in due}
        save = partial(save_walk, store, target, snapshot, last, stories, chosen, prior, request, evidence, workspace,
                       field_ids=agreed, passed=passed, followup=followup)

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
            "Coverage to check": due,
            "Roles": {ref: node for ref, node in graph.nodes.items() if node["kind"] == "person"},
            "Not tested here": build_brief.field_checks(last),
            "Field checks agreed at B": agreed,
            "Agreed behaviors": {ref: graph.nodes[ref] for row in chosen.values() for ref in row["promises"]},
            "Scenarios": {ref: graph.nodes[ref] for row in chosen.values()
                          for ref in row["walks"]},
            "Saved checks needing independent diagnosis or replacement": followup,
            "Owner's direction for this walk": request.get("direction", ""),
            "Review findings": review_findings(store, last["candidate"]) if not prior else {},
            "Notes selected for this fix": {key: row["reason"] for key, row in selected.items()
                                            if not row.get("story") and key not in {p["id"] for p in passed}},
            "Previous outcomes for these stories": {
                story: observation(store, ref)["reason"] for story, ref in prior.get("results", {}).items() if story in chosen},
        })
        if look:
            question["facts"]["Approved look"] = look
        question["facts"].update(guidance)
        question["execution"] = {"walk": workspace, "evidence": str(evidence), "stall": stall_ref}
        if features.enabled("planTool"):
            question["facts"]["Plan tool"] = (
                "Unsure what was promised for this role? Try promise(id) before deciding.\n"
                "If the story or role is unclear, try search(text), then promise(id).\n"
                "For a step, stress condition, or owner decision you might have missed, try trace(id)."
            )
            question["execution"]["planTool"] = dict(
                project=str(project), revision=snapshot.revision, candidate=candidate,
            )
        if recovered:
            recovered["execution"].update(question["execution"])
        if replay_ref and not chosen and selected.keys() <= {row["id"] for row in passed}:
            with store.transaction():
                save(replay_ref, dict(stories=[], notes=[], guide_path=""))
            return
        inference.call(store, provider, recovered or question, consume=observe, completed=completed)


def _repair(store, run, targets, ids, direction=""):
    with store.transaction():
        prior = store.read(run["target"]).get("prior")
        at_release = store.cursor().state == "C"
        if at_release or not prior or store.read(prior)["revision"] == run["revision"]:
            prior = run["ref"]
        items = [row for row in targets if row["id"] in ids]
        graph = SpecStore(store).snapshot(run["revision"]).graph
        promises = {p for row in items for p in store.read(row["observation"]).get("promises", ())}
        ref = store.record("lead2_walk_repair", {
            "target": run["target"], "prior": prior, "defects": [row["id"] for row in items],
            "stories": sorted({story for row in items for story in row["stories"]}),
            "observations": {row["id"]: row["observation"] for row in items},
            "candidate": run["candidate"],
            "expected": {p: graph.nodes[p] for p in sorted(promises & graph.nodes.keys())},
            "direction": direction or "Fix the selected items in one batch. Keep other behavior working.",
        })
        if at_release:
            advance(store, "repair", ref)
        advance(store, "repair", ref)

def _offer(store, run, notes, gate="C", options=None, question="How should we continue?"):
    choices = options or chat.options(
        (chat.APPROVE, "Accept this build", "Accept the walked build with these release notes."),
        (chat.CHANGE, "Change the app", "Describe what should change."),
        (chat.REVISE, "Fix these findings", "Enter the item IDs you want fixed, separated by spaces."),
        ("stop", "Stop here", "End with the current build."))
    frames = filmstrip.frames(store, run) if gate == "C" and owner_cards.enabled_for(store) else []
    groups = [chat.group(chat.ROUND, question, choices), *filmstrip.groups(frames)]
    chat.request(store, gate, run["revision"], groups,
                 proposal=release_proposal(store, run, notes), summary="Release notes",
                 candidate=run["candidate"], walk=run["ref"], release=notes["ref"],
                 details={"frames": frames} if frames else None)


def release_proposal(store, run, notes):
    from seldon.lead2.pages.status_page import registered_links

    base = registered_links(store.root.parent).get("statusPage", "")
    lines = [f"Build `{notes['candidate']}` · spec revision {notes['revision']}", "", "### What works"]
    for row in notes["works"]:
        link = f" [Screenshot]({base}walk-shot/{quote(row['artifact'])})" if row["artifact"] and base else ""
        lines.append(f"- {row['text']} [{row['citation']}]{link}")
    if fields := notes.get("ownerFieldChecks"):
        lines += ["", "### Owner field checks · unverified locally"]
        for row in fields.values():
            lines.append(f"- {row['label']} — {row['observable']} {row['procedure']}")
    if links := notes.get("notApplicableLinks"):
        lines += ["", "### Not applicable", *(f"- {row['label']} — {row['reason']}" for row in links.values())]
    lines.extend(promise_sections(notes["changes"]))
    if (run.get("launch") or run.get("guide_text")) and base:
        lines += ["", f"[Open the build and walk]({base}walk) · [Follow the proof]({base}proof)"]
    for section, title in RELEASE_SECTIONS.items():
        items = [row for row in notes["items"] if row["section"] == section]
        if not items:
            continue
        lines += ["", f"### {title}"]
        if section == "unverified":
            lines += ["", notes["ownerCheck"], ""]
            by_role = {}
            for row in items:
                for role, scenarios in row["byRole"].items():
                    by_role.setdefault(role, set()).update(scenarios)
            role_groups = {}
            for role, scenarios in by_role.items():
                role_groups.setdefault(tuple(sorted(scenarios)), []).append(role)
            lines.extend(f"- {'/'.join(roles)} — {' / '.join(scenarios)}"
                         for scenarios, roles in role_groups.items())
            lines += [""]
        for row in items:
            provenance = ""
            if section == "history" or row["candidate"] != notes["candidate"]:
                candidate = f"build `{row['candidate']}`" if row["candidate"] else "build unknown"
                revision = f" · spec revision {row['revision']}" if row["revision"] is not None else ""
                provenance = f" ({candidate}{revision})"
            label = f"{row['label']} · " if section == "history" else ""
            address = f"{row['id']} · " if row["observation"] else ""
            evidence = " ".join(f"{item['text']} [{item['citation']}]" for item in row.get("observed", ()))
            supporting = " ".join(f"{item['text']} [{item['id']}]" for item in row.get("supporting", ()))
            if supporting:
                evidence = (evidence + " Supporting evidence. " + supporting).strip()
            suffix = f" · {evidence}" if evidence else ""
            lines.append(f"- {address}{label}{row['text']}{provenance}{suffix}")
    if notes["gaps"]:
        lines += ["", "### Missing proof links", *(f"- {gap}" for gap in notes["gaps"])]
    return "\n".join(lines)

def _reply(store, spec, user, ref):
    accepted = chat.accepted_release(store) == ref
    request = store.read(ref)["request"] if accepted else ref
    item = store.read(request)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    run = current_walk(store, spec.snapshot().revision)
    notes = release_notes(store, run) if run else None
    bound = matches_offer(run, notes, subject)
    with store.transaction():
        if ref != (store.cursor().decision or chat.accepted_release(store)):
            return
        picked = next((row["optionId"] for row in choices if row["group"] == chat.ROUND), None)
        text = chat.reply_text(reply, choices)
        if accepted and (not bound or not text):
            return
        if bound and picked == chat.REVISE:
            ids = set(text.replace(",", " ").split())
            targets = [*notes["items"], *reply.get("targets", ())]
            valid = {row["id"] for row in targets if row["fixable"]}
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
        elif picked == chat.APPROVE and item["gate"] == "C" and not text:
            scripted = store.read(store.cursor().kickoff)["setup"].get("scriptedUser", False)
            approval = store.record("approval", {"request": ref, "subject": subject,
                "userWords": raw, "effect": "approve", "scripted": scripted})
            advance(store, "scripted" if scripted else "approve", approval)
        elif picked == chat.REVISE:
            _repair(store, run, targets, ids, reply.get("direction", ""))
        elif text and (accepted or picked == chat.CHANGE or item["gate"] == "C"):
            _change(store, request, subject, raw)
        elif picked == chat.CHANGE:
            _offer(store, run, notes, gate=item["gate"], options=item["ask"]["groups"][0]["options"],
                   question="What would you like to change in this app?")
        elif (picked == "retry" or text) and item["gate"] == "Walk decision":
            defects = [row["id"] for row in notes["items"] if row["repair"]]
            if defects:
                _repair(store, run, notes["items"], defects, text)
            else:
                previous = store.read(run["target"])
                store.record("lead2_walk_target", {**previous, "direction": text})


def _change(store, request, subject, raw):
    cursor = store.cursor()
    receipt = store.record("approval", {
        "request": request, "subject": {**subject, "originState": cursor.state},
        "words": raw, "userWords": raw, "effect": "direct",
        "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
    })
    advance(store, "change", receipt, decision=None, failure="", requestedChange=receipt)
