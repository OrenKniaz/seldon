"""C14/C15/C26: explore interactions and replay owner-visible defects."""

from functools import cache
from pathlib import Path

from seldon.lead2.build.build_brief import STRING, question
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.build import environment
from seldon.lead2.common import work_marks
from seldon.lead2.store import SpecStore
from seldon.shared import gitwork, inference, rule_hits
from seldon.shared.decisions import Waiting
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.shared.walk_activity import WalkStalled
from . import hunt_replay, hunt_sequences, stalls, walk_digest

KIND = "LEAD2-HUNT"
TURN = obj(**loop.RETURN_FIELDS, note=STRING, probes=array(obj(
    executable=TEXT, arguments=REFS, files=REFS, reason=TEXT, expected=TEXT, observed=TEXT,
    actions=REFS, promises=REFS, related_findings=REFS,
    severity=choice("Critical", "Major", "Standard", "Minor"),
)), questions=array(obj(reason=TEXT)), sequences=hunt_sequences.ANSWERS)
BRIEF = """Map owner-visible defects across everyday journeys and their interactions. Start the product
in this checkout using its normal instructions, then exercise it with disposable local data.
Choose your own probes, especially where everyday actions interact through shared state.
Also attempt the named sequences wherever the app supports them. Link each attempted sequence
to its entry in probes by zero-based index. An ordinary app error during normal use is a defect
even when the exact desired response is unspecified. Save a replay that checks the action returns
normally. For example, if a competing save crashes, replay the crash even if the owner has yet to
choose a conflict policy. Use owner question for an error-free policy choice, or not applicable
when the app lacks the capability.
If setup prevents you from saving a replay, leave the sequence unanswered and describe the limitation.
Use null for the probe index when reporting not applicable or an owner question.
The checkout omits builder verification files. Investigate the behavior the owner encounters in the app.
Use a headless browser for behavior a person needs to see. Leave product files untouched.

Give each observed defect and useful passing regression check its expected and actual result,
steps, impact, and an ordinary
runnable replay command (executable and arguments). Include the paths of any new scripts or
fixtures the command needs. Make it work from a clean checkout. The replay exits 0 when the
behavior works, 1 only when the stated mismatch is observed, and another status when setup
or the probe cannot finish. Describe the mismatch in its output. Use the owner words and
commitments to decide what should happen. Cite applicable promise IDs when present.
Use questions for error-free policy choices that need an owner decision.
Use a shown finding ID for an unavailable recheck, or a new hunt- ID for an unavailable new probe.
Severity is Critical for a missing or wholly broken promise, Major for main behavior that
fails in ordinary use, Standard for usable behavior with friction, and Minor for a small edge.
Use only this checkout. Leave other runs, environment files and machine settings alone."""
FOCUS = """Explore the repaired journeys and neighboring behaviors affected by the change.
Use the replay results below. For new findings, identify earlier findings that share the same
user journey or root cause in related_findings. Use their displayed IDs. Leave the list empty
for unrelated findings. Report a persistent replay using its existing result in your digest."""


def recorded(store, walk):
    return next((row for _, _, row in reversed(store.records("lead2_hunt")) if row["walk"] == walk), None)


