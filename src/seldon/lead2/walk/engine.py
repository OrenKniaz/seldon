"""C15/C16/C26: independently walk the stories and offer the owner's release decision."""

from dataclasses import replace

from seldon.shared import gitwork, owner_cards, rule_hits
from seldon.shared.processes import UncertainCleanup
from seldon.shared.states import ACCEPTED_RELEASE, advance
from seldon.lead2.build import environment, outcomes
from seldon.lead2.common import chat, disk, inbox, preparation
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
    history, escalated, answered_ids = loop.work_guard(store, run["revision"], (row["id"] for row in items))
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
                ("rewalk", "Check again", "Check the app again once the obstacle is gone."),
                (chat.CHANGE, "Revise the plan", "Describe the change for review.")))
    if cursor.state == "C":
        return _offer(store, run, notes)
    if not run["final"]:
        job = delivery["mission"]
        if pending := pending_continuation(store, job):
            checks = notes["requiredPromises"]
            if (pending["revision"] == run["revision"] and pending["promises"]
                    and all(checks.get(key, {}).get("status") == "passed" and checks[key].get("receipt")
                            for key in pending["promises"])
                    and not any(item.get("deviation") for item in notes["items"])):
                with store.transaction():
                    point = demo_point(store, run, notes, job)
                    raw = store.read(pending["change"])["userWords"]
                    handoff = continue_handoff(store, point, raw, store.read(raw)["words"])
                    return advance(store, "continue", handoff, checkin=handoff)
        position = job["through"]
        order = store.read(cursor.leadPlan)["build_order"]
        wave = wave_number(position, order[position - 1])
        upcoming = job.get("following", position + 1)
        following = wave_number(upcoming, order[upcoming - 1])
        question = (f"Finish build {wave} and start build {following}?" if notes["recommendAccept"]
                    else f"Build {wave} still needs checks. What should we do next?")
        return _offer(store, run, notes, gate=DEMO, question=question, options=chat.options(
            ("continue", "Continue", "Keep this build and start the next agreed delivery."),
            ("rewalk", "Check again", "Have the reviewer check this build again."),
            (chat.CHANGE, "Change the app", "Describe the change for review."),
            ("stop", "Stop here", "Keep this build and end the run.")))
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
        return notes.get("walkSummary") or "No independent check was recorded."


def _advance_offer(store, delivery, debts, waiting):
    job = delivery["mission"]
    names = ", ".join(sorted({row["need"] for row in debts.values()}))
    count = "1 outcome waits" if len(debts) == 1 else f"{len(debts)} outcomes wait"
    question = f"{count} for {names}. "
    if waiting:
        return question + "Use the access request when ready, or choose another action.", chat.options(
            ("rewalk", "Check again", "Check again with the same access."),
            (chat.CHANGE, "Change the plan", "Describe the change for review."),
            ("stop", "Stop here", "Keep the current build and end the run."))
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
        close = ("continue", "Move on with checks still open", "Start the next stage with the work that’s ready.")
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
        at_release = store.cursor().state == "C"
        items = [row for row in targets if row["id"] in ids]
        ref = store.record("lead2_walk_repair", {
            "target": run["target"], "revision": run["revision"], "prior": run["ref"],
            **({"threshold": threshold} if threshold is not None else {}),
            "stories": sorted({story for row in items for story in row["stories"]}),
            "observations": {row["id"]: row["observation"] for row in items},
            "candidate": run["candidate"],
            "direction": direction or "Fix the selected items in one batch. Keep other behavior working.",
        })
        for key, count in sorted((withheld or {}).items()):
            rule_hits.hit(store, "repair-attempts", key, count, "assign-other-findings-first", ref)
        if at_release:
            advance(store, "repair", ref)
        advance(store, "repair", ref)


