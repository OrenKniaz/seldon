"""Run W3 on a disposable candidate and retain its scenario-scoped observations."""

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from seldon.lead2.build import build_brief, build_return, environment
from seldon.lead2.build.build_exit import owner_items
from seldon.lead2.common import inbox, owner_decisions, preparation, repeated_work as loop
from seldon.lead2.planning import required_proof
from seldon.lead2.store import SpecStore
from seldon.shared import desktop, gitwork, inference, rule_hits
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.schema import REFS, array, choice, obj
from seldon.shared.walk_activity import WalkStalled, artifact

from . import builder_proof, coverage, look, preview, stalls, walk_kit
from .check_results import evidence_scope, record_results, step_id
from .findings import rechecks, repair_rounds, walk_findings
from .step_log import W3StepLog
from .walk_record import finish_walk

KIND = "LEAD2-W3"
PROMPT = Path(__file__).with_name("w3_prompt.md")
GO_ON = ("These steps are still open. Try each one now. Keep the saved evidence. Leave open only what "
         "you truly cannot run here and say what stops you. If a step needs something a later delivery "
         "builds, name it and go on.")
SEVERITIES = {name.casefold(): name for name in ("Critical", "Major", "Standard", "Minor")}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _ids(values):
    if not isinstance(values, list):
        values = [values]
    return list(dict.fromkeys(value for raw in values if (value := _text(raw))))


def _actions(graph, runnable, manual):
    """One local action per approved scenario and phase, across its feature links."""
    groups, people = {}, {}
    for key, step in runnable.items():
        scenario = step["scenario"]
        if scenario not in manual and step["promise"] not in manual and not graph.nodes[scenario].get("owner_try"):
            groups.setdefault((scenario, step["phase"]), []).append(key)
    for person, walk in graph.links:
        if graph.kinds((person, walk)) == ("person", "walk"):
            people.setdefault(walk, set()).add(person)
    shared = {walk for walk, actors in people.items() if len(actors) > 1}
    checks = {a for a, b in graph.links if b in shared and graph.nodes[a]["kind"] == "check"}
    order = sorted(groups, key=lambda pair: (pair[0] not in shared, pair[0] not in checks))
    return {groups[pair][0]: groups[pair] for pair in order}


def _ledger(folder, copies=None):
    if path := artifact(folder, "findings/findings.json"):
        try:
            body = json.loads((folder / path).read_text(encoding="utf-8-sig"))
            if isinstance(body, dict):
                # Project both proof and explicit gaps without editing the tester's ledger.
                if copies:
                    for group in ("positiveProofClaims", "findings", "notTried", "ownerQuestions"):
                        for row in _rows(body, group):
                            if ids := _ids(row.get("evidenceIds")):
                                row["evidenceIds"] = list(dict.fromkeys(
                                    other for key in ids for other in copies.get(key, [key])))
                return body
        except (OSError, ValueError):
            pass
    return {}


def _rows(ledger, key):
    rows = ledger.get(key)
    return (row for row in rows if isinstance(row, dict)) if isinstance(rows, list) else ()


def everyday_conditions(graph, stories):
    # Plan surfaces are opaque IDs, not device types. A story can span several interfaces.
    return {
        "storySurfaces": {ref: graph.nodes[ref].get("surface") or None for ref in stories},
        "all": [
            "I come back after a busy week with enough records to fill a screen, several needing attention.",
            "I save and look up a long name with emoji and accents, typing it with different capitalization.",
            "I enter unusual but valid values, such as dates far from today and very large exact numbers. "
            "I compare what I entered with what I see after saving and reopening, exactly.",
        ],
        "phone": "I open the busy view at 390 × 844. What can I see and reach before scrolling? "
                 "I use the main action, refresh and check the result.",
        "web": "Using only Tab and Enter I act on a row, then continue to the next. "
               "Where is focus after the view updates and what does the next key do?",
        "cli": "I run the command again in a new terminal and use its output or saved file in my next task.",
    }


