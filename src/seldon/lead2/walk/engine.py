"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace

from seldon.shared import gitwork, owner_cards, rule_hits
from seldon.shared.processes import UncertainCleanup
from seldon.shared.states import ACCEPTED_RELEASE, advance
from seldon.lead2.common import chat
from seldon.lead2.common.delivery_plan import _deliveries, delivery_index
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.common.views import promise_sections
from seldon.lead2.store import SpecStore
from . import bug_hunt, coverage, filmstrip, lean_proof, stalls, walk_digest
from .walk_record import RELEASE_SECTIONS, current_walk, matches_offer, release_notes

REPAIR_DECISION = "Related findings"


def step(store, spec, provider, user):
    cursor = store.cursor()
    if address := cursor.decision or chat.accepted_release(store):
        if cursor.decision:
            item = store.read(address)
            if item["gate"] == stalls.GATE:
                return stalls.reply(store, user, address, item)
            if item["gate"] == loop.GATE:
                return _check_reply(store, spec, user, address, item)
        return _reply(store, spec, provider, user, address)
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
    if run["final"] and not bug_hunt.recorded(store, run["ref"]):
        try:
            bug_hunt.attach(store, provider, run, request.get("prior"))
        except UncertainCleanup as error:
            chat.pause_run(store, str(error))
        return
    notes = release_notes(store, run)
    items = [row for row in notes["items"] if row["repair"]]
    history, capped, answered_ids = loop.work_guard(store, run["revision"], (row["id"] for row in items))
    assigned = {key for _, _, repair in store.records("lead2_walk_repair") for key in repair["defects"]}
    escalated = capped & assigned
    automatic = history.keys() - escalated
    if automatic:
        withheld = {key: len(history[key]) for key in escalated}
        return _repair(store, run, items, automatic, withheld=withheld)
    if escalated:
        options = loop.work_options(history.values(), answered_ids & escalated, "fix-now", "release-notes")
        return _offer(store, run, notes, gate=REPAIR_DECISION, options=options,
                      question="The earlier attempts left these findings open. What should happen now?",
                      repair_ids=sorted(escalated), threshold=sorted(escalated),
                      counts={key: len(history[key]) for key in escalated})
    if cursor.state == "C":
        return _offer(store, run, release_notes(store, run, provider))
    advance(store, "proved" if run["final"] else "continue", target)


def _check_reply(store, spec, user, address, item):
    def apply(choice, words, raw, subject):
        if choice == "report":
            issues = dict.fromkeys(subject["loop_issues"], words) if words else subject["loop_issues"]
            loop.defer(store, subject["loop_scope"], raw, issues)
        elif words:
            store.record("lead2_check_direction", {"target": subject["check_target"], "words": words})
    return loop.reply(store, spec, user, address, item, apply)

def _walk(store, snapshot, provider, target, request):
    last = store.read(request["delivery"])
    stories = coverage.stories(snapshot.graph)
    plan, order, _ = _deliveries(store, store.read(store.cursor().B))
    if last["outcome"] != "done" and (point := request["demo"]):
        through = delivery_index(order, store.read(point))
        shown = {ref for row in plan["build_order"][:through] for ref in row.get("stories", ())}
        stories = {ref: row for ref, row in stories.items() if ref in shown}
    prior = store.read(request["prior"]) if request.get("prior") else {}
    if prior and (hunt := bug_hunt.recorded(store, request["prior"])):
        prior = {**prior, "notes": [*prior["notes"], *hunt["notes"]]}
    candidate = last["candidate"]
    if not gitwork.has_commit(store.project, candidate):
        chat.pause_run(store, f"Build {candidate} is unavailable. Restore its Git objects, then resume.")
    return lean_proof.walk(store, snapshot, provider, target, request, last, stories, plan, prior)


