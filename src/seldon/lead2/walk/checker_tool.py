"""C9/C26: checker-authorized evidence, independent of builder check and fix writes."""

from pathlib import Path
from typing import Literal

from typing_extensions import NotRequired, TypedDict

from seldon.shared import proof
from seldon.shared.states import LEAD2_WALK
from . import checker_batches as batches, checker_events, checker_execution as checks, checker_expectations, replay

GAP_TYPE = Literal["scenario", "role", "surface", "assertion", "scope"]
DEFERRED = {"blocked", "not_applicable"}


class Reproduction(TypedDict):
    reason: str
    observed: str
    actions: NotRequired[list[str]]
    severity: NotRequired[Literal["Critical", "Major", "Standard", "Minor"]]
    artifact: NotRequired[str]
    links: NotRequired[list[str]]
    attempted: NotRequired[bool]


class Unexercised(TypedDict):
    disposition: Literal["blocked", "not_applicable"]
    reason: str


def active(store, attempt, session):
    cursor = store.cursor()
    if (cursor.state != LEAD2_WALK or cursor.decision or cursor.candidate != session["candidate"]
            or store.records("lead2_walk_target")[-1][0] != session["target"]
            or not any(ref == attempt for ref, _, _ in store.records(batches.ATTEMPT))
            or any(row["attempt"] == attempt for _, _, row in store.records(batches.CLOSE))):
        raise ValueError("This checker turn ended. Resume on the current candidate.")


def lineage(store, session):
    stamp = ("target", "revision", "candidate", "workspace", "slot")
    return {ref for ref, _, row in store.records(batches.ATTEMPT)
            if all(row.get(key) == session.get(key) for key in stamp)}


def credit_reason(row, eligible, output, execution):
    key, disposition, repro = row["tuple"], row["disposition"], row["repro"]
    if key is None:
        return "unknown_id", "Use a complete tuple ID from valid_ids."
    if key not in eligible:
        return "out_of_scope", "Choose a still-outstanding tuple from valid_ids."
    if row["outputRef"] and not row["bound"]:
        return "unbound", "Use the output_ref and test file from run_check in this checker session."
    if disposition in DEFERRED:
        explanation = repro["reason"].strip()
        return ((disposition, explanation) if explanation else
                ("reason_required", "Say which prerequisite blocked the check or why it does not apply."))
    if disposition == "defect" and row["artifact"] and repro.get("actions") and not row["outputRef"]:
        return "judgment_only", "The judgment was recorded. Credit needs an executable assertion."
    assertions = output.get("assertions", {})
    if not row["bound"] or not output.get("cleanupVerified") or (not assertions and not row["assertion"]):
        return "unverified", "Run the named assertion and use verified output."
    verdict = checks.assertion_result(output, row["assertion"]).get("outcome")
    if verdict == "ambiguous":
        return "ambiguous_id", "This assertion ID returned conflicting outcomes. Use distinct IDs and rerun."
    if not verdict:
        return "unknown_assertion", "Use a recorded ID from available_assertions."
    if not row["assertionScoped"]:
        return "assertion_out_of_scope", "Tag this tuple ID beside the assertion and rerun, or cite an assertion that declares it."
    expected, cited = row["expectedObservation"], row["expectationRef"]
    if not expected or cited != expected["id"]:
        return "expectation_required", "Cite the expected observation ID for this tuple."
    if execution.get("expectations", {}).get(key) != cited:
        return "expectation_unbound", "Run the check after recording this tuple's expected observation."
    if not repro["observed"].strip():
        return "observation_required", "State what the cited assertion observed for this tuple."
    if disposition == "partial":
        if not row["gap"] or not row["gapType"]:
            return "gap_required", "Name the part of the expected observation the assertion leaves open."
        return "partial", row["gap"]
    if (disposition, verdict) not in {("pass", "passed"), ("defect", "failed")}:
        return "disposition_mismatch", f"The assertion recorded {verdict}. Report what this outcome establishes."
    return "", ""


def report_receipt(ref, row, *, valid_ids=(), assertions=()):
    result = dict(report=ref, credited=row["credited"], settled=row["settled"])
    if not row["credited"]:
        reason = row["reason"]
        result.update(reason=reason, detail=row["detail"])
        if reason in {"unknown_id", "out_of_scope"}:
            result["valid_ids"] = sorted(valid_ids)
        if reason in {"unknown_assertion", "ambiguous_id"}:
            result["available_assertions"] = sorted(assertions)
        if reason == "assertion_out_of_scope":
            result["available_assertions"] = sorted(key for key, item in assertions.items()
                                                    if row["tuple"] in item.get("tupleIds", ()))
        if row.get("expectedObservation"):
            result["expected_observation"] = row["expectedObservation"]
        if row.get("gap"):
            result.update(gap=row["gap"], gap_type=row["gapType"])
    return result


