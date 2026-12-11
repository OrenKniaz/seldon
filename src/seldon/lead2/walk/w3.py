"""Run W3 on a disposable candidate and retain its scenario-scoped observations."""

import json
import os
from pathlib import Path
from uuid import uuid4

from seldon.lead2.build import build_brief, environment
from seldon.lead2.build.build_exit import owner_items
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.planning import required_proof
from seldon.shared import desktop, gitwork, inference, rule_hits
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.schema import obj
from seldon.shared.walk_activity import WalkStalled

from . import builder_proof, stalls
from .check_results import approved_scenarios, record_results
from .step_log import W3StepLog
from .walk_record import finish_walk

KIND = "LEAD2-W3"
PROMPT = Path(__file__).with_name("w3_prompt.md")
SEVERITIES = {name.casefold(): name for name in ("Critical", "Major", "Standard", "Minor")}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _ids(values):
    return list(dict.fromkeys(value for raw in values if (value := _text(raw)))) if isinstance(values, list) else []


def artifact(folder, value):
    name = _text(value).replace("\\", "/")
    path = folder / name
    root = folder / "findings"
    try:
        if (path.is_relative_to(root) and path.resolve() == path
                and not any(part.lower().startswith(".env") for part in path.relative_to(root).parts)
                and path.is_file()):
            return path.relative_to(folder).as_posix()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _ledger(folder):
    if path := artifact(folder, "findings/findings.json"):
        try:
            body = json.loads((folder / path).read_text(encoding="utf-8-sig"))
            if isinstance(body, dict):
                return body
        except (OSError, ValueError):
            pass
    return {}


def _rows(ledger, key):
    rows = ledger.get(key)
    return (row for row in rows if isinstance(row, dict)) if isinstance(rows, list) else ()


def _context(store, graph, plan, stories, approved_ids, dispositions, last, guide, prior, workspace):
    cursor = store.cursor()
    previous = {}
    for ref in prior.get("notes", ()):
        row = store.read(ref)
        if (key := _text(row.get("finding"))).startswith("w3:"):
            previous[key.removeprefix("w3:")] = row["reason"]
    return {
        "Kickoff": store.read(cursor.kickoff)["words"],
        "Approved expanded dream": store.read(cursor.vision)["answer"] if cursor.vision else {},
        "Approved plan": {"delivery": plan, "stories": stories, "nodes": graph.nodes,
                          "links": sorted(graph.links)},
        "Approved scenario IDs": {ref: graph.nodes[ref] for ref in approved_ids},
        "Earlier findings (reuse the local ID if the same finding still occurs)": previous,
        "Owner and environment dispositions": dispositions,
        "Local runner": {
            "productDirectory": workspace.name, "startRecipe": last.get("launch_recipe") or guide,
            "restart": "Use a local script under findings/ with the product directory as cwd. "
                       "Keep the original child handle, command, environment and data path for restart. "
                       "Use the supplied run-local temporary directory for disposable state.",
            "browser": "Run headless. Use the installed Playwright package or the supplied browser.cjs "
                       "from SELDON_WALK_KIT. If launch is verified, save a preview recipe to "
                       "SELDON_PREVIEW_RECIPE with argv bound to 127.0.0.1 and a {port} placeholder, "
                       "and ready set to its localhost readiness path.",
        },
    }