def _repair(store, run, targets, ids, direction="", *, threshold=None, withheld=None):
    with store.transaction():
        prior = store.read(run["target"]).get("prior")
        at_release = store.cursor().state == "C"
        if at_release or not prior or store.read(prior)["revision"] == run["revision"]:
            prior = run["ref"]
        items = [row for row in targets if row["id"] in ids]
        graph = SpecStore(store).snapshot(run["revision"]).graph
        promises = {p for row in items for p in store.read(row["observation"]).get("promises", ())}
        ref = store.record("lead2_walk_repair", {
            "target": run["target"], "revision": run["revision"], "prior": prior, "defects": [row["id"] for row in items],
            **({"threshold": threshold} if threshold is not None else {}),
            "stories": sorted({story for row in items for story in row["stories"]}),
            "observations": {row["id"]: row["observation"] for row in items},
            "candidate": run["candidate"],
            "expected": {p: graph.nodes[p] for p in sorted(promises & graph.nodes.keys())},
            "direction": direction or "Fix the selected items in one batch. Keep other behavior working.",
        })
        for key, count in sorted((withheld or {}).items()):
            rule_hits.hit(store, "repair-attempts", key, count, "assign-other-findings-first", ref)
        if at_release:
            advance(store, "repair", ref)
        advance(store, "repair", ref)

def _offer(store, run, notes, gate="C", options=None, question="How should we continue?",
           repair_ids=None, threshold=None, counts=None, rule_request=None):
    choices = options or chat.options(
        (chat.APPROVE, "Accept this build", "Accept the walked build with these release notes."),
        (chat.CHANGE, "Change the app", "Describe what should change."),
        (chat.REVISE, "Fix these findings", "Enter the item IDs you want fixed, separated by spaces."),
        ("stop", "Stop here", "End with the current build."))
    if gate == "C" and not any(item["fixable"] for item in notes["items"]):
        choices = [option for option in choices if option["id"] != chat.REVISE]
    qualified = gate == "C" and notes.get("recommendAccept") is False
    if qualified:
        choices = [option for option in choices if option["id"] != chat.APPROVE] + [
            dict(option, label="Accept anyway") for option in choices if option["id"] == chat.APPROVE
        ]
    frames = filmstrip.frames(store, run) if gate == "C" and owner_cards.enabled_for(store) else []
    groups = [chat.group(chat.ROUND, question, choices), *filmstrip.groups(frames)]
    bound_findings = {"repairIds": repair_ids, "threshold": threshold or []} if repair_ids else {}
    if rule_request:
        bound_findings["ruleRequest"] = rule_request
    with store.transaction():
        if store.cursor().decision:
            return
        if qualified:
            rule_hits.hit(store, "release-proof", run["ref"], 1, "offer-accept-anyway", notes["ref"])
        proposal = release_proposal(store, run, notes)
        if repair_ids:
            proposal = loop.owner_history(store, run["revision"], repair_ids, proposal, work=True)
        ref = chat.request(store, gate, run["revision"], groups,
                           proposal=proposal, summary="Release notes",
                           candidate=run["candidate"], walk=run["ref"], release=notes["ref"],
                           details={"frames": frames} if frames else None, **bound_findings)
        if ref:
            for key, count in sorted((counts or {}).items()):
                rule_hits.hit(store, "repair-attempts", key, count, "ask-owner", run["ref"], request=ref)
    if ref and gate == "C":
        walk_digest.write(store, run["ref"])


