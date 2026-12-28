"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace

from seldon.shared import gitwork, owner_cards, rule_hits
from seldon.shared.processes import UncertainCleanup
from seldon.shared.states import ACCEPTED_RELEASE, advance
from seldon.lead2.build import environment, outcomes
from seldon.lead2.common import chat, disk, preparation
from seldon.lead2.common.delivery_plan import covered, scope, wave_number
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.common.views import promise_notices, promise_sections
from seldon.lead2.store import SpecStore
from . import coverage, filmstrip, w3
from .observations import historical_hunt
from .walk_record import (
    RELEASE_SECTIONS, candidate_walk, current_walk, matches_offer, release_notes, superseded_qa_offer,
)

DEMO = "Walk decision"
REPAIR_DECISION = "Related findings"


def step(store, spec, provider, user):
    cursor = store.cursor()
    if cursor.decision and superseded_qa_offer(store, cursor.decision):
        with store.transaction():
            store.record("lead2_qa_superseded", {"request": cursor.decision, "reason": "W3 replaced Q."})
            store.cursor(replace(cursor, decision=None, failure=""))
        return
    if address := cursor.decision or chat.accepted_release(store):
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
    notes = release_notes(store, run)
    disk.checkpoint(store, run["ref"], notes["recommendAccept"] and not request.get("interim"))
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
    if request.get("interim"):
        return advance(store, "continue", run["ref"])
    delivery = environment.delivery(store, run["source"])
    debts = environment.deferred(delivery)
    if debts:
        if obstacle := _obstacle(notes, delivery, debts):
            return _offer(store, run, notes, gate="Build blocker", question=obstacle, options=chat.options(
                ("rewalk", "Check again", "Repeat the independent walk after the obstacle changes."),
                (chat.CHANGE, "Revise the plan", "Describe the change for review.")))
        directions = store.records("lead2_build_direction")
        if directions and directions[-1][2].get("waitFor") == _waiting_on(delivery):
            chat.pause_run(store, directions[-1][2]["words"])
    if cursor.state == "C":
        return _offer(store, run, notes)
    if not run["final"]:
        job = delivery["mission"]
        position = job["through"]
        order = store.read(cursor.leadPlan)["build_order"]
        wave = wave_number(position, order[position - 1])
        upcoming = job.get("following", position + 1)
        following = wave_number(upcoming, order[upcoming - 1])
        question = (f"Close wave {wave} and start wave {following}?" if notes["recommendAccept"]
                    else f"Wave {wave} has outstanding checks. How should we continue?")
        return _offer(store, run, notes, gate=DEMO, question=question, options=chat.options(
            ("continue", "Continue", "Keep this build and start the next agreed delivery."),
            ("rewalk", "Walk again", "Repeat independent verification on this candidate."),
            (chat.CHANGE, "Change the app", "Describe the change for review."),
            ("stop", "Stop here", "Keep the current candidate and end the run.")))
    if environment.awaiting_access(store, run["revision"], delivery):
        summary = notes.get("walkSummary", "Independent walk finished")
        chat.pause_run(store, summary + ". Make access available or skip for now.")
    advance(store, "proved", target, failure="")


def _obstacle(notes, delivery, debts):
    for row in delivery["outcomes"].values():
        if row.get("unverified"):
            return f"No passing evidence for {row['label']} after access was granted. Recheck {row['need']}."
        if row["status"] == "blocked":
            return f"Still open: {row['label']}. {row.get('progress', '')}"
    for row in notes["items"]:
        if row["section"] != "history":
            return row["text"]
    for key, row in notes.get("requiredPromises", {}).items():
        if key not in debts and row["status"] != "passed":
            return f"{row['label']} · {row['reason']}"
    if notes.get("builderTest", {}).get("status") == "failed":
        return "Builder checks failed. Fix the local test failure before advancing."
    if not notes.get("checksRun"):
        return _check_line(notes, [])


def _waiting_on(delivery):
    return [delivery["revision"], delivery["mission"]["destination"], sorted(environment.deferred(delivery))]