def _readonly(path, content):
    # On resume replace the generated input without writing through an old link.
    staged = path.with_suffix("." + uuid4().hex)
    staged.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    staged.chmod(0o444)
    if os.name == "nt" and not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1:
        path.chmod(0o600)
    staged.replace(path)


def _inputs(store, graph, plan, stories, runnable, dispositions, last, guide, prior, pending, request):
    refs = {step[k] for step in runnable.values() for k in ("story", "promise", "scenario") if step[k]}
    checklist = {
        "steps": runnable, "nodes": {key: graph.nodes[key] for key in sorted(refs)},
        "Local runner": {
            "Test tools": desktop.CHECK_TOOLS,
            "Owner only, untested here": last.get("ownerTry", {}),
            "startRecipe": last.get("launch_recipe", ""),
            "freshCopyGuide": guide, "demoUsers": last.get("demo_users", ""),
            "restart": "Run a script from SELDON_EVIDENCE_DIR with SELDON_PRODUCT_DIR as the app’s cwd. "
                       "Keep the original child handle, command, environment and data path for restart. "
                       "Use the supplied run-local temporary directory for disposable state.",
            "browser": "Use SELDON_WALK_KIT/browser.cjs headlessly for web pages. "
                       + desktop.DESKTOP_CHECK + " If web launch is verified, save a preview recipe to "
                       'SELDON_PREVIEW_RECIPE like {"argv":["node","app.js"],"ready":"/"}. '
                       "Use a tracked relative script, loopback only and disposable storage. "
                       "We set PORT, HOST and SELDON_DATA_DIR for the app, so use {port} and {data} "
                       "only if it takes them as arguments. Run checkPreview after saving and correct "
                       "any recipe error before returning.",
            "checkPreview": [sys.executable, "-I", "-B", preview.__file__, last["candidate"]],
        },
    }
    if plan.get("excluded"):
        checklist["On hold. Do not exercise, even in shared scenarios"] = plan["excluded"]
    if request.get("words"):
        checklist["Owner walk instruction"] = request["words"]
    if request.get("instruction", {}).get("only"):
        # Keep design context without pulling in sibling promises or the full delivery order.
        for promise in {step["promise"] for step in runnable.values()}:
            refs.update(k for k in graph.follow(promise) if graph.nodes[k]["kind"] in ("design", "interface"))
        refs.update(k for k, row in graph.nodes.items() if row.get("owner_choice"))
        graph = graph.select(refs)
        stories, plan = coverage.stories(graph), {}
    cursor = store.cursor()
    if job := last.get("mission"):
        plan = dict(plan, build_order=[row for row in plan.get("build_order", []) if row in job["build"]])
    previous = {}
    for ref in prior.get("notes", ()):
        row = store.read(ref)
        if (key := _text(row.get("finding"))).startswith("w3:") and not row.get("wrong_or_lost_result"):
            previous[key.removeprefix("w3:")] = row["reason"]
    previous.update({key.removeprefix("w3:"): row["reason"] for key, row in pending.items()
                     if not row["currentPromises"] or refs.intersection(row["currentPromises"])})
    return checklist, {
        "Kickoff": store.read(cursor.kickoff)["words"],
        "Approved plan": {"delivery": {key: plan[key] for key in ("access", "build_work", "investigations",
                          "build_order") if key in plan}, "stories": stories, "nodes": graph.nodes,
                          "links": sorted(graph.links)},
        "Everyday conditions": everyday_conditions(graph, stories),
        "Earlier findings (reuse the local ID if the same finding still occurs)": previous,
        "Owner decisions": owner_decisions.answers(store, last["revision"]),
        "Owner and environment dispositions": dispositions,
    }