def walk(store, snapshot, provider, target, request, last, stories, plan, prior):
    candidate, revision = last["candidate"], snapshot.revision
    stamp = dict(target=target, candidate=candidate, revision=revision, source=request["delivery"])
    project = store.project
    folder = (Path(store.cursor().scratch) / "walk" / f"w3-{target}").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    guide = next((gitwork.git(project, "show", f"{candidate}:{path}")
                  for path in ("TRY.md", "TRY.txt", "README.md") if path in gitwork.paths(project, candidate)), "")
    if "w3" in {name.strip() for name in os.getenv("SELDON_OFF", "").split(",")}:
        with store.transaction():
            finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                        [], [], guide, lean=None, tier="unchecked")
        return
    graph = snapshot.graph
    active = {ref for row in stories.values() for ref in row["promises"]}
    required = required_proof.for_revision(store, snapshot, plan)
    scenarios = {ref: approved_scenarios(graph, ref) for ref in sorted(required)
                 if ref in active or last["outcome"] == "done" or request.get("qaNow")}
    context_scope = scenarios | {ref: approved_scenarios(graph, ref) for ref in active - scenarios.keys()}
    approved_ids = sorted({ref for labels in context_scope.values() for ref in labels}
                          | {ref for story in stories.values() for ref in story["walks"]})
    dispositions = (dict.fromkeys(environment.held(store, revision), "Verification is on hold.")
                    | {key: row["reason"] for key, row in loop.limits(store, revision).items()}
                    | dict.fromkeys(owner_items(store, revision, "drop"), "The owner dropped this from delivery.")
                    | dict.fromkeys(owner_items(store, revision, "field"), "Owner field check."))
    reconcile_call(store)
    failed = {row["workspace"] for _, _, row in store.records("lead2_w3_stall") if row["target"] == target}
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
    settings.update(SELDON_WALK_KIT=str(Path(desktop.__file__).with_name("kit")), PYTHONDONTWRITEBYTECODE="1",
                    SELDON_EVIDENCE_DIR=str(folder / "findings"),
                    SELDON_PREVIEW_RECIPE=str(folder / "preview-launch.json"))
    question = build_brief.question(KIND, obj(note=build_brief.STRING), PROMPT.read_text(encoding="utf-8"),
                                    Candidate=candidate, **_context(store, graph, plan, stories, approved_ids,
                                                                   dispositions, last, guide, prior, workspace))
    question["execution"] = dict(walk=str(folder), product=str(workspace), candidate=candidate,
                                 runtimeEnvironment=settings)
    if last.get("builder_test") and not (request.get("fieldOnly") and last["outcome"] != "done"):
        builder = builder_proof.replay(store, request["delivery"], last)
    else:
        builder = dict(label=builder_proof.LABEL, status="unexercised", reason="No builder suite was exercised.")
    log, events = folder / "steps.jsonl", W3StepLog()
    events.event(log, "walker-start", candidate=candidate)

    def publish(source, answer, stopped=""):
        if not stopped:
            events.event(log, "walker-returned", answer=source)
        unchanged = not gitwork.git(workspace, "diff", "--name-only", candidate, "--")
        ledger = _ledger(folder) if unchanged and not stopped else {}
        if not ledger:
            reason = stopped or ("The walker did not return an evidence ledger." if unchanged else
                                 "The walker changed tracked product files. Its evidence was discarded.")
            notes = [store.record("lead2_release_item", dict(stamp, kind="untested", stories=[], reason=reason))]
            finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                        notes, [], guide, lean=None, tier="unchecked")
            events.event(log, "result", ledgerPresent=False, reason=reason)
            return
        notes, frames, receipts = _publish(store, stamp, folder, ledger, graph, stories, approved_ids)
        proof = store.record("lead2_lean_proof", dict(
            stamp, required=record_results(graph, scenarios, receipts, dispositions), builder=builder,
            digest=answer.get("note", ""), ledgerPresent=True))
        finish_walk(store, target, snapshot, last, stories, prior, request, folder, stamp,
                    notes, frames, guide, lean=proof, tier="w3")
        events.event(log, "result", ledgerPresent=True, findings=len(notes), witnesses=len(receipts))

    try:
        recovered, completed = inference.completed_call(store, target, KIND, candidate) or (None, None)
        inference.call(store, provider, recovered or question, completed=completed,
                       normalise=build_brief.normalise, consume=publish)
    except WalkStalled as error:
        if not error.cleanup_verified:
            raise UncertainCleanup(f"Verify walker cleanup using {error.diagnostics} before resuming.") from error
        reason = "The walker stalled without producing a completed evidence ledger."
        item = f"w3:{target}"
        with store.transaction():
            findings = folder / "findings"
            if findings.resolve() != findings:
                raise UncertainCleanup(f"Restore the walker evidence directory before resuming: {findings}")
            archived = findings.rename(folder / f"stalled-{uuid4().hex}")
            ref = store.record("lead2_w3_stall", dict(stamp, workspace=str(workspace), evidence=str(archived),
                               diagnostics=error.diagnostics, cleanupVerified=True, reason=reason))
            loop.record(store, revision, ref, [item], {}, tried="Walk the post-build candidate.",
                        failed={item: reason})
            count = len(loop.history(store, revision, [item], work=False)[item])
            exhausted = item in loop.exhausted_counts(store, revision, [item])
            rule_hits.hit(store, "walk-foreground-silence", item, count,
                          "carry-unverified" if exhausted else "retry-walk", ref)
            events.event(log, "walker-stalled", attempt=count)
            if exhausted:
                publish(ref, {}, stopped=f"{reason} QA remained unchecked after {count} attempts.")
    finally:
        events.flush()
    stalls.dispose(store, workspace, target)


def _publish(store, stamp, folder, ledger, graph, stories, approved_ids):
    notes, frames, receipts = [], [], []
    approved_ids = set(approved_ids)
    for group, field in (("positiveProofClaims", "witness"), ("findings", "replayPath")):
        failed = group == "findings"
        for raw in _rows(ledger, group):
            reason = _text(raw.get("symptom" if failed else "claim"))
            key = _text(raw.get("id"))
            if not reason or failed and not key:
                continue
            ids = [ref for ref in _ids(raw.get("scenarioIds")) if ref in approved_ids]
            promised = {p for ref in ids for p in graph.follow(ref, upstream=True)
                        if graph.nodes[p]["kind"] == "promise"}
            linked = sorted((set(_ids(raw.get("storyIds"))) & stories.keys()) |
                            {ref for ref, row in stories.items() if promised.intersection(row["promises"])})
            file = artifact(folder, raw.get(field))
            severity = SEVERITIES.get(_text(raw.get("severity")).casefold())
            receipt = None
            if file:
                row = dict(stamp, scenarioIds=ids, file=file, failed=failed, reason=reason, severity=severity)
                receipt = store.record("lead2_w3_witness", row)
                receipts.append((receipt, row))
            if failed:
                expected = _text(raw.get("expected"))
                detail = f"{reason} Expected: {expected}" if expected else reason
                notes.append(store.record("lead2_release_item", dict(
                    stamp, finding=f"w3:{key}", kind="rough", stories=linked, promises=sorted(promised), scenarioIds=ids,
                    reason=detail, outcome="broken" if receipt else "can't-test-here",
                    wrong_or_lost_result=bool(receipt and str(raw.get("mustFix")).strip().lower() == "true"),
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
                        stamp, kind="visual", reason=reason, stories=linked, promises=sorted(promised),
                        artifact=f"{folder.name}/{shot}", outcome="broken" if failed else "works")))
    for raw in _rows(ledger, "ownerQuestions"):
        if reason := _text(raw.get("question") or raw.get("reason")):
            notes.append(store.record("lead2_release_item", dict(
                stamp, kind="rough", stories=[], reason=reason, ownerQuestion=True)))
    return notes, frames, receipts