def _partial(store, run, notes, guide, job):
    snapshot = SpecStore(store, readonly=True).snapshot(run["revision"])
    if job:
        snapshot, _ = scope(snapshot, store.read(job["plan"]), job)
    seen, missing = {}, {}
    unconfirmed = False
    for ref, row in notes["requiredPromises"].items():
        if ref not in snapshot.graph.nodes:
            continue
        title = snapshot.graph.nodes[ref].get("title") or row["label"]
        states = {step["status"] for step in row["scenarios"].values()}
        unconfirmed |= "open" in states
        if row["status"] == "passed" or "proven" in states:
            seen[title] = row["status"] == "passed"
        if row["status"] == "unexercised" or "unexercised" in states:
            missing[title] = None
    if seen and not notes.get("mainStoryProven"):
        if working := guide.get("working"):
            yield "Seen working · " + working
        else:
            label = "Seen working" if all(seen.values()) else "Seen working in part"
            yield label + " · " + " · ".join(seen)
            missing = [title for title in missing if title not in seen]
    if untested := guide.get("untested") or " · ".join(missing):
        yield "Still untested · " + untested
    elif unconfirmed:
        yield "Some steps remain unconfirmed. See Details."


def first_card(store, run, notes):
    delivery = environment.delivery(store, run["source"])
    lead, follow = [], []
    guide = notes.get("tryIt", {})
    job = delivery.get("mission") or {}
    items = [row for row in notes["items"] if row["section"] != "history"]
    gaps = [row for row in items if row["section"] == "untested"]
    checks = notes.get("requiredPromises", {}).values()
    incomplete = any(row["status"] != "passed" for row in checks)
    proof = []
    if notes.get("mainStoryProven"):
        proof.append("The main task worked from start to finish.")
    if notes.get("checksRun") and (incomplete or gaps or guide.get("untested")):
        proof.extend(_partial(store, run, notes, guide, job))
    if notes.get("mainStoryProven") is False:
        reason = guide.get("obstacle") if guide.get("mainStory") == "unproven" else ""
        lead.append("Main task still unproven · " + (reason or "The walk did not confirm every step."))
    for row in items:
        if row.get("deviation"):
            lead.append("Plan deviation — " + row["text"])
        elif row.get("mustFix"):
            lead.append("Needs fixing · " + (row["symptom"] or row["text"]))
    if any(row["status"] == "failed" for row in checks):
        lead.extend(proof)
    else:
        lead[:0] = proof
    if notes.get("tier") == "unchecked":
        gap = gaps[0]["text"] if gaps else "No independent walk was recorded."
        lead.append("Checks unverified — " + gap)
    elif notes.get("checksRun") == 0:
        lead.append(notes["walkSummary"])
    elif not guide:
        if notes["recommendAccept"]:
            lead.append("Checks passed.")
        elif not checks or incomplete:
            lead.append("The check of the main task is incomplete.")
    if notes.get("builderTest", {}).get("status") == "failed":
        lead.append("The builder’s own checks failed. See details before accepting.")
    if notes.get("checksRun"):
        for row in delivery.get("outcomes", {}).values():
            if row["status"] == "blocked":
                lead.append("Still blocked · " + row["label"])
    if run.get("launch"):
        start = "Choose Open this build on the Walk page. It uses temporary data."
    elif run.get("command"):
        start = "In a clean download, run in PowerShell · " + run["command"]
    elif run.get("guide_text"):
        start = "No verified quick start. See the setup guide in Details."
    else:
        start = "No opening instructions were verified."
    steps = [f"{number}. {step['action']}" for number, step in enumerate(guide.get("steps", ()), 1)]
    if guide.get("owner"):
        follow.append("Only you can check · " + guide["owner"])
    else:
        deferred = environment.deferred(delivery)
        inputs = {ref for row in deferred.values() for ref in row["inputs"]}
        for key, check in notes["ownerFieldChecks"].items():
            if key in deferred or key not in inputs:
                task = " · ".join(filter(None, (check["observable"], check["procedure"])))
                follow.append("For you to check · " + task)
    labels = {"verified": "Fix verified", "open": "Still present",
              "unverified": "Reported earlier, not checked again"}
    prominent = {row["id"] for row in items if row.get("mustFix") or row.get("deviation")}
    for key, result in notes["repairs"].items():
        if key in prominent:
            continue
        label = labels[result["status"]]
        if result.get("earlierCandidate"):
            label = "Fix passed an earlier check but is unconfirmed in this version"
        follow.append(label + " · " + result["text"])
    for row in items:
        if row["section"] == "questions":
            follow.append(row["text"])
    for row in items:
        if row["id"] in notes["repairs"]:
            continue
        if row["section"] == "weaker" and not row.get("mustFix") and not row.get("deviation"):
            label = "To fix" if row["fixable"] else "Known issue"
            follow.append(label + " · " + (row.get("symptom") or row["text"]))
    follow.extend(promise_notices(notes["changes"]))
    if job.get("on_hold"):
        follow.append("Still on hold · " + " · ".join(job["on_hold"].values()))
    pages = next((row for _, _, row in reversed(store.records("lead2_project_pages"))
                  if row["revision"] <= run["revision"]), None)
    if pages and pages["notice"]:
        follow.append(pages["notice"])
    return dict(lead=[*lead, start], steps=steps, notes=follow)