def direction(store, provider, notes, words, actions, *, selection=None, demo=False, previous=None):
    options = [row["id"] for row in actions] + ["clarify"] if actions else ["rewalk", "change"]
    # At C the owner decides. Postponing or unclear words leave the card open instead of spending a walk.
    default = "clarify, which leaves the card open for a later decision" if actions else "rewalk"
    fields = dict(option=choice(*options), only=REFS, holdOnly=REFS)
    guide = ""
    if demo:
        fields.update(continuation=choice("", "now", "after-check"), condition=build_brief.STRING)
        guide = (" A selected action and the words form one answer. For Continue with a wish choose change "
                 "and continuation now. For Continue conditional on a fix choose change and after-check, "
                 "and state the observable condition. For a question, preview, refusal or distinct change "
                 "use the appropriate action and leave continuation empty. Continue alone needs no change. "
                 "Do not treat a no or uncertainty as agreement.")
    if previous is not None:
        guide += (" The owner is refining a proposed change. Choose change and retain the earlier "
                  "continuation unless their new words change it. If they want to see it themselves before "
                  "proceeding, leave continuation empty so they can decide at the new demo.")
    question = build_brief.question(
        "LEAD2-WALK-DIRECTION", obj(**fields),
        f"Default to {default}. Use a displayed action only if explicitly requested. "
        "Choose change only for a clear request to change the product. "
        "Approve explicit acceptance now, also when they add what they tried or will still try themselves. "
        "Instructions about checks or access are walk directions. If the owner limits this walk "
        "to specific checks, list their promise IDs in only. If they explicitly narrow existing "
        "holds, list the remaining access IDs in holdOnly. Otherwise use empty arrays. "
        "This never grants access." + guide,
        **{"Owner's words": words, "Displayed actions": actions, "Selection": selection,
           "Checks": {key: row["label"] for key, row in notes.get("requiredPromises", {}).items()},
           "Access": {key: row["observable"] for key, row in notes["ownerFieldChecks"].items()},
           **({"Earlier continuation": previous} if previous is not None else {})})
    def check(answer):
        if not demo:
            return
        if answer["option"] != "change":
            answer["continuation"] = ""
        if answer["continuation"] != "after-check":
            answer["condition"] = ""
        elif not answer["condition"].strip():
            raise ValueError("After-check needs an observable condition.")

    return inference.call(store, provider, question, check=check)[1]


def _selection(store, revision, last, request, scope):
    instruction = request.get("instruction", {})
    access = environment.release(store, revision)[0]
    holds = access.keys() & {key.lstrip("$") for key in instruction.get("holdOnly", ())}
    # Access IDs and evidence IDs are different namespaces, even in older deliveries
    # where an access request reused a promise ID. Only dependency links join them.
    only = {key.lstrip("$") for key in instruction.get("only", ())}
    selected = {key: step for key, step in scope.items() if not only or step["promise"] in only}
    affected = {step[field] for step in selected.values() for field in ("promise", "scenario")}
    dispositions = {key: row["reason"] for key, row in loop.limits(store, revision).items()}
    dispositions.update(dict.fromkeys(owner_items(store, revision, "drop"), "The owner dropped this from delivery."))
    dispositions.update(dict.fromkeys(owner_items(store, revision, "field"), "Owner field check."))
    reasons = [dispositions[ref] for ref in sorted(affected & dispositions.keys())]
    for key in sorted(holds or access):
        if linked := affected.intersection(last.get("dependencies", {}).get(key, ())):
            dispositions.update(dict.fromkeys(linked, "On hold for " + key))
            reasons.append(access[key]["check"])
    for key, row in environment.deferred(last).items():
        dispositions[key] = f"Needs {row['need']}: {row['progress']}"
    runnable = {key: step for key, step in selected.items()
                if step["promise"] not in dispositions and step["scenario"] not in dispositions}
    return runnable, dispositions, " · ".join(dict.fromkeys(reasons))