def _explore(store, provider, work, view, focus, retry_ids, delivery):
    target, candidate, revision = (work[key] for key in ("target", "candidate", "revision"))
    _, _, recovery = stalls.prepare(store, target, candidate, revision)
    stalled = recovery.get("Stalled saved check", {}).get("check")
    if stalled:
        retry_ids = retry_ids | {stalled}
    workspace = next((row["workspace"] for _, _, row in reversed(store.records("lead2_hunt_workspace"))
                      if row["target"] == target and Path(row["workspace"]).is_dir()), None)
    if not workspace:
        workspace = gitwork.admit(store.root.parent, store.cursor().scratch, view())
        store.record("lead2_hunt_workspace", {**work, "workspace": workspace})
    from .lean_proof import approved_nodes

    graph = SpecStore(store, readonly=True).snapshot(revision).graph
    words = store.read(store.cursor().kickoff)["words"]
    facts = {"Named sequences": hunt_sequences.LABELS,
             "Owner's words": list(dict.fromkeys([words, *(row["words"] for row in graph.nodes.values()
                                                          if row["kind"] == "dream")])),
             "Commitments": {ref: row for ref, row in graph.nodes.items()
                             if row["kind"] in ("person", "story", "promise")}}
    if recipe := delivery.get("launch_recipe"):
        facts["Launch recipe"] = recipe
    prompt = BRIEF + ("\n\n" + FOCUS if focus else "")
    held = environment.held(store, revision) | loop.limits(store, revision).keys()
    if held:
        facts["Checks reserved for the owner at C"] = sorted(held)
        prompt += "\nLeave the IDs reserved for the owner to check at C."
    prompt, facts = loop.brief(store, revision, retry_ids, prompt, {**facts, **(focus or {}), **recovery})
    draft = question(KIND, TURN, prompt, **facts)
    draft["execution"] = dict(walk=workspace, evidence=work["evidence"])
    # Bind recovery to the recorded execution envelope without putting the candidate in the brief.
    draft["execution"]["candidate"] = candidate
    work_marks.attach(store, draft, revision, (facts["Commitments"].keys() | retry_ids) - held)
    answer = next(((ref, row["answer"]) for ref, _, row in reversed(store.records("lead2_hunt_answer"))
                   if row["target"] == target), None)
    if not answer:
        recovered, completed = inference.completed_call(store, target, KIND, candidate) or (None, None)
        try:
            _, body = inference.call(store, provider, recovered or draft, completed=completed,
                normalise=hunt_sequences.defaults,
                consume=lambda ref, _: store.record("lead2_hunt_answer", {**work, "answer": ref}))
        except WalkStalled as error:
            with stalls.attempt(store, workspace, target, candidate, revision):
                raise error
            raise Waiting() from error
        source = store.records("lead2_hunt_answer")[-1][0]
    else:
        source, ref = answer
        body = store.read(ref)["answer"]
    return {**work, "workspace": workspace}, source, body, approved_nodes(graph), retry_ids


