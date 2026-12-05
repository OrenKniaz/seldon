"""C14/C15/C26: a fresh session finds failures independently of coverage credit."""

from pathlib import Path

from seldon.lead2.build import build_brief
from seldon.shared.decisions import Waiting
from seldon.shared import gitwork, inference
from seldon.shared.processes import reconcile_call
from seldon.shared.schema import TEXT, array, choice, obj
from seldon.shared.walk_activity import WalkStalled
from . import checker_execution as checks, replay, stalls

KIND = "LEAD2-HUNT"
TURN = obj(note=build_brief.STRING, findings=array(obj(
    file=TEXT, assertion=TEXT, reason=TEXT, expected=TEXT, observed=TEXT, actions=array(TEXT),
    severity=choice("Critical", "Major", "Standard", "Minor"),
)))
BRIEF = """Find owner-visible failures by exercising the running app. Choose your own probes and when to finish.
Drive behavior with executable tests. Use a browser only for things a person needs to see.
Use disposable local data and the app's normal setup and product actions. Leave the product untouched.

Save reproducible tests in checks/walk as .cjs files exporting an async function. Use
await require('../kit/checker-assert.cjs')(id, () => assert...) for the named assertion.
Each script must recreate its fixture and run via node checks/kit/walk.cjs <file>.
Only report failures you observed. Give the exact file and assertion plus expected behavior,
observed behavior, actions, and severity. Critical means a missing or wholly broken promise,
Major a main behavior that fails in normal use, Standard usable with friction, and Minor
a small edge case. Use only the supplied plan and working checkout. Leave other runs,
environment files, reference materials, prior findings and machine settings alone.
Return a short digest of what you tried and any limits."""


def candidate_view(project, candidate):
    """Keep the app and documented launch recipe, with the independent walk kit."""
    kit = {f"checks/kit/{path.name}" for path in replay.RUNNER.parent.glob("*.cjs")} | {checks.HELPER}
    removed = [(path, "000000", "") for path in gitwork.paths(project, candidate)
               if path.startswith(("checks/", "tests/")) and path not in kit]
    return gitwork.import_commits(project, candidate, [removed])[0] if removed else candidate


def explore(store, provider, target, candidate, revision, plan, *, checkout=None):
    """Return the recorded claims and their workspace for independent execution."""
    reconcile_call(store)
    stamp = dict(target=target, candidate=candidate, revision=revision)
    work = next((row for _, _, row in reversed(store.records("lead2_hunt_workspace"))
                 if all(row[key] == value for key, value in stamp.items())), None)
    if work is None or not Path(work["workspace"]).is_dir():
        project = store.root.parent
        workspace = gitwork.admit(project, store.cursor().scratch, checkout or candidate_view(project, candidate))
        evidence = Path(store.cursor().scratch) / "walk" / Path(workspace).name
        evidence.mkdir(parents=True, exist_ok=True)
        work = dict(stamp, workspace=workspace, evidence=str(evidence))
        store.record("lead2_hunt_workspace", work)
    source = next((ref for ref, _, row in reversed(store.records("lead2_hunt_answer"))
                   if row["target"] == target), None)
    if source:
        answer = store.read(store.read(source)["answer"])["answer"]
        return work, source, answer
    recovered, completed = inference.completed_call(store, target, KIND, candidate) or (None, None)
    workspace = work["workspace"]
    checks.stage(workspace)
    question = build_brief.question(KIND, TURN, BRIEF, **{
        "Owner's words": store.read(store.cursor().kickoff)["words"],
        "Accepted plan": plan, "Candidate": candidate, "Screenshots and artifacts": work["evidence"],
    })
    question["execution"] = dict(walk=workspace, evidence=work["evidence"])
    try:
        _, answer = inference.call(store, provider, recovered or question, completed=completed,
            consume=lambda answer_ref, _: store.record("lead2_hunt_answer", dict(stamp, answer=answer_ref)))
    except WalkStalled as error:
        with stalls.attempt(store, workspace, target, candidate, revision):
            raise error
        raise Waiting() from error
    source = store.records("lead2_hunt_answer")[-1][0]
    return work, source, answer