def release_proposal(store, run, notes):
    from seldon.lead2.pages.status_page import registered_links

    lines = [f"Build `{notes['candidate']}` · spec revision {notes['revision']}"]
    if "requiredPromises" in notes:
        recommendation = ("Seldon recommends accepting this build." if notes["recommendAccept"] else
                          "Seldon recommends resolving the outstanding release evidence before accepting.")
        lines += ["", f"**{recommendation}**", "", "### Required promises"]
        for row in notes["requiredPromises"].values():
            status = "passed:" if row["status"] == "passed" else f"**{row['status']}** ·"
            result_ref = row.get("resultReceipt", row["receipt"])
            receipt = f" [{result_ref}]" if result_ref else ""
            lines.append(f"- {row['label']} · {status} {row['reason']}{receipt}")
            for key, scenario in row.get("scenarios", {}).items():
                witness = f" [{scenario['receipt']}]" if scenario["receipt"] else ""
                lines.append(f"  - {scenario['label']} [{key}] · {scenario['status']}{witness}")
            if (checker := row.get("check")) and checker["receipt"]:
                lines.append(f"  - Independent check · {checker['status']} · "
                             f"{checker['reason']} [{checker['receipt']}]")
        builder = notes["builderTest"]
        lines += ["", f"**{builder['label']}** · {builder['status']} {builder.get('reason', '')}".rstrip()]
    if sequences := notes.get("hunterSequences"):
        lines += ["", "### Hunter checks"]
        lines.extend(f"- {row['label']} · {row['status']}"
                     + (f" · {row['reason']}" if row["status"] == "not applicable" else "")
                     for row in sequences.values())
    if fields := notes.get("ownerFieldChecks"):
        lines += ["", "### Owner field checks · unverified locally"]
        lines.extend(f"- {row['label']} — {row['observable']} {row['procedure']}" for row in fields.values())
    if exclusions := notes.get("deliveryExclusions"):
        lines += ["", "### Dropped from this delivery by the owner"]
        lines.extend(f"- {key} — {check}" for key, check in exclusions.items())
    lines.extend(promise_sections(notes["changes"]))
    if (run.get("launch") or run.get("guide_text")) and (base := registered_links(store.project).get("statusPage")):
        lines += ["", f"[Open the build and walk]({base}walk) · [Follow the proof]({base}proof)"]
    for section, title in RELEASE_SECTIONS.items():
        items = [row for row in notes["items"] if row["section"] == section
                 and (section != "untested" or row["id"] not in (fields or {}))]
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
            address = f"{row['id']} · " if row["observation"] else ""
            lines.append(f"- {address}{label}{row['text']}{provenance}")
    if notes["gaps"]:
        lines += ["", "### Missing links in the builder map", *(f"- {gap}" for gap in notes["gaps"])]
    return "\n".join(lines + rule_hits.section(store))

def _reply(store, spec, provider, user, ref):
    accepted = chat.accepted_release(store) == ref
    request = store.read(ref)["request"] if accepted else ref
    item = store.read(request)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    run = current_walk(store, spec.snapshot().revision)
    notes = release_notes(store, run) if run else None
    bound = matches_offer(run, notes, subject)
    picked = next((row["optionId"] for row in choices if row["group"] == chat.ROUND), None)
    text = chat.reply_text(reply, choices)
    if bound and item["gate"] == REPAIR_DECISION and picked == "other":
        picked = loop.owner_direction(store, provider, "LEAD2-REPAIR-DIRECTION",
                                 item["ask"]["groups"][0]["options"], text)["option"]
    with store.transaction():
        if ref != (store.cursor().decision or chat.accepted_release(store)):
            return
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
        elif item["gate"] == REPAIR_DECISION:
            ids = subject["repairIds"]
            if picked in {"release-notes", "field", "fix-now"}:
                action = {"release-notes": "carry-unverified", "field": "owner-field-check",
                          "fix-now": "keep-going"}[picked]
                rule_hits.resolve(store, subject.get("ruleRequest", request), raw, dict.fromkeys(ids, action))
            if picked == "release-notes":
                store.record("lead2_repair_disposition", {
                    "revision": run["revision"], "findings": ids, "ownerReply": raw,
                })
            elif picked == "field":
                loop.defer(store, run["revision"], raw,
                           {row["id"]: row["text"] for row in notes["items"] if row["id"] in ids}, field=True)
            elif picked == "fix-now":
                _repair(store, run, notes["items"], ids, text, threshold=subject.get("threshold", []))
            else:
                _offer(store, run, notes, gate=REPAIR_DECISION, repair_ids=ids, threshold=subject.get("threshold"),
                       options=item["ask"]["groups"][0]["options"],
                       rule_request=subject.get("ruleRequest", request), question="How should Seldon handle these findings?")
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
            _offer(store, run, notes, question="What would you like to change in this app?")


def _change(store, request, subject, raw):
    cursor = store.cursor()
    receipt = store.record("approval", {
        "request": request, "subject": {**subject, "originState": cursor.state},
        "words": raw, "userWords": raw, "effect": "direct",
        "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
    })
    advance(store, "change", receipt, decision=None, failure="", requestedChange=receipt)