def _advance_offer(store, delivery, debts):
    job = delivery["mission"]
    names = ", ".join(sorted({row["need"] for row in debts.values()}))
    count = "1 outcome waits" if len(debts) == 1 else f"{len(debts)} outcomes wait"
    question = f"{count} for {names}. "
    if job["final"]:
        question += "Accept this build with the listed checks still open?"
        close = (chat.APPROVE, "Accept with deferrals", "Keep the unverified checks in release notes.")
    else:
        plan = store.read(job["plan"])
        wave = plan["build_order"][job.get("following", job["through"] + 1) - 1]
        snapshot = SpecStore(store, readonly=True).snapshot(delivery["revision"])
        snapshot, plan = scope(snapshot, plan, None)
        ready, waiting = outcomes.available(snapshot.graph, plan, wave, debts)
        if not ready:
            reason = ", ".join(sorted({row["need"] for row in waiting.values()})) or names
            return question + f"{wave['outcome']} needs {reason}. Nothing offline can start.", chat.options(
                ("wait", "Wait for the input", "Resume when access changes."),
                (chat.CHANGE, "Revise the plan", "Describe the change for review."))
        question += "Start work on " + ", ".join(ready) + "?"
        if waiting:
            question += " Still blocked: " + ", ".join(row["label"] for row in waiting.values()) + "."
        close = ("continue", "Close this wave with deferrals", "Start the available work in the next wave.")
    return question, chat.options(close, ("build", "Keep building", "Wait for new input or a local task."))


def _walk(store, snapshot, provider, target, request):
    last = environment.delivery(store, request["delivery"])
    if preparation.missing(last):
        return advance(store, "repair", target)
    job = last.get("mission")
    plan = store.read(job["plan"] if job else store.cursor().leadPlan)
    snapshot, plan = scope(snapshot, plan, job)
    stories = coverage.stories(snapshot.graph)
    prior_ref = request.get("prior")
    if not current_walk(store, snapshot.revision):
        previous_ref, previous = candidate_walk(store, snapshot.revision)
        if previous.get("target") == target:
            prior_ref = previous_ref
    prior = store.read(prior_ref) if prior_ref else {}
    if prior:
        prior = {**prior, "notes": [*prior["notes"], *historical_hunt(store, prior_ref).get("notes", ())]}
    if job and job["previous"]:
        point = store.read(job["previous"])["point"]
        prior = {**prior, "history": [*prior.get("history", ()), point]}
    if prior.get("candidate") != last["candidate"]:
        prior.pop("launch", None)
    candidate = last["candidate"]
    if not gitwork.has_commit(store.project, candidate):
        chat.pause_run(store, f"Build {candidate} is unavailable. Restore its Git objects, then resume.")
    return w3.walk(store, snapshot, provider, target, request, last, stories, plan, prior)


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


