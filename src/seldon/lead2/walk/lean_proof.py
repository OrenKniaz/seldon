"""C9/C15/C26: execute one independent check per required promise and project its receipts."""

from pathlib import Path

from seldon.lead2.build import build_brief, environment
from seldon.lead2.build.build_exit import owner_items
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.planning import required_proof
from seldon.shared import gitwork, inference
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import TEXT, choice, obj
from seldon.shared.states import LEAD2_WALK
from . import builder_proof, check_rounds, checker_execution as checks, checker_tool, checker_reuse, lean_kit, replay
from . import stalls
from .walk_record import finish_walk

CORE = "LEAD2-LEAN-CHECK"
KIT = "LEAD2-LEAN-KIT"
SEVERITY = choice("Critical", "Major", "Standard", "Minor")
CORE_BRIEF = """Write one tailored executable check per supplied promise, using the supplied filenames.
Use normal product actions and disposable data. Choose setup that can distinguish the promised result
from a plausible wrong result. Verify the setup separately before testing the outcome. For example,
for a date filter seed both an in-range and an out-of-range record and read both back; then compare
the exact returned IDs. Use checks/kit/checker-assert.cjs for assertions named 'setup' and 'result'.
A setup assertion should establish the observed preconditions, not merely that a page opens.
Save .cjs files exporting async functions in checks/walk and call run_check with each filename.
If the check cannot be exercised, name the concrete limitation. Decide severity by owner impact
if the agreed result failed. Leave product files and the builder suite untouched."""


def approved_nodes(graph):
    return {ref: row for ref, row in graph.nodes.items() if row["kind"] in ("promise", "design")}


def register(tool, store, attempt, revision, candidate):
    work = store.read(attempt)

    def verify():
        cursor = store.cursor()
        if ((work["revision"], work["candidate"]) != (revision, candidate)
                or cursor.candidate != candidate or cursor.state != LEAD2_WALK or cursor.decision
                or store.records("lead2_walk_target")[-1][0] != work["target"]
                or any(row["target"] == work["target"] for _, _, row in store.records("lead2_walk"))):
            raise ValueError("Use the current independent check turn and candidate.")

    checker_tool.register_run_check(tool, store, attempt, work, verify)


def _call(store, provider, work, kind, schema, brief, facts, *, tool=None, consume=lambda *_: None):
    target, candidate = work["target"], work["candidate"]
    recovered, completed = inference.completed_call(store, target, kind, candidate) or (None, None)
    question = build_brief.question(kind, schema, brief, Candidate=candidate, **facts)
    question["execution"] = dict(walk=work["workspace"], evidence=work["evidence"],
                                 checkerTarget=target)
    if tool:
        question["execution"]["planTool"] = dict(project=str(store.root.parent), revision=work["revision"],
                                                  candidate=candidate, checker=tool)
    return inference.call(store, provider, recovered or question, completed=completed, consume=consume,
                          normalise=loop.defaults if kind == CORE else None)


def _core_name(ref):
    return f"lean-core-{ref}.cjs"