def attach(store, provider, walk, prior=None):
    reconcile_call(store)
    target, candidate, revision = (walk[key] for key in ("target", "candidate", "revision"))
    evidence = Path(store.cursor().scratch) / "walk" / f"hunt-{target}"
    evidence.mkdir(parents=True, exist_ok=True)
    work = dict(target=target, candidate=candidate, revision=revision, evidence=str(evidence))
    delivery = store.read(store.read(target)["delivery"])
    view = cache(lambda: hunt_replay.view_commit(store.root.parent, candidate, delivery))
    prior_hunt = recorded(store, prior) if prior else None
    previous = [(ref, row) for ref, _, row in store.records("lead2_hunt_finding") if row["revision"] == revision]
    limits = loop.limits(store, revision)
    held = environment.held(store, revision)
    prior_ids = {ref for ref, row in previous if row["target"] != target and ref not in limits and ref not in held}
    receipts, dispositions, notes = {}, {}, []
    for ref, row in previous:
        if ref in prior_ids:
            output = hunt_replay.run(store, work, view, ref, row["command"])
            receipts[ref] = output
            dispositions.update(dict.fromkeys(row.get("sequences", ()),
                                              dict(status="attempted", receipt=output["ref"])))
            notes.append(_note(work, row, output, finding=ref))
    focus = None
    failed = {key for key, row in receipts.items() if row["outcome"] == "failed"}
    counts = loop.exhausted_counts(store, revision, failed)
    exhausted = counts.keys()
    retry_ids = failed - exhausted
    if prior_hunt and prior_hunt["revision"] == revision:
        before = store.read(prior)["candidate"]
        focus = {"Affected user journeys": delivery.get("shared_journeys", ["unknown"]),
                 "Product diff": gitwork.git(store.root.parent, "diff", "--no-ext-diff", "--no-textconv",
                                            before, candidate, "--"),
                 "Earlier findings": {ref: row["reason"] for ref, row in previous
                                      if ref in prior_ids - exhausted},
                 "Prior repair attempts": loop.context(store, revision, prior_ids - exhausted),
                 "Replay results": {ref: row["outcome"] for ref, row in receipts.items() if ref not in exhausted}}
    deferred = stalls.deferred(store, target, revision)
    if not deferred and (not focus or retry_ids or (not exhausted and
                                  (delivery.get("shared_journeys", ["unknown"]) or not delivery.get("repairs")))):
        work, source, answer, approved, retry_ids = _explore(store, provider, work, view, focus, retry_ids, delivery)
        answers = {row["id"]: row for row in answer.get("sequences", ()) if row["id"] in hunt_sequences.LABELS}
        for key, row in answers.items():
            if row["status"] != "attempted":
                dispositions.setdefault(key, dict(status=row["status"], reason=row["reason"]))
        known = {row["index"]: ref for ref, row in previous if row["target"] == target}
        for index, claim in enumerate(answer["probes"]):
            promises = sorted(set(claim["promises"]) & approved.keys())
            related = sorted(set(claim["related_findings"]) & prior_ids)
            command = hunt_replay.save(work, view, claim)
            sequences = [key for key, row in answers.items() if row["probe"] == index]
            row = {**work, **{key: claim[key] for key in ("reason", "expected", "observed", "actions", "severity")},
                   "source": source, "index": index, "promises": promises, "related": related,
                   "command": command, "sequences": sequences}
            ref = known.get(index) or store.record("lead2_hunt_finding", row)
            output = hunt_replay.run(store, work, view, ref, command)
            notes.append(_note(work, row, output, finding=ref))
            dispositions.update(dict.fromkeys(sequences, dict(status="attempted", receipt=output["ref"])))
        questions = [*answer["questions"], *(dict(finding=key, reason=row["reason"])
                     for key, row in dispositions.items() if row["status"] == "owner question")]
        notes.extend(dict(candidate=candidate, revision=revision, source=source, ownerQuestion=True,
                          kind="rough", stories=[], promises=[], outcome="can't-test-here", **row)
                     for row in questions)
    with store.transaction():
        if "workspace" in work:
            declared = {row["id"] for row in answer.get("cannot_complete", ())}
            new_limits = {key for key in declared if key.startswith("hunt-")}
            assigned = (retry_ids | (declared & (prior_ids - exhausted)) | new_limits) - work_marks.fields(
                store, revision).keys()
            loop.record(store, revision, source, assigned, answer, tried=answer["note"],
                        failed={ref: row["reason"] for ref, row in previous if ref in assigned})
            verified = {row["finding"] for row in notes if row.get("outcome") == "works"}
            unresolved = {row["finding"] for row in notes if row.get("outcome") == "broken"}
            loop.round_result(store, revision, "hunt", source, assigned | unresolved, verified)
        refs = [store.record("lead2_release_item", row) for row in notes]
        ref = store.record("lead2_hunt", dict(walk=walk["ref"], revision=revision, notes=refs,
                                              sequences=dispositions))
        if deferred:
            rule_hits.hit(store, "walk-stall-deferred", deferred, 1, "skip-foreground-hunt", ref)
        elif focus:
            action = "replay-only" if "workspace" in work else "skip-focused-hunt"
            for key, count in sorted(counts.items()):
                rule_hits.hit(store, "hunt-attempts", key, count, action, ref)
        walk_digest.write(store, walk["ref"])
    if "workspace" in work:
        with stalls.attempt(store, work["workspace"], target, candidate, revision):
            pass


def _note(work, row, output, *, finding):
    outcome = output["outcome"]
    reason = row["reason"]
    if outcome == "failed" and row["candidate"] != work["candidate"]:
        reason = f"The saved replay failed on this build. {reason}"
    if outcome == "unexercised":
        reason = f"Saved replay could not verify this finding. {reason}"
    command = row["command"] or {}
    return dict(candidate=work["candidate"], revision=work["revision"], source=row["source"],
                kind="rough", finding=finding, stories=[], promises=row["promises"], reason=reason,
                related=row["related"], outcome={"failed": "broken", "passed": "works"}.get(outcome, "can't-test-here"),
                wrong_or_lost_result=outcome == "failed",
                reproduction={**{key: row[key] for key in ("expected", "observed", "actions", "severity")},
                              "command": [command["executable"], *command["arguments"]] if command else [],
                              "replayFiles": command.get("files", []), "exitCode": output["exitCode"],
                              "stdout": output["stdout"], "stderr": output["stderr"], "receipt": output["ref"]})