def _offer(store, run, notes, gate="C", options=None, question="How should we continue?",
           repair_ids=None, threshold=None, counts=None, rule_request=None, waiting=False):
    choices = options or chat.options(
        (chat.APPROVE, "Accept this build", "Accept the walked build with these release notes."),
        (chat.CHANGE, "Change the app", "Describe what should change."),
        ("stop", "Stop here", "End with the current build."))
    if gate == "C" and any(item["fixable"] for item in notes["items"]):
        choices.insert(-1, chat.FIX.copy())
    qualified = gate == "C" and notes.get("recommendAccept") is False
    if qualified:
        choices = [option for option in choices if option["id"] != chat.APPROVE] + [
            dict(option, label="Accept anyway") for option in choices if option["id"] == chat.APPROVE
        ]
    details, deferred, built = {}, {}, {}
    try_first = qualified and notes["recommendTry"]
    if gate in (DEMO, "C"):
        delivery = environment.delivery(store, run["source"])
        difference = notes.get("tryIt", {}).get("change")
        if difference and notes.get("checksRun") and (change := inbox.build_change(store, delivery)):
            built[change] = difference
        deferred = environment.deferred(delivery)
        if deferred:
            question, choices = _advance_offer(store, delivery, deferred, waiting)
        if any(item.get("deviation") for item in notes["items"]):
            question = "Keep the changes to the plan or rebuild?"
            keep = "Keep and continue" if gate == DEMO else "Keep and accept anyway"
            choices = [dict(option, label=keep) if option["id"] in ("continue", chat.APPROVE) else option
                       for option in choices]
            choices[:0] = chat.options(("rebuild", "Rebuild to plan", "Return these deviations to the builder."))
        elif gate == DEMO and not deferred and not notes["recommendAccept"] and not notes.get("allHeld"):
            if any(row["fixable"] for row in notes["items"]):
                choices.insert(0, chat.FIX.copy())
            else:
                choices.sort(key=lambda option: option["id"] != "rewalk")
        elif try_first and not deferred:
            question = "Try it before deciding. What would you like to do next?"
        elif qualified and not deferred and any(row.get("mustFix") and row["fixable"]
                                               and row["section"] != "history" for row in notes["items"]):
            choices.sort(key=lambda option: option["id"] != chat.REVISE)
    frames = filmstrip.frames(store, run) if gate in ("C", DEMO) and owner_cards.enabled_for(store) else []
    if frames:
        details["frames"] = frames
    groups = [chat.group(chat.ROUND, question, choices), *filmstrip.groups(frames)]
    if waiting or try_first or (gate == DEMO and not deferred and notes.get("allHeld")
                   and groups[0]["default"] == "continue"):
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
            bound_findings["point"] = demo_point(store, run, notes, job)
        summary = release_summary(store, run, notes, detail=gate not in (DEMO, "C"))
        proposal = summary["proposal"]
        details["notices"] = summary["notices"]
        if repair_ids:
            proposal = loop.owner_history(store, run["revision"], repair_ids, proposal, work=True)
        ref = chat.request(store, gate, run["revision"], groups,
                           proposal=proposal, summary="Try this build" if gate == DEMO else "Release notes",
                           candidate=run["candidate"], walk=run["ref"], release=notes["ref"],
                           details=details, built=built, **bound_findings)
        if ref:
            for key, count in sorted((counts or {}).items()):
                rule_hits.hit(store, "repair-attempts", key, count, "ask-owner", run["ref"], request=ref)