def walk(store, snapshot, provider, target, request, last, stories, plan, prior):
    project = store.root.parent
    candidate = last["candidate"]
    revision = snapshot.revision
    stamp = dict(target=target, candidate=candidate, revision=revision)
    graph = snapshot.graph
    active = {ref for row in stories.values() for ref in row["promises"]}
    required = {ref: graph.nodes[ref] for ref in sorted(required_proof.for_revision(store, snapshot, plan))
                if ref in active or last["outcome"] == "done"}
    note = dict(**stamp, source=request["delivery"])
    evidence = Path(store.cursor().scratch) / "walk" / f"lean-{target}"
    evidence.mkdir(parents=True, exist_ok=True)
    work = dict(**stamp, evidence=str(evidence))
    old = store.read(prior["leanQA"]) if prior.get("leanQA") and prior["revision"] == revision else {}
    reconcile_call(store)
    limits = loop.limits(store, revision)
    environment_held = environment.held(store, revision)
    owner_holds = (dict.fromkeys(owner_items(store, revision, "drop"),
                                {"reason": "The owner dropped this from the delivery."})
                   | dict.fromkeys(owner_items(store, revision, "field"), {"reason": "Owner field check."}))
    held = environment_held | owner_holds.keys()
    excluded = {_core_name(key) for key in limits.keys() | held}
    saved = checker_reuse.rerun(store, work, request["delivery"], excluded) if old else {}
    outputs = {store.read(ref).get("file"): ref for ref in saved.values()}
    due = {ref: {**row, "file": _core_name(ref)} for ref, row in required.items()
           if ref not in limits and ref not in held and replay.SUITE + _core_name(ref) not in outputs}
    core_meta = old.get("coreMeta", {})
    kit_meta = old.get("kitMeta", {})
    stalled = stalls.deferred(store, target, revision)
    if stalled in due:
        due.pop(stalled)
    if (due or not old) and not stalled:
        _, resume_suite, recovery = stalls.prepare(store, target, candidate, revision)
        prior_attempt = next((row for _, _, row in reversed(store.records("lead2_lean_attempt"))
                              if row["target"] == target), {})
        workspace = prior_attempt.get("workspace")
        if not workspace or not Path(workspace).is_dir():
            workspace = gitwork.admit(project, store.cursor().scratch, resume_suite or candidate)
        checks.stage(workspace)
        work["workspace"] = workspace
        marker = next((ref for ref, _, row in store.records("lead2_lean_attempt")
                       if row == work), None)
        if marker is None:
            marker = store.record("lead2_lean_attempt", work)
        with stalls.attempt(store, workspace, target, candidate, revision):
            if due:
                def dispatch(schema, prompt, facts, consume):
                    context = {**recovery, **facts}
                    if recovery:
                        context["Earlier attempts"] = {**recovery["Earlier attempts"],
                                                       **facts.get("Earlier attempts", {})}
                    return _call(store, provider, work, CORE, schema, prompt, context,
                                 tool=marker, consume=consume)

                check_rounds.run(store, work, due, core_meta, outputs, obj(reason=TEXT, severity=SEVERITY),
                                 CORE_BRIEF, dispatch, lambda names: _capture(store, work, marker, names), _core_name)
            if not old:
                approved = approved_nodes(graph)
                _, kit_meta = _call(store, provider, work, KIT, lean_kit.SCHEMA, lean_kit.BRIEF,
                                    {"Product map": last.get("product_map", {}),
                                     "Approved promises and decisions": approved, **recovery})
                names = [name for _, name in lean_kit.materialize(workspace, kit_meta, approved)]
                outputs.update(_capture(store, work, marker, names))
    dispositions = (dict.fromkeys(environment_held, {"reason": "Verification is on hold."})
                    | loop.limits(store, revision) | owner_holds)
    required_rows = {}
    for ref, promise in required.items():
        receipt = None if ref in dispositions else outputs.get(replay.SUITE + _core_name(ref))
        meta = core_meta.get(ref, {}) if receipt else dispositions.get(ref, {})
        required_rows[ref] = _result(store, receipt, meta, promise["result"])
    kit_rows = {item: _result(store, outputs.get(replay.SUITE + lean_kit.filename(item)), meta,
                              item, kit=True) for item, meta in kit_meta.items()
                if meta["policy"] != "unavailable"}
    builder = builder_proof.replay(store, request["delivery"], last)
    notes = []
    handled = {key for _, _, row in store.records("lead2_walk_repair") for key in row["defects"]}
    current = {**required_rows, **{f"lean-kit-{key}": row for key, row in kit_rows.items()}}
    for key, row in current.items():
        if row["status"] != "failed":
            continue
        execution = store.read(row["receipt"])
        details = dict(reason=row["reason"], severity=row["severity"], expected=row["label"],
                       observed=row["diagnostic"], actions=[f"Run {execution['file']} on the candidate."])
        notes.append(store.record("lead2_release_item", dict(
            **note, finding=key, stories=[], promises=[key] if key in required else [],
            kind="rough", reason=row["reason"], outcome="broken", wrong_or_lost_result=True,
            huntRecheck=key in handled, reproduction=checks.bundle(store, execution, "result", details),
        )))
    files = gitwork.paths(project, candidate)
    guide = next((gitwork.git(project, "show", f"{candidate}:{path}") for path in
                  ("TRY.md", "TRY.txt", "README.md") if path in files), "")
    with store.transaction():
        proof = store.record("lead2_lean_proof", dict(**note, required=required_rows, kit=kit_rows,
                             builder=builder, coreMeta=core_meta, kitMeta=kit_meta))
        finish_walk(store, target, snapshot, last, stories, prior, request, evidence, note,
                    notes, _frames(store, evidence, note, required_rows, stories), guide,
                    lean=proof, replays=list(saved.values()))