def witness(store, work, source, findings):
    """Replay each reported script once and project the same bundle used by the checker."""
    saved = {row["file"]: row for _, _, row in store.records(checks.EXECUTION) if row["attempt"] == source}
    for finding in findings:
        name = checks.filename(finding["file"])
        workspace = work["workspace"]
        path = Path(workspace) / "checks" / "walk" / name
        if not name or not path.is_file() or path.resolve() != path.absolute():
            yield finding, {}
            continue
        file = "checks/walk/" + name
        if file not in saved:
            candidate = work["candidate"]
            suite = checks.capture(workspace, candidate, name)
            ref = checks.execute(store, source, work, suite, candidate, name)
            saved[file] = store.read(ref)
        execution = saved[file]
        output = checks.output_receipt(store, execution)
        bundle = checks.bundle(store, execution, finding["assertion"], finding)
        yield finding, {**bundle, "assertionOutput": checks.assertion_result(output, finding["assertion"])}


def recorded(store, walk):
    return next((row for _, _, row in reversed(store.records("lead2_hunt")) if row["walk"] == walk), None)


def attach(store, provider, walk, plan, prior=None):
    """Attach exploratory evidence to completed coverage, through its existing repair path."""
    target, candidate, revision = (walk[key] for key in ("target", "candidate", "revision"))
    previous = recorded(store, prior) if prior else None
    if previous and previous["revision"] == revision:
        work = dict(target=target, candidate=candidate, revision=revision,
                    evidence=str(Path(store.cursor().scratch) / "walk" / f"hunt-{target}"))
        source, results = previous["source"], _recheck(store, work, previous)
    else:
        work, source, answer = explore(store, provider, target, candidate, revision, plan)
        results = ((None, claim, bundle) for claim, bundle in witness(store, work, source, answer["findings"]))
    notes = []
    # Execute outside the store transaction; each replay keeps its own process receipt.
    for finding, claim, bundle in results:
        outcome = bundle.get("assertionOutput", {}).get("outcome")
        if outcome == "passed" and finding is None:
            continue
        notes.append(dict(source=source, candidate=candidate, revision=revision, kind="rough",
                          finding=finding, stories=[], promises=[], reason=claim["reason"],
                          outcome={"failed": "broken", "passed": "works"}.get(outcome, "can't-test-here"),
                          wrong_or_lost_result=outcome == "failed", reproduction=bundle))
    with store.transaction():
        refs = [store.record("lead2_release_item", row) for row in notes]
        store.record("lead2_hunt", dict(walk=walk["ref"], revision=revision, source=source, notes=refs))
    if "workspace" in work:
        with stalls.attempt(store, work["workspace"], target, candidate, revision):
            pass


def _recheck(store, work, previous):
    project = store.root.parent
    candidate = work["candidate"]
    view = candidate_view(project, candidate)
    for ref in previous["notes"]:
        row = store.read(ref)
        old = row["reproduction"]
        if not old.get("suite"):
            continue
        name = checks.filename(old["file"])
        repair = next(((key, receipt) for key, _, receipt in store.records(checks.EXECUTION)
                       if receipt["target"] == work["target"] and receipt["earlier"] == ref), None)
        if repair is None:
            suite = replay.checkout(project, view, old, extra=(checks.HELPER,))
            key = checks.execute(store, previous["source"], work, suite, candidate, name, earlier=ref)
            repair = (key, store.read(key))
        _, execution = repair
        claim = {key: old[key] for key in ("reason", "expected", "observed", "actions", "severity")}
        bundle = checks.bundle(store, execution, old["assertion"], claim)
        yield row.get("finding") or ref, claim, {
            **bundle, "assertionOutput": checks.assertion_result(checks.output_receipt(store, execution), old["assertion"]),
        }