def release_summary(store, run, notes, *, detail=False, findings=()):
    from seldon.lead2.pages.status_page import registered_links
    from seldon.lead2.pages.timing import walk_calls

    notices = [line for part in first_card(store, run, notes).values() for line in part]
    notices.extend(findings)
    delivery = environment.delivery(store, run["source"])
    job = delivery.get("mission")
    if job and (pending := pending_continuation(store, job)):
        notices.append("Continue is waiting for independent confirmation: " + pending["condition"])
    directed = [row["reason"] for _, _, row in store.records("lead2_directed_scope")
                if row["subject"]["lead2_revision"] == run["revision"]]
    if directed:
        notices.append("Included in the plan · " + directed[-1])
    if messages := [row["text"] for _, _, row in store.records("lead2_direction_notice")
                    if row["revision"] == run["revision"]]:
        notices.append(messages[-1])
    summary = {"notices": notices}
    if run.get("launch"):
        summary["preview"] = "walk"
    if not detail:
        return dict(summary, proposal="\n".join(notices))
    lines = [f"Build `{notes['candidate']}` · plan version {notes['revision']}"]
    lines.extend(f"Checker · {call}" for call in walk_calls(store, run["target"]))
    if branch := delivery.get("branch"):
        lines.append(f"Build branch · `{branch}`")
    if job and job["demo"]:
        lines += ["", f'### Demonstration · {job["demo"]}', f'Walk {store.read(notes["ref"])["walk"]} · {run["tier"]}']
    if run["guide_text"]:
        lines += ["", f'From the project, run `git worktree add --detach demo-{run["candidate"][:10]} '
                  f'{run["candidate"]}`. In `demo-{run["candidate"][:10]}` follow this guide:',
                  "", run["guide_text"]]
    elif not run["launch"]:
        lines += ["", "No launch instructions were verified for this build."]
    if job and job["future"]:
        lines += ["", "Future deliveries: " + " · ".join(job["future"])]
    if notes.get("tier") == "unchecked":
        lines += ["", "**Post-build QA · unchecked**"]
    if "requiredPromises" in notes:
        recommendation = ("Try this build before deciding." if notes["recommendTry"] else
                          "Seldon recommends accepting this build." if notes["recommendAccept"] else
                          "Seldon recommends resolving the outstanding release evidence before accepting.")
        if run["final"]:
            lines += ["", f"**{recommendation}**"]
        lines += ["", "### Required promises"]
        shown = {row["receipt"] for row in notes["requiredPromises"].values()}
        for row in notes["requiredPromises"].values():
            status = "passed:" if row["status"] == "passed" else f"**{row['status']}** ·"
            result_ref = row.get("resultReceipt", row["receipt"])
            receipt = f" [{result_ref}]" if result_ref else ""
            lines.append(f"- {row['label']} · {status} {row['reason']}{receipt}")
            for key, scenario in row.get("scenarios", {}).items():
                witness = f" [{scenario['receipt']}]" if scenario["receipt"] else ""
                lines.append(f"  - {scenario['label']} [{key}] · {scenario['status']}{witness}")
                if scenario["receipt"] not in shown and scenario.get("reason"):
                    lines.append("    " + scenario["reason"])
                    shown.add(scenario["receipt"])
            if (checker := row.get("check")) and checker["receipt"]:
                lines.append(f"  - Independent check · {checker['status']} · "
                             f"{checker['reason']} [{checker['receipt']}]")
        builder = notes["builderTest"]
        lines += ["", f"**{builder['label']}** · {builder['status']} {builder.get('reason', '')}".rstrip()]
    if fields := notes.get("ownerFieldChecks"):
        lines += ["", "### Owner field checks · unverified locally"]
        lines.extend(f"- {row['label']} — {row['observable']} {row['procedure']}".rstrip()
                     for row in fields.values())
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
                revision = f" · plan version {row['revision']}" if row["revision"] is not None else ""
                provenance = f" ({candidate}{revision})"
            label = f"{row['label']} · " if section == "history" else ""
            address = f"{row['id']} · " if row["observation"] else ""
            replay = store.read(row["observation"]).get("reproduction", {}) if row["observation"] else {}
            if receipt := replay.get("receipt"):
                provenance += f" [Replay {receipt}]" + (f"({base}walk-check/{receipt}/)" if base else "")
            lines.append(f"- {address}{label}{row['text']}{provenance}")
    if notes["gaps"]:
        lines += ["", "### Missing links in the builder map", *(f"- {gap}" for gap in notes["gaps"])]
    return dict(summary, proposal="\n".join(lines + rule_hits.section(store)))