def register(tool, store, attempt, graph, revision, candidate):
    session = store.read(attempt)
    if (revision, candidate) != (session["revision"], session["candidate"]):
        raise ValueError("The checker session belongs to a different accepted candidate.")
    groups = session["batches"]
    target = session["target"]
    valid = {key for batch, group in groups.items() for key in batches.tuple_ids(batch, group)}
    stamp = dict(target=target, revision=revision, candidate=candidate, attempt=attempt)

    @tool
    def expect_observations(observations: dict[str, str]) -> dict:
        """Before testing, record what would decide each ID from its promise, scenario and role."""
        with store.transaction():
            active(store, attempt, session)
            requested, unresolved = {}, []
            for value, text in observations.items():
                key = batches.resolve(value, valid)
                if key and text.strip():
                    requested[key] = text.strip()
                else:
                    unresolved.append(value)
            recorded = checker_expectations.bind(store, target, requested)
        return {"observations": recorded,
                **({"unresolved": unresolved, "valid_ids": sorted(valid)} if unresolved else {})}

    @tool
    def run_check(test_file: str) -> dict:
        """Run a saved checks/walk .cjs file on a clean candidate. Returns the recorded output reference."""
        active(store, attempt, session)
        expectations = {key: entry["id"] for key, entry in checker_expectations.for_target(store, target).items()}
        name = checks.filename(test_file)
        suite = checks.capture(session["workspace"], candidate, name)
        ref = checks.execute(store, attempt, session, suite, candidate, name, expectations=expectations)
        execution = store.read(ref)
        output = checks.output_receipt(store, execution)
        return dict(output_ref=ref, assertions=output.get("assertions", {}), reason=output["reason"],
                    artifacts=output.get("artifacts", []), evidence_dir=output.get("evidenceDir"))

    @tool
    def report_result(tuple_id: str, disposition: Literal["pass", "defect", "partial", "blocked", "not_applicable"],
                      test_file: str, output_ref: str, assertion: str, repro: Reproduction,
                      expectation_ref: str = "", gap: str = "", gap_type: GAP_TYPE | None = None) -> dict:
        """Cite the expected observation and an assertion tagged for this tuple. Name gaps in partial results."""
        label = tuple_id.strip().lower()
        assertion = replay.assertion_id(assertion)
        output_ref = output_ref.strip().lower()
        cited = expectation_ref.strip().lower()
        gap = gap.strip()
        if gap and disposition not in DEFERRED:
            disposition = "partial"
        name = checks.filename(test_file)
        with store.transaction():
            checker_events.emit(store, target, attempt, "report_sent", (label,), disposition=disposition,
                                test_file=name, output_ref=output_ref)
            try:
                active(store, attempt, session)
            except ValueError as error:
                checker_events.emit(store, target, attempt, "refused", (label,), reason=str(error))
                return dict(credited=False, settled=False, reason="unbound", detail=str(error))
            rows = batches.reports(store, target)
            key = batches.resolve(label, valid)
            expected = checker_expectations.for_target(store, target).get(key)
            eligible = valid - {row["tuple"] for _, row in rows if row["credited"]}
            if any(batch != batches.INTEGRATED for batch in batches.pending(store, session, rows, all_batches=True)):
                eligible.discard(batches.INTEGRATED)
            evidence_identity = (key or label, name or test_file, disposition, output_ref, assertion, cited)
            repro = {**repro, "expected": expected["text"] if expected else ""}
            duplicates = []
            for ref, row in rows:
                if (row["tuple"], row["testFile"], row["disposition"], row["outputRef"], row["assertion"],
                        row.get("expectationRef", "")) == evidence_identity and (
                        row["repro"], row.get("gap", ""), row.get("gapType")) == (repro, gap, gap_type):
                    if row["credited"] and row.get("assertionScoped"):
                        return report_receipt(ref, row)
                    duplicates.append((ref, row))
            execution = next((row for ref, _, row in store.records(checks.EXECUTION) if ref == output_ref), {})
            earlier = next(((ref, row) for ref, _, row in store.records(batches.REPORT)
                             if execution.get("earlier") and row["outputRef"] == execution["earlier"]
                             and row["tuple"] == key and replay.assertion_id(row["assertion"]) == assertion), None)
            replayed = (earlier is not None and execution.get("attempt") == session.get("macro")
                        and (execution["target"], execution["revision"], execution["candidate"]) ==
                        (target, revision, candidate))
            bound = (execution.get("file") == replay.SUITE + name
                     and (replayed or execution.get("attempt") in lineage(store, session)))
            if not bound:
                execution = {}
            artifact = retain_artifact(store, repro.get("artifact", ""), session, execution)
            output = checks.output_receipt(store, execution)
            judgment = disposition == "defect" and bool(artifact and repro.get("actions"))
            scoped = key in checks.assertion_result(output, assertion).get("tupleIds", ())
            row = dict(**stamp, expectationRef=cited, expectedObservation=expected, gap=gap, gapType=gap_type,
                       tuple=key, disposition=disposition, testFile=name or test_file, assertion=assertion,
                       outputRef=output_ref, repro=repro, artifact=artifact, bound=bound, assertionScoped=scoped)
            reason, detail = credit_reason(row, eligible, output, execution)
            assertions = output.get("assertions", {})
            for ref, row in duplicates:
                if row.get("reason") == reason:
                    return report_receipt(ref, row, valid_ids=eligible, assertions=assertions)
            links = sorted({ref for value in repro.get("links", ())
                            if (ref := batches.resolve(value, graph.nodes))})
            settled = reason in {"", "judgment_only", *DEFERRED}
            row.update(tuple=key or label, links=links,
                       reason=reason, detail=detail, credited=not reason,
                       rejected=not settled and reason != "partial", settled=settled,
                       witnessed=reason in {"", "partial", "judgment_only"},
                       attempted=key in eligible and bool(output.get("executionStarted")
                                                         or judgment or repro.get("attempted")))
            if replayed:
                ref, previous = earlier
                row.update(earlier=ref, finding=previous.get("finding") or
                           (ref if previous["disposition"] == "defect" else ""))
            ref = store.record(batches.REPORT, row)
            checker_events.report(store, ref, row)
            return report_receipt(ref, row, valid_ids=eligible, assertions=assertions)

    @tool
    def finish_batch(batch_id: str, reason: str, unexercised: dict[str, Unexercised] | None = None) -> dict:
        """Finish after accounting for every ID. Previously reported partials keep their gaps.

        For a blocked or inapplicable scope, name its missing prerequisite or why it does not apply.
        Reachable untried scopes stay outstanding.
        """
        with store.transaction():
            active(store, attempt, session)
            rows = batches.reports(store, session["target"])
            prior = {row["batch"]: ref for ref, _, row in store.records(batches.BATCH_END)
                     if row["target"] == target and row.get("accounted")}
            if batch := batches.resolve(batch_id, prior):
                return {"batch": batch, "receipt": prior[batch]}
            allowed = batches.pending(store, session, rows, attempt=attempt)
            claim = batches.claims(store, target).get(attempt) if session["mode"] == "pull" else session["batch"]
            if claim:
                allowed = {claim: groups[claim]}
            if batch := batches.resolve(batch_id, allowed):
                keys = batches.tuple_ids(batch, groups[batch])
                settled = {row["tuple"]: ref for ref, row in rows if row["settled"] or row.get("reason") == "partial"}
                accounted = _account(store, stamp, keys, settled, unexercised or {})
                if missing := keys - accounted.keys():
                    return {"batch": batch, "outstanding": sorted(missing)}
                ref = store.record(batches.BATCH_END, dict(**stamp, batch=batch, reason=reason, accounted=accounted))
                checker_events.emit(store, target, attempt, "closed", accounted, batch=batch, reason=reason)
                if session["mode"] == "pull" and claim == batch:
                    batches.set_claim(store, target, attempt, None)
                return {"batch": batch, "receipt": ref}
            return {"outstanding_batches": list(allowed)}

    def claim_next() -> dict:
        """Get your active batch, or claim the next batch once the active one is settled."""
        active(store, attempt, session)
        return batches.next_batch(store, attempt, graph)

    if session["mode"] == "pull":
        tool(claim_next, name="next")