def _check_line(notes, deviations):
    if notes.get("checksRun") == 0:
        return notes["walkSummary"]
    if notes["recommendAccept"]:
        return "Checks passed — all required promises verified."
    if notes.get("tier") == "unchecked":
        reason = next((item["text"] for item in notes["items"] if item["section"] == "untested"),
                      "No independent walk evidence is available.")
        return "Checks unverified — 0 checks recorded. " + " ".join(reason.split())
    checks = notes.get("requiredPromises", {}).values()
    gaps = [row for row in checks if row["status"] != "passed"]
    if gaps:
        failed = [row for row in gaps if row["status"] == "failed"]
        row = (failed or gaps)[0]
        detail = row["reason"] if failed else row["status"]
        result = "failed" if failed else "incomplete"
        return (f"Checks {result} — {len(checks) - len(gaps)}/{len(checks)} passed · "
                + " ".join(f"{row['label']} · {detail}".split()))
    builder = notes.get("builderTest", {})
    if builder.get("status") == "failed":
        return f"Builder checks failed — test command exited with code {builder['exitCode']}."
    if deviations:
        return "Acceptance not recommended — the build differs from the approved plan."
    issue = next((item["text"] for item in notes["items"] if item["section"] != "history"),
                 "Owner verification is pending." if notes.get("ownerFieldChecks") else "No verified guide is available.")
    return "Acceptance not recommended — " + " ".join(issue.split())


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
    details, deferred = {}, {}
    if gate in (DEMO, "C"):
        delivery = environment.delivery(store, run["source"])
        deferred = environment.deferred(delivery)
        if deferred:
            question, choices = _advance_offer(store, delivery, deferred)
        if any(item.get("deviation") for item in notes["items"]):
            question = "Keep the changes to the plan or rebuild?"
            keep = "Keep and continue" if gate == DEMO else "Keep and accept anyway"
            choices = [dict(option, label=keep) if option["id"] in ("continue", chat.APPROVE) else option
                       for option in choices]
            choices[:0] = chat.options(("rebuild", "Rebuild to plan", "Return these deviations to the builder."))
        elif gate == DEMO and not deferred and not notes["recommendAccept"] and not notes.get("allHeld"):
            choices.sort(key=lambda option: option["id"] != "rewalk")
    frames = filmstrip.frames(store, run) if gate in ("C", DEMO) and owner_cards.enabled_for(store) else []
    if frames:
        details["frames"] = frames
    groups = [chat.group(chat.ROUND, question, choices), *filmstrip.groups(frames)]
    if gate == DEMO and not deferred and notes.get("allHeld") and groups[0]["default"] == "continue":
        groups[0]["default"] = None
    bound_findings = {"repairIds": repair_ids, "threshold": threshold or []} if repair_ids else {}
    if deferred:
        bound_findings["holds"] = _holds(store, delivery)
    if rule_request:
        bound_findings["ruleRequest"] = rule_request
    with store.transaction():
        if store.cursor().decision:
            return
        if qualified:
            rule_hits.hit(store, "release-proof", run["ref"], 1, "offer-accept-anyway", notes["ref"])
        job = store.read(run["source"]).get("mission")
        if gate in (DEMO, "C") and job and job["demo"]:
            checks = notes.get("requiredPromises", {})
            passed = bool(checks and notes.get("recommendAccept") and (run["launch"] or run["guide_text"]))
            result = "passed" if passed else "not fully verified"
            bound_findings["point"] = store.record("lead2_demo_point", dict(
                delivery=job["destination"], outcome=job["demo"], plan=job["plan"], through=job["through"],
                revision=run["revision"], candidate=run["candidate"], walk=run["ref"], source=run["source"],
                launch=run["launch"], guide=run["guide_text"], passed=passed, stories=list(run["stories"]),
                reason=f'{job["demo"]} · {result} on walk {run["ref"]}'))
        summary = release_summary(store, run, notes)
        proposal = summary["proposal"]
        if gate in (DEMO, "C"):
            details["notices"] = summary["notices"]
        if repair_ids:
            proposal = loop.owner_history(store, run["revision"], repair_ids, proposal, work=True)
        ref = chat.request(store, gate, run["revision"], groups,
                           proposal=proposal, summary=job["demo"] if gate == DEMO else "Release notes",
                           candidate=run["candidate"], walk=run["ref"], release=notes["ref"],
                           details=details, **bound_findings)
        if ref:
            for key, count in sorted((counts or {}).items()):
                rule_hits.hit(store, "repair-attempts", key, count, "ask-owner", run["ref"], request=ref)