def walk(store, snapshot, provider, target, request, last, stories, plan, prior):
    candidate, revision = last["candidate"], snapshot.revision
    stamp = dict(target=target, candidate=candidate, revision=revision, source=request["delivery"])
    project = store.project
    folder = (Path(store.cursor().scratch) / "walk" / f"w3-{target}").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    paths = set(gitwork.paths(project, candidate))
    path = _text(last.get("fresh_copy_guide")).replace("\\", "/")
    if path not in paths:
        path = path.partition("#")[0]
    guides = [path] if (path in paths and Path(path).suffix.lower() in {".md", ".txt", ".rst"}
                       and not any(part.lower().startswith(".env") for part in Path(path).parts)) else []
    source = next((name for name in (*guides, "TRY.md", "TRY.txt", "README.md") if name in paths), "")
    blob = gitwork.git(project, "show", f"{candidate}:{source}", binary=True) if source else b""
    guide = blob.decode("utf-8").strip()
    if "w3" in {name.strip() for name in os.getenv("SELDON_OFF", "").split(",")}:
        with store.transaction():
            finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                        [], [], guide, lean=None, tier="unchecked")
        return
    graph = snapshot.graph
    active = {ref for row in stories.values() for ref in row["promises"]}
    required = required_proof.for_revision(store, snapshot, plan)
    agreed = SpecStore(store, readonly=True).snapshot(revision)
    pending, _, _ = walk_findings(store, agreed)
    required.update(p for row in pending.values() for p in row["currentPromises"] if p in active)
    due = sorted(ref for ref in required
                 if ref in active or last["outcome"] == "done" or request.get("qaNow"))
    scope = evidence_scope(graph, stories, active.union(due), target)
    runnable, dispositions, held = _selection(store, revision, last, request, scope)
    actions = _actions(graph, runnable, last.get("ownerTry", {}))
    copies = {key: group for group in actions.values() for key in group if len(group) > 1}
    duplicates = copies.keys() - actions.keys()
    reconcile_call(store)
    builder = dict(label=builder_proof.LABEL, status="unexercised", reason="No builder suite was exercised.")

    def complete(notes, frames, receipts, open_ids, *, ledger=False, try_it=None):
        manual = last.get("ownerTry", {})
        open_ids.update(key for key, step in scope.items()
                        if step["scenario"] in manual or step["promise"] in manual)
        count = len({key for _, row in receipts for key in row["evidenceIds"]} - duplicates)
        summary = f"{count} checks run"
        if not count:
            reason = "no independent witnesses recorded" if runnable else "no checks selected"
            if not runnable and held:
                reason = "all on hold — " + held
            summary += ": " + reason
        proof = store.record("lead2_lean_proof", dict(
            stamp, required=record_results(graph, due, scope, receipts, dispositions, open_ids), builder=builder,
            checksRun=count, walkSummary=summary, allHeld=bool(not runnable and held),
            ledgerPresent=ledger, tryIt=try_it))
        finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                    notes, frames, guide, lean=proof, tier="w3", workspace=workspace)

    workspace = None
    if not runnable:
        with store.transaction():
            complete([], [], [], set())
        return
    stopped = [(ref, row) for ref, _, row in store.records("lead2_w3_stall") if row["target"] == target]
    sent = [(ref, row) for ref, _, row in store.records("lead2_w3_continue") if row["target"] == target]
    follow = sent[-1][1] if sent and (not stopped or int(sent[-1][0][1:]) > int(stopped[-1][0][1:])) else None
    looked = any(row.get("look") for _, row in sent)
    retry, skip = stalls.retry(store, revision, target, [] if follow else stopped)
    if skip:
        with store.transaction():
            note = store.record("lead2_release_item", dict(stamp, kind="untested", stories=[], reason=skip))
            finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                        [note], [], guide, lean=None, tier="unchecked")
        return
    failed = {row["workspace"] for _, row in stopped}
    workspace = next((Path(row["workspace"]) for _, _, row in reversed(store.records("lead2_w3_attempt"))
                      if row["target"] == target and row["workspace"] not in failed
                      and Path(row["workspace"]).is_dir()), None)
    if workspace is None:
        workspace = Path(gitwork.admit(project, folder, candidate))
        store.record("lead2_w3_attempt", dict(stamp, workspace=str(workspace)))
    for name in ("findings", "runtime"):
        (folder / name).mkdir(exist_ok=True)
    runtime = str(folder / "runtime")
    settings = dict.fromkeys(("TMP", "TEMP", "TMPDIR"), runtime)
    browser = walk_kit.browser(store, revision, last.get("browser_checks"), folder, settings)
    settings.update(SELDON_WALK_KIT=str(walk_kit.HELPER.parent), PYTHONDONTWRITEBYTECODE="1",
                    **preparation.environment(last),
                    SELDON_WALK_CHECKLIST=str(folder / "checklist.json"),
                    SELDON_PRODUCT_DIR=str(workspace), SELDON_EVIDENCE_DIR=str(folder / "findings"),
                    SELDON_PREVIEW_RECIPE=str(folder / "preview-launch.json"),
                    SELDON_LOOK_DIR="" if looked else str(look.folder(folder)))
    reference = None
    if source:
        file = folder / ("guide" + Path(source).suffix)
        _readonly(file, blob)
        reference = dict(source=source, path=file.name)
    checklist, context = _inputs(store, graph, plan, stories, runnable, dispositions, last, reference,
                                 prior, pending, request)
    mission = last.get("mission")
    approved = store.read(mission["plan"]) if mission else plan
    commitments = coverage.commitments(agreed.graph, approved, graph, runnable)
    context["Commitments"] = commitments
    if items := rechecks(repair_rounds(store)[target], pending):
        checklist["Repairs"] = {key: store.read(ref)["reason"] for key, ref in items.items()}
    if words := inbox.asked(store, target):
        checklist["Owner asked for"] = words
    if change := inbox.build_change(store, last):
        context["Requested change"] = store.read(store.read(change)["userWords"])["words"]
    if browser:
        checklist["Local runner"]["browser"] = browser
    assigned = list(actions)
    if retry:
        context["Previous attempt"] = retry
        pending_ids = stalls.outstanding(folder, runnable, _ledger(folder, copies))
        assigned = [key for key in actions if key in pending_ids]
    elif follow:
        pending_ids = set(follow["steps"])
        assigned = [key for key in actions if key in pending_ids]
    if retry or follow and not follow.get("look"):
        checklist["steps"] = {key: runnable[key] for key in assigned}
    elif duplicates:
        checklist["steps"] = {key: step for key, step in runnable.items() if key not in duplicates}
    if claims := environment.deferred(last):
        context["External checks still owed"] = claims
    _readonly(folder / "context.json", json.dumps(context, ensure_ascii=False, indent=2))
    _readonly(folder / "walk.md", PROMPT.read_text(encoding="utf-8"))
    _readonly(folder / "checklist.json", json.dumps(stamp | checklist, ensure_ascii=False, indent=2))
    text = build_brief.STRING
    steps = array(obj(action=text, evidenceIds=REFS, witness=text))
    steps["description"] = "The shortest way for a first-time owner to get one useful result in ordinary use."
    guide_for_owner = obj(mainStory=choice("worked", "unproven", "pending"),
                          obstacle=text, steps=steps, change=text, argv=REFS, owner=text,
                          working=dict(text, description="In one everyday sentence, what did you see "
                                       "the owner could do on this build? Use only witnessed results."),
                          untested=dict(text, description="Which everyday uses remain uncertain?"))
    question = build_brief.question(KIND, obj(tryIt=guide_for_owner),
        "Walk checklist.json in your starting directory. Save a receipt per check in findings/findings.json. "
        "Read walk.md first for the verification rules and receipt format. "
        "After context loss reopen checklist.json (SELDON_WALK_CHECKLIST) and resume from the ledger. "
        "Record unavailable inputs in notTried. Approved plan in context.json is the current agreement. "
        "Kickoff and earlier owner decisions are its history. For tryIt, use the current agreement. "
        "The owner has a few minutes to try the product for the first time. "
        "What can they do to see whether it does their main job and what's missing?",
        Candidate=candidate, startRecipe=last.get("launch_recipe", ""))
    question["execution"] = dict(walkTarget=target, walk=str(folder), product=str(workspace), candidate=candidate,
                                 runtimeEnvironment=settings)
    if follow:
        if not follow.get("look"):
            question["facts"][GO_ON] = " ".join(checklist["steps"])
        question["execution"]["session"] = build_return.returned_session(store, follow["attempt"], follow.get("session"))
    if last.get("builder_test") and not (request.get("fieldOnly") and last["outcome"] != "done"):
        builder = builder_proof.replay(store, request["delivery"], last)
    log, events = folder / "steps.jsonl", W3StepLog()
    events.event(log, "walker-start", candidate=candidate, checklist="checklist.json")

    def unchanged():
        return not gitwork.git(workspace, "diff", "--name-only", candidate, "--")

    def stopped_walk(diagnosis, diagnostics, clean, ledger):
        item, count = f"w3:{target}", len(stopped) + 1
        reason = diagnosis["reason"]
        progress = stalls.progress(folder, paths, workspace, ledger, diagnosis, runnable, stopped)
        findings = folder / "findings"
        # Never promote observations made on an edited copy to the clean retry.
        if not clean:
            findings = findings.rename(folder / f"stalled-{uuid4().hex}")
            if (recipe := folder / "preview-launch.json").is_file():
                recipe.replace(findings / "preview-launch.json")
        ref = store.record("lead2_w3_stall", dict(stamp, workspace=str(workspace), evidence=str(findings),
                           diagnostics=diagnostics, cleanupVerified=True, reason=reason, **progress))
        loop.record(store, revision, ref, [item], {}, tried="Walk the post-build candidate.",
                    failed={item: reason})
        rule_hits.hit(store, "walk-" + diagnosis["limit"], item, count,
                      "ask-owner" if progress["ask"] else "retry-walk", ref)
        events.event(log, "walker-stalled", attempt=count, reason=reason)

    continuing = False

    def publish(source, answer):
        nonlocal continuing
        events.event(log, "walker-returned", answer=source)
        clean = unchanged()
        ledger = _ledger(folder, copies) if clean else {}
        if retry and clean:
            missing = actions.keys() & stalls.outstanding(folder, runnable, ledger, previous=retry["partialLedger"])
            if missing:
                reason = f"{len(missing)} steps still need a check or an updated reason they cannot run."
                return stopped_walk(dict(limit="incomplete", reason=reason), source, clean, ledger)
        if ledger:
            # Challenge each reason once. After that only a step nobody has touched goes back.
            asked = {key for _, row in sent for key in row["steps"]}
            pending_ids = (stalls.outstanding(folder, runnable, ledger, previous=ledger) - asked
                           | stalls.outstanding(folder, runnable, ledger, previous={}))
            remaining = [key for key in assigned if key in pending_ids]
            # An owner note sends the next turn to planning. Publish this evidence first.
            if remaining and (not sent or len(remaining) < len(assigned)) and not inbox.unread(store):
                store.record("lead2_w3_continue", dict(stamp, attempt=store.read(source)["attempt"],
                                                       session=question["execution"].get("session"), steps=remaining))
                continuing = True
                return
            if not looked and look.recorded(folder) and not inbox.unread(store):
                store.record("lead2_w3_continue", dict(stamp, attempt=store.read(source)["attempt"], steps=[], look=True,
                                                       session=question["execution"].get("session"), answer=source))
                continuing = True
                return
        if not ledger:
            reason = ("The walker did not return an evidence ledger." if clean else
                      "The walker changed tracked product files. Its evidence was discarded.")
            notes = [store.record("lead2_release_item", dict(stamp, kind="untested", stories=[], reason=reason))]
            finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                        notes, [], guide, lean=None, tier="unchecked")
            events.event(log, "result", ledgerPresent=False, reason=reason)
            return
        notes, frames, receipts, open_ids = _publish(
            store, stamp, folder, ledger, runnable, paths, commitments)
        if browser:
            notes.append(store.record("lead2_release_item", dict(stamp, kind="untested", stories=[], reason=browser)))
        if not due:
            notes.append(store.record("lead2_release_item", dict(
                stamp, kind="untested", stories=[], reason="No required promises were selected for this walk.")))
        complete(notes, frames, receipts, open_ids, ledger=True, try_it=answer.get("tryIt"))
        events.event(log, "result", ledgerPresent=True, findings=len(notes), witnesses=len(receipts))

    if follow and follow.get("look"):
        before = follow["answer"]
        seen = look.remarks(store, provider, stamp, folder, settings)
        if not seen:
            with store.transaction():
                publish(before, store.read(before)["answer"])
            events.flush()
            return stalls.dispose(store, workspace, target)
        question["facts"][look.CHECK] = seen

    try:
        recovered, completed = inference.completed_call(store, target, KIND, candidate) or (None, None)
        try:
            inference.call(store, provider, recovered or question, completed=completed,
                           normalise=build_brief.normalise, consume=publish)
        except WalkStalled as stall:
            if not (stall.cleanup_verified and stall.session and stall.diagnosis["limit"] == "silence"
                    and unchanged() and (ledger := _ledger(folder, copies))
                    and not actions.keys() & stalls.outstanding(folder, runnable, ledger, previous={})):
                raise
            # Every action has proof or an explicit gap. The owner still needs the actual answer.
            question["execution"]["session"] = stall.session
            question["prompt"] = "Return just the final tryIt answer from findings/findings.json now. Do no more checks."
            question["facts"].pop(GO_ON, None)
            inference.call(store, provider, question, normalise=build_brief.normalise, consume=publish)
    except WalkStalled as error:
        if follow and follow.get("look") and error.cleanup_verified:
            # The walk itself was finished. A stop while checking remarks takes nothing away from it.
            with store.transaction():
                publish(before, store.read(before)["answer"])
            return stalls.dispose(store, workspace, target)
        item, count = f"w3:{target}", len(stopped) + 1
        rule = "walk-" + error.diagnosis["limit"]
        if not error.cleanup_verified:
            rule_hits.hit(store, rule, item, count, "pause-for-cleanup", target)
            raise UncertainCleanup(f"Verify walker cleanup using {error.diagnostics} before resuming.") from error
        findings = folder / "findings"
        if findings.resolve() != findings:
            rule_hits.hit(store, rule, item, count, "restore-evidence-directory", target)
            raise UncertainCleanup(f"Restore the walker evidence directory before resuming: {findings}")
        clean = unchanged()
        with store.transaction():
            stopped_walk(error.diagnosis, error.diagnostics, clean, _ledger(folder, copies) if clean else {})
    finally:
        events.flush()
    if not continuing:
        stalls.dispose(store, workspace, target)