def _account(store, stamp, keys, settled, unexercised):
    expected = checker_expectations.for_target(store, stamp["target"])
    accounted = {key: settled[key] for key in keys & settled.keys()}
    for label, entry in unexercised.items():
        key = batches.resolve(label, keys - accounted.keys())
        if key and (reason := entry["reason"].strip()):
            observation = expected.get(key)
            disposition = entry["disposition"]
            row = dict(**stamp, tuple=key, disposition=disposition,
                repro=dict(reason=reason, expected=observation["text"] if observation else "", observed=""),
                expectedObservation=observation, reason=disposition, detail=reason, credited=False, settled=True,
                attempted=False, witnessed=False, rejected=False, bound=False, assertion="", testFile="", outputRef="",
                artifact=None, links=[])
            accounted[key] = store.record(batches.REPORT, row)
            checker_events.report(store, accounted[key], row)
    return accounted


def retain_artifact(store, name, session, execution):
    if not name or Path(name).name != name or Path(name).suffix.lower() != ".png":
        return None
    root = Path(store.read(execution["output"])["evidenceDir"]) if execution.get("output") else Path(session["evidence"])
    path = root / name
    if not path.is_file() or path.resolve().parent != root.resolve():
        return None
    content = path.read_bytes()
    if proof.image(content):
        saved = Path(store.artifact(content, session["target"]))
        retained = Path(session["evidence"]) / (saved.name + ".png")
        if not retained.exists():
            retained.write_bytes(content)
        return str(retained)