def release_summary(store, run, notes):
    from seldon.lead2.pages.status_page import registered_links
    from seldon.lead2.pages.timing import walk_calls

    lines = [f"Build `{notes['candidate']}` · spec revision {notes['revision']}"]
    lines.extend(f"Checker · {call}" for call in walk_calls(store, run["target"]))
    delivery = environment.delivery(store, run["source"])
    deviations = [item for item in notes["items"] if item.get("deviation")]
    notices = [_check_line(notes, deviations)]
    pages = next((row for _, _, row in reversed(store.records("lead2_project_pages"))
                  if row["revision"] <= run["revision"]), None)
    if pages and pages["notice"]:
        notices.append(pages["notice"])
    deferred = environment.deferred(delivery)
    # A deferred check already names the inputs that reopen it.
    inputs = {ref for row in deferred.values() for ref in row["inputs"]}
    notices.extend(f"{check['observable']} · {check['procedure']}"
                   for key, check in notes["ownerFieldChecks"].items() if key in deferred or key not in inputs)
    if notes.get("checksRun") != 0 and notes.get("tier") != "unchecked":
        notices.extend("Unmet outcome — " + row["label"]
                       for row in delivery.get("outcomes", {}).values() if row["status"] == "blocked")
    notices.extend(promise_notices(notes["changes"]))
    notices.extend("Plan deviation — " + " ".join(item["text"].split()) for item in deviations)
    job = delivery.get("mission")
    if job and job.get("on_hold"):
        notices.append("Still on hold · " + " · ".join(job["on_hold"].values()))
    if branch := delivery.get("branch"):
        lines.append(f"Candidate branch · `{branch}`")
    if job and job["demo"]:
        lines += ["", f'### Demonstration · {job["demo"]}', f'Walk {store.read(notes["ref"])["walk"]} · {run["tier"]}']
        if run["guide_text"]:
            lines += ["", f'From the project, run `git worktree add --detach demo-{run["candidate"][:10]} '
                      f'{run["candidate"]}`. In `demo-{run["candidate"][:10]}` follow this guide:',
                      "", run["guide_text"]]
        elif not run["launch"]:
            lines += ["", "No launch instructions were verified for this build."]
        if job["future"]:
            lines += ["", "Future deliveries: " + " · ".join(job["future"])]
    if notes.get("tier") == "unchecked":
        lines += ["", "**Post-build QA · unchecked**"]
    if "requiredPromises" in notes:
        recommendation = ("Seldon recommends accepting this build." if notes["recommendAccept"] else
                          "Seldon recommends resolving the outstanding release evidence before accepting.")
        if run["final"]:
            lines += ["", f"**{recommendation}**"]
        lines += ["", "### Required promises"]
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
    if fields := notes.get("ownerFieldChecks"):
        lines += ["", "### Owner field checks · unverified locally"]
        lines.extend(f"- {row['label']} — {row['observable']} {row['procedure']}" for row in fields.values())
    if exclusions := notes.get("deliveryExclusions"):
        lines += ["", "### Dropped from this delivery by the owner"]
        lines.extend(f"- {key} — {check}" for key, check in exclusions.items())
    lines.extend(promise_sections(notes["changes"]))
    base = registered_links(store.project).get("statusPage")
    if base:
        lines += ["", f"[Open the build and walk]({base}walk) · [Follow the proof]({base}proof)"]
        if job and job["demo"]:
            lines += [f'[Download this build]({base}walk-build/{run["candidate"]}) · '
                      f'[Walk digest]({base}walk-digest/{store.read(notes["ref"])["walk"]}/)']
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
            replay = store.read(row["observation"]).get("reproduction", {}) if row["observation"] else {}
            if receipt := replay.get("receipt"):
                provenance += f" [Replay {receipt}]" + (f"({base}walk-check/{receipt}/)" if base else "")
            lines.append(f"- {address}{label}{row['text']}{provenance}")
    if notes["gaps"]:
        lines += ["", "### Missing links in the builder map", *(f"- {gap}" for gap in notes["gaps"])]
    return dict(proposal="\n".join(lines + rule_hits.section(store)), notices=notices)


def _holds(store, delivery):
    access = environment.access(store, delivery["revision"])
    return {key: [access[key][0], access[key][2].get("status")] if key in access else None
            for row in environment.deferred(delivery).values() for key in row["inputs"]}