def _publish(store, stamp, folder, ledger, scope, paths, commitments):
    notes, frames, receipts, open_ids = [], [], [], set()

    def steps(raw):
        return [key for key in _ids(raw.get("evidenceIds")) if key in scope]

    def tracked(raw, field):
        return [path for name in _ids(raw.get(field)) if (path := Path(name).as_posix()) in paths
                and not any(part.lower().startswith(".env") for part in Path(path).parts)]

    for group, field in (("positiveProofClaims", "witness"), ("findings", "replayPath")):
        failed = group == "findings"
        for raw in _rows(ledger, group):
            reason = _text(raw.get("symptom" if failed else "claim"))
            key = _text(raw.get("id"))
            if not reason or failed and not key:
                continue
            keys = steps(raw)
            if raw.get("evidenceIds") and not keys:
                continue
            deviation = str(raw.get("deviation")).strip().lower() == "true"
            commitment = _text(raw.get("commitment"))
            if failed and (deviation or commitment) and commitment not in commitments["due"]:
                if commitment not in commitments["later"]:
                    notes.append(store.record("lead2_release_item", dict(
                        stamp, kind="untested", stories=[],
                        reason=f"No current commitment identified for the reported departure — {reason}")))
                continue
            identities = [step_id(scope[k]) for k in keys]
            ids = sorted({scope[key]["scenario"] for key in keys})
            promised = sorted({scope[key]["promise"] for key in keys})
            linked = sorted({scope[key]["story"] for key in keys if scope[key]["story"]})
            file = artifact(folder, raw.get(field))
            severity = SEVERITIES.get(_text(raw.get("severity")).casefold())
            must_fix = str(raw.get("mustFix")).strip().lower()
            small = failed and must_fix == "false"
            receipt = None
            if file:
                try:
                    identity = (folder / file).stat().st_ino
                except OSError:
                    file = None
            if file:
                row = dict(stamp, scenarioIds=ids, evidenceIds=keys, file=file, failed=failed,
                           steps=identities,
                           reason=reason, severity=severity, modules=tracked(raw, "modules"),
                           tests=tracked(raw, "tests"))
                if failed and must_fix in {"true", "false"}:
                    row["mustFix"] = must_fix == "true"
                if not failed and keys and raw.get("rechecked"):
                    row["rechecked"] = _ids(raw["rechecked"])
                receipt = store.record("lead2_w3_witness", row)
                receipts.append((receipt, dict(row, identity=identity)))
            if failed:
                expected = _text(raw.get("expected"))
                detail = f"{reason} Expected: {expected}" if expected else reason
                if small:
                    detail = "Small fault · " + detail
                notes.append(store.record("lead2_release_item", dict(
                    stamp, finding=f"w3:{key}", kind="rough", stories=linked, promises=promised, scenarioIds=ids,
                    steps=identities, deviation=deviation, commitment=commitment,
                    reason=detail, outcome="broken" if receipt else "can't-test-here",
                    mustFix=must_fix == "true",
                    wrong_or_lost_result=bool(receipt and must_fix == "true"),
                    reproduction=dict(receipt=receipt, file=file, expected=expected, observed=reason,
                                      candidate=stamp["candidate"], severity=severity, evidenceDir=str(folder),
                                      actions=[f"See the retained replay at {folder / file}."] if file else []),
                )))
            screenshots = _ids(raw.get("screenshots"))
            if not failed and file and file.lower().endswith(".png") and file not in screenshots:
                screenshots.append(file)
            for name in screenshots:
                if (shot := artifact(folder, name)) and shot.lower().endswith(".png"):
                    frames.append(store.record("lead2_walk_evidence", dict(
                        stamp, kind="visual", reason=reason, stories=linked, promises=promised,
                        artifact=f"{folder.name}/{shot}", outcome="broken" if failed else "works")))
    for group in ("notTried", "ownerQuestions"):
        question = group == "ownerQuestions"
        entries = ledger.get(group) or []
        for entry in entries if isinstance(entries, list) else [entries]:
            raw = entry if isinstance(entry, dict) else {"reason": entry}
            keys = steps(raw)
            open_ids.update(keys)
            labels = [scope[key]["label"] for key in keys] or _ids(raw.get("scenarioIds"))
            detail = _text(raw.get("question") or raw.get("reason"))
            reason = " — ".join(filter(None, [*labels, detail])) or json.dumps(entry, ensure_ascii=False)
            notes.append(store.record("lead2_release_item", dict(
                stamp, kind="rough" if question else "untested", ownerQuestion=question,
                stories=sorted({scope[k]["story"] for k in keys if scope[k]["story"]}), reason=reason)))
    return notes, frames, receipts, open_ids