def _holds(store, delivery):
    access = environment.access(store, delivery["revision"])
    return {key: [access[key][0], access[key][2].get("status")] if key in access else None
            for row in environment.deferred(delivery).values() for key in row["inputs"]}


def _selected_repairs(store, provider, notes, frames, action, reply):
    targets = [row for row in notes["items"] if row["fixable"]]
    names = {row["id"]: row["symptom"] or row["text"] for row in targets}
    ids = set(names) if not frames else set()
    directions = []
    # The widget sends exact handles. Only the model interprets prose.
    pick, words = "", ""
    if action.get("optionId") in (chat.REVISE, "other"):
        pick, words = action["text"], reply.get("words", "")
    handles = set((pick or words).replace(",", " ").split())
    if handles and handles <= names.keys():
        ids = handles
        if pick and words:
            directions.append(words)
    elif names and (pick or words):
        text = "\n".join(dict.fromkeys(filter(None, (pick, words))))
        answer = loop.owner_direction(store, provider, "LEAD2-REPAIR-DIRECTION",
                                      [chat.FIX], text, work_ids=names)
        if answer["option"] != chat.REVISE or not answer["work_ids"]:
            return None
        ids = set(answer["work_ids"])
        directions.append(text)
    for row in frames:
        ids.add(row["id"])
        targets.append(dict(id=row["id"], observation=row["observation"], stories=[row["story"]]))
        directions.append(f"{row['id']} · {row['text']}")
    if ids:
        return targets, ids, "\n".join(directions)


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
    # A frame is its own repair target, never an implicit request for every listed fix.
    selected = {c["group"]: c["text"] for c in choices if c["optionId"] == "other"}
    frames = [dict(row, text=selected[row["id"]]) for row in item["ask"].get("frames", ())
              if row["id"] in selected]
    if frames and picked != chat.REVISE:
        picked, text = chat.REVISE, ""
    instruction = {}
    final = item["gate"] == "C"
    if bound and not accepted and text and (
            item["gate"] in (DEMO, "C") and picked in ("other", "rewalk")
            or item["gate"] == DEMO and picked == "continue" or final and picked == chat.APPROVE):
        # Words can name a displayed action such as Continue, or accept with a remark at C.
        choices = item["ask"]["groups"][0]["options"] if final or picked == "continue" or not reply.get("selections") else ()
        if final:
            choices = [*choices, *chat.options(("rewalk", "Check again", "Have the reviewer check this build again."))]
        instruction = w3.direction(store, provider, notes, text, choices,
                                   selection=picked, demo=item["gate"] == DEMO and bool(choices))
        picked = instruction["option"]
    if bound and picked == chat.REVISE:
        repairs = _selected_repairs(store, provider, notes, frames, action, reply)
    if bound and item["gate"] == REPAIR_DECISION and picked == "other":
        picked = loop.owner_direction(store, provider, "LEAD2-REPAIR-DIRECTION",
                                 item["ask"]["groups"][0]["options"], text)["option"]
    with store.transaction():
        if ref != (store.cursor().decision or chat.accepted_release(store)):
            return
        if accepted and (not bound or not text):
            return
        reason = ""
        if bound and picked == chat.REVISE and not repairs:
            reason = "Which listed faults should I fix? Describe them or choose Fix without a note for all."
        elif bound and (picked == "clarify" or item["gate"] == DEMO and picked == chat.CHANGE and not text):
            reason = ("Choose an option or describe what should change." if final or "holds" in subject
                      else "Choose Continue or describe what should change.")
        if reason:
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
            if picked in {"release-notes", "field"}:
                store.record("lead2_repair_disposition", {
                    "revision": run["revision"], "findings": ids, "ownerReply": raw,
                })
                if picked == "field":
                    loop.defer(store, run["revision"], raw,
                               {row["id"]: row["text"] for row in notes["items"] if row["id"] in ids}, field=True)
            elif picked == "fix-now":
                _repair(store, run, notes["items"], ids, text, threshold=subject.get("threshold", []))
            else:
                _offer(store, run, notes, gate=REPAIR_DECISION, repair_ids=ids, threshold=subject.get("threshold"),
                       options=item["ask"]["groups"][0]["options"],
                       rule_request=subject.get("ruleRequest", request), question="How should Seldon handle these findings?")
        elif picked in ("build", "wait") and "holds" in subject:
            _offer(store, run, notes, gate=item["gate"], waiting=True)
        elif item["gate"] == DEMO and picked == "continue":
            handoff = continue_handoff(store, subject["point"], raw, words)
            advance(store, "continue", handoff, checkin=handoff)
        elif picked == "rewalk":
            if store.cursor().state == "C":
                advance(store, "repair", raw)
            store.record("lead2_walk_target", dict(store.read(run["target"]), prior=run["ref"],
                                                   instruction=instruction, words=text))
        elif picked == chat.APPROVE and final and (not text or instruction):
            scripted = store.read(store.cursor().kickoff)["setup"].get("scriptedUser", False)
            approval = store.record("approval", {"request": ref, "subject": subject,
                "userWords": raw, "effect": "approve", "scripted": scripted})
            advance(store, "scripted" if scripted else "approve", approval)
        elif picked == chat.REVISE:
            targets, ids, direction = repairs
            _repair(store, run, targets, ids, direction, threshold=sorted(ids))
        elif text and (accepted or picked == chat.CHANGE or item["gate"] in ("C", DEMO)):
            _change(store, request, subject, raw, instruction)
        elif picked == chat.CHANGE and item["gate"] == "C":
            _offer(store, run, notes, question="What would you like to change in this app?")


