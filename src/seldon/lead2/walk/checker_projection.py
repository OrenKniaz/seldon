"""C9/C15/C26: one receipt projection feeds the trace, release and repair handoff."""

from pathlib import Path

from seldon.shared import gitwork
from . import checker_batches as batches, checker_execution as checks, checker_expectations
from .observations import observation
from .preview import launch_recipe
from .walk_record import _story_results, finish_walk


def status(store, revision, candidate, *, target=None):
    targets = store.records("lead2_walk_target")
    if not targets:
        return None
    target = target or targets[-1][0]
    macro = next((row for _, _, row in reversed(store.records("lead2_checker_macro"))
                  if (row["target"], row["revision"], row["candidate"]) == (target, revision, candidate)), None)
    if macro is None:
        return None
    groups = macro["batches"]
    rows = batches.reports(store, target)
    scopes = {key: scope for group in groups.values() for key, scope in group.items()}
    return dict(batches=list(groups), outstanding=batches.remaining(groups, rows),
                advancing=list(batches.pending(store, macro, rows, all_batches=True)),
                specGaps=macro["gaps"], tuples=scopes,
                **({"ownerFieldChecks": macro["ownerFieldChecks"]} if macro.get("plannerObservables") else {}),
                **({"notApplicableLinks": macro["notApplicableLinks"]} if macro.get("notApplicableLinks") else {}),
                expectations=checker_expectations.for_target(store, target),
                receipts=[dict(id=ref, **row) for ref, row in rows],
                counts={key: len({row["tuple"] for _, row in rows
                                  if row["tuple"] in scopes and row.get(key)})
                        for key in ("attempted", "witnessed", "credited")})


def promise_states(checker):
    states = {}
    reports = {row["tuple"]: row for row in checker["receipts"] if row["settled"]}
    for key, scope in checker["tuples"].items():
        row = reports.get(key, {})
        status = ("failed" if row.get("witnessed") and row["disposition"] == "defect" else
                  "proven-current" if row.get("credited") and row["disposition"] == "pass" else
                  "not-verifiable-here")
        states.setdefault(scope["promise"], set()).add(status)
    for scope in checker.get("ownerFieldChecks", {}).values():
        states.setdefault(scope["promise"], set()).add("not-verifiable-here")
    return {key: next(status for status in ("failed", "not-verifiable-here", "proven-current") if status in values)
            for key, values in states.items()}


def save(store, source, target, snapshot, last, stories, prior, request, session, attempt, guide):
    stamp = dict(source=source, candidate=last["candidate"], revision=snapshot.revision)
    scopes = {key: value for group in session["batches"].values() for key, value in group.items()}
    notes, executions = [], set()
    scratch = Path(store.cursor().scratch)
    project = store.root.parent
    files = gitwork.paths(project, last["candidate"])
    launch = None
    reports = batches.reports(store, target)
    for receipt, report in reports:
        if report.get("rejected"):
            continue
        scope = scopes.get(report["tuple"], {})
        execution = store.read(report["outputRef"]) if report["bound"] else {}
        if execution:
            executions.add(report["outputRef"])
        linked = scope.get("stories", []) or [ref for ref in report["links"] if ref in stories]
        promises = [scope["promise"]] if scope else [ref for ref in report["links"]
                    if snapshot.graph.nodes[ref]["kind"] == "promise"]
        repro = report["repro"]
        assertion = checks.assertion_result(checks.output_receipt(store, execution), report["assertion"])
        outcome = ("works" if report["credited"] and report["disposition"] == "pass" else
                   "broken" if report["witnessed"] and report["disposition"] == "defect" else
                   "works" if report["witnessed"] and report["disposition"] in {"observation", "partial"}
                   and assertion.get("outcome") == "passed" else "can't-test-here")
        finding = report.get("finding") or (receipt if outcome == "broken" else "")
        artifact = report["artifact"]
        artifact = Path(artifact).relative_to(scratch / "walk").as_posix() if artifact else None
        covered = [dict(promise=scope["promise"], scenario=scope["scenario"], role=scope["role"],
                        owner_path=report["credited"])] if report["witnessed"] and scope else []
        bundle = checks.bundle(store, execution, report["assertion"], repro)
        if bundle["evidenceDir"]:
            launch = launch or launch_recipe(Path(bundle["evidenceDir"]), files)
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "rough",
            "finding": finding, "checkerReceipt": receipt, "stories": linked, "promises": promises,
            "reason": report.get("gap") or repro["reason"], "outcome": outcome, "coverage": covered,
            "artifact": artifact,
            "script": checks.filename(execution["file"]) if execution else "",
            "wrong_or_lost_result": outcome == "broken", "reproduction": bundle,
            **({"earlier": report["earlier"], "replay": execution.get("output")} if report.get("earlier") else {})}))
    remaining = batches.remaining(session["batches"], reports)
    for ref, _, closed in store.records(batches.BATCH_END):
        if closed["target"] == target and closed["batch"] in remaining:
            linked = {story for scope in remaining[closed["batch"]].values() for story in scope["stories"]}
            notes.append(store.record("lead2_release_item", {**stamp, "kind": "untested",
                "source": ref, "stories": sorted(linked), "reason": closed["reason"], "outcome": "can't-test-here"}))
    for ref in session["gaps"]:
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "untested", "stories": [ref],
            "reason": "Feature membership needs an owner decision for " + stories[ref]["title"] + ".",
            "checkerSpecGap": True}))
    results = _story_results(store, stamp, snapshot.graph, stories, {}, [], notes,
                             excluded=session.get("excludedLinks", ()))
    guide = guide.strip().replace("\\", "/").removeprefix("./")
    text = gitwork.git(project, "show", f"{last['candidate']}:{guide}") if guide in files else ""
    finish_walk(store, target, snapshot, last, stories, prior, request, Path(session["evidence"]), stamp,
                results, notes, [], None, text, checker=attempt, launch=launch,
                replays=sorted({store.read(ref)["output"] for ref in executions
                                if store.read(ref).get("earlier") and store.read(ref).get("output")}))