def _reply(store, spec, provider, user, ref):
    accepted = chat.accepted_release(store) == ref
    request = store.read(ref)["request"] if accepted else ref
    item = store.read(request)
    reply, words, choices = chat.read_reply(store, user, ref, item)
    subject = item["subject"]
    run = current_walk(store, spec.snapshot().revision)
    notes = release_notes(store, run) if run else None
    bound = matches_offer(run, notes, subject)
    if bound and "holds" in subject:
        delivery = environment.delivery(store, run["source"])
        cursor = store.cursor()
        bound = (run["source"] == cursor.leadReturn and delivery["mission"]["plan"] == cursor.leadPlan
                 and subject["holds"] == _holds(store, delivery)
                 and not environment.grants(store, run["revision"]))
    action = next((row for row in choices if row["group"] == chat.ROUND), {})
    picked = action.get("optionId")
    text = chat.reply_text(reply, choices)
    if reply.get("words") and action.get("text") and picked != chat.REVISE:
        words = text = "\n".join(dict.fromkeys((action["text"], reply["words"])))
    # A frame is its own repair target. Only an explicit bulk choice carries item IDs.
    selected = {c["group"]: c["text"] for c in choices if c["optionId"] == "other"}
    frames = [row for row in item["ask"].get("frames", ()) if row["id"] in selected]
    if frames and picked != chat.REVISE:
        picked, text = chat.REVISE, ""
    instruction = {}
    if bound and not accepted and item["gate"] in (DEMO, "C") and text and picked in ("other", "rewalk"):
        # A plain chat answer can also name a displayed demo action such as Continue.
        choices = item["ask"]["groups"][0]["options"] if item["gate"] == DEMO and not reply.get("selections") else ()
        instruction = w3.direction(store, provider, notes, text, choices)
        picked = instruction["option"]
    elif bound and item["gate"] == DEMO and text and picked not in (chat.REVISE, "rewalk"):
        picked = chat.CHANGE
    if bound and item["gate"] == REPAIR_DECISION and picked == "other":
        picked = loop.owner_direction(store, provider, "LEAD2-REPAIR-DIRECTION",
                                 item["ask"]["groups"][0]["options"], text)["option"]
    with store.transaction():
        if ref != (store.cursor().decision or chat.accepted_release(store)):
            return
        if accepted and (not bound or not text):
            return
        if bound and item["gate"] == DEMO and (picked == "clarify" or picked == chat.CHANGE and not text):
            reason = ("Choose an option or describe what should change." if "holds" in subject
                      else "Choose Continue or describe what should change.")
            store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                        "rejected": True, "reason": reason})
            store.cursor(replace(store.cursor(), failure=reason))
            return
        if bound and picked == chat.REVISE:
            ids = set(text.replace(",", " ").split())
            targets = list(notes["items"])
            for row in frames:
                ids.add(row["id"])
                targets.append(dict(id=row["id"], observation=row["observation"],
                                    stories=[row["story"]], fixable=True))
            valid = {row["id"] for row in targets if row["fixable"]}
            if not ids or not ids <= valid:
                reason = "Choose current item IDs marked Fix these."
                store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                            "rejected": True, "reason": reason})
                store.cursor(replace(store.cursor(), failure=reason))
                return
        raw = store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
        store.cursor(replace(store.cursor(), decision=None, failure=""))
        if not bound:
            if store.cursor().state == "C":
                advance(store, "repair", raw)
        elif picked == "rebuild":
            ids = {row["id"] for row in notes["items"] if row.get("deviation")}
            _repair(store, run, notes["items"], ids, "Restore the approved plan for these deviations.")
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
        elif picked in ("build", "wait") and "holds" in subject:
            needs = sorted({row["need"] for row in environment.deferred(delivery).values()})
            reason = "Waiting for " + ", ".join(needs) + ". Say which input is available or send a new task."
            store.record("lead2_build_direction", dict(source=run["source"], revision=run["revision"],
                         option="wait", waitFor=_waiting_on(delivery), reply=raw, words=reason))
        elif item["gate"] == DEMO and picked == "continue":
            point = store.read(subject["point"])
            handoff = store.record("lead2_delivery_handoff", dict(
                covered=sorted(covered(store.read(point["source"])["mission"])),
                point=subject["point"], reply=raw, words=words, through=point["through"], candidate=point["candidate"],
                walk=point["walk"], demonstration=point["reason"], guide=point["guide"]))
            advance(store, "continue", handoff, checkin=handoff)
        elif picked == "rewalk":
            if store.cursor().state == "C":
                advance(store, "repair", raw)
            store.record("lead2_walk_target", dict(store.read(run["target"]), prior=run["ref"],
                                                   instruction=instruction, words=text))
        elif picked == chat.APPROVE and item["gate"] == "C" and not text:
            scripted = store.read(store.cursor().kickoff)["setup"].get("scriptedUser", False)
            approval = store.record("approval", {"request": ref, "subject": subject,
                "userWords": raw, "effect": "approve", "scripted": scripted})
            advance(store, "scripted" if scripted else "approve", approval)
        elif picked == chat.REVISE:
            direction = "\n".join(f"{row['id']} · {selected[row['id']]}" for row in frames)
            _repair(store, run, targets, ids, direction)
        elif text and (accepted or picked == chat.CHANGE or item["gate"] in ("C", DEMO)):
            _change(store, request, subject, raw)
        elif picked == chat.CHANGE and item["gate"] == "C":
            _offer(store, run, notes, question="What would you like to change in this app?")


def _change(store, request, subject, raw):
    cursor = store.cursor()
    receipt = store.record("approval", {
        "request": request, "subject": {**subject, "originState": cursor.state},
        "words": raw, "userWords": raw, "effect": "direct",
        "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
    })
    advance(store, "change", receipt, decision=None, failure="", requestedChange=receipt)