def _change(store, request, subject, raw, instruction):
    cursor = store.cursor()
    receipt = store.record("approval", {
        "request": request, "subject": {**subject, "originState": cursor.state},
        "words": raw, "userWords": raw, "effect": "direct",
        "continuation": instruction.get("continuation", ""), "condition": instruction.get("condition", ""),
        "scripted": store.read(cursor.kickoff)["setup"].get("scriptedUser", False),
    })
    advance(store, "change", receipt, decision=None, failure="", requestedChange=receipt)


def continue_handoff(store, point_ref, raw, words):
    point = store.read(point_ref)
    return store.record("lead2_delivery_handoff", dict(
        covered=sorted(covered(store.read(point["source"])["mission"])),
        point=point_ref, reply=raw, words=words, through=point["through"], candidate=point["candidate"],
        walk=point["walk"], demonstration=point["reason"], guide=point["guide"]))


def demo_point(store, run, notes, job):
    passed = bool(notes.get("requiredPromises") and notes.get("recommendAccept")
                  and (run["launch"] or run["guide_text"]))
    result = "passed" if passed else "not fully verified"
    return store.record("lead2_demo_point", dict(
        delivery=job["destination"], outcome=job["demo"], plan=job["plan"], through=job["through"],
        revision=run["revision"], candidate=run["candidate"], walk=run["ref"], source=run["source"],
        launch=run["launch"], guide=run["guide_text"], passed=passed, stories=list(run["stories"]),
        reason=f'{job["demo"]} · {result} on walk {run["ref"]}'))


def pending_continuation(store, job):
    for ref, _, row in reversed(store.records("lead2_demo_continuation")):
        point = store.read(row["point"])
        old, new = point["through"], job["through"]
        if wave_number(old, store.read(point["plan"])["build_order"][old - 1]) == wave_number(
                new, store.read(job["plan"])["build_order"][new - 1]):
            # A new change direction supersedes the previous instruction; rechecks and repairs retain it.
            if not any(int(answer[1:]) > int(ref[1:]) and reply.get("subject", {}).get("originState") == "L2-WALK"
                       for answer, _, reply in store.records("approval")):
                return row
            return None