def _capture(store, work, attempt, names):
    root = Path(work["workspace"]) / replay.SUITE
    results = {}
    for name in names:
        path = root / name
        if not path.is_file() or path.resolve() != path.absolute():
            continue
        suite = checks.capture(work["workspace"], work["candidate"], name)
        blob = gitwork.git(work["workspace"], "rev-parse", f"{suite}:{replay.SUITE}{name}")
        tree = gitwork.git(work["workspace"], "rev-parse", f"{suite}^{{tree}}")
        existing = next((ref for ref, _, row in reversed(store.records(checks.EXECUTION))
                         if row["attempt"] == attempt and row.get("blob") == blob
                         and row["file"] == replay.SUITE + name
                         and gitwork.git(work["workspace"], "rev-parse", f"{row['suite']}^{{tree}}") == tree), None)
        results[replay.SUITE + name] = existing or checks.execute(
            store, attempt, work, suite, work["candidate"], name)
    return results


def _result(store, ref, meta, label, *, kit=False):
    output = checks.output_receipt(store, store.read(ref)) if ref else {}
    setup = checks.assertion_result(output, "setup")
    outcome = checks.assertion_result(output, "result")
    observed = checks.assertion_result(output, "observed") if kit else {}
    complete = bool(ref and output.get("outcomes", {}).get(Path(store.read(ref)["file"]).name) == "passed")
    ordered = output.get("assertionOrder", ())
    verified = setup.get("outcome") == "passed" and (
        "result" not in ordered or ordered.index("setup") < ordered.index("result"))
    status = "unexercised"
    if verified and complete:
        status = {"passed": "proven", "failed": "failed"}.get(outcome.get("outcome"), "unexercised")
        if status == "unexercised" and observed.get("outcome") == "passed":
            status = "owner question"
    reason = meta.get("reason", "No independent check was available.")
    if ref and not kit and status == "unexercised":
        reason = setup.get("diagnostic") or "The independent check did not verify the result on this build."
    return dict(label=label, status=status, setupVerified=verified, receipt=ref, reason=reason,
                severity=meta.get("severity"), diagnostic=outcome.get("diagnostic", ""),
                observed=observed.get("diagnostic", ""))


def _frames(store, evidence, stamp, required_rows, stories):
    """Project existing candidate-bound screenshots onto their approved stories."""
    frames = []
    for promise, row in required_rows.items():
        if row["status"] != "proven" or not row["receipt"]:
            continue
        output = checks.output_receipt(store, store.read(row["receipt"]))
        root = Path(output["evidenceDir"]).resolve()
        linked = [ref for ref, story in stories.items() if promise in story["promises"]]
        for name in output["artifacts"]:
            path = (root / name).resolve()
            if path.parent != root or path.suffix.lower() != ".png":
                continue
            content = path.read_bytes()
            if not content.startswith(b"\x89PNG\r\n\x1a\n"):
                continue
            destination = evidence / f"{promise}-{path.name}"
            destination.write_bytes(content)
            frames.append(store.record("lead2_walk_evidence", {
                **stamp, "kind": "visual", "reason": row["label"], "promises": [promise],
                "stories": linked, "outcome": "works", "artifact": f"{evidence.name}/{destination.name}",
            }))
    return frames
