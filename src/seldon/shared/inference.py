"""C1/C4/C18/I10; R8/R12/R13: recorded strict calls and two bounded transport recoveries."""

import json
import os
import time
from pathlib import Path

from . import answers, coaching, questions, rule_hits
from .answers import ConsumptionFailure, Mismatch
from .providers import NATIVE, Deadline, Frozen, ProviderFailure, ResumeUnavailable, call_timeout, lead2_call, role_for, token_breakdown
from .schema import declared_fields, obj


def correct(store, source, answer, errors):
    """Only a structurally usable draft can become a proposal."""
    if errors:
        raise Mismatch("answer", "\n".join(dict.fromkeys(errors)))
    if "correction_note" in answer:
        store.record("lead2_correction", {"answer": source, "remaining": errors,
                                          "note": answer.get("correction_note", "")})


def completed_call(store, after, kind, candidate):
    """Find the completed native stream for the latest unanswered call on this target."""
    attempt = next(((ref, row) for ref, _, row in reversed(store.records("attempt"))
                    if int(ref[1:]) > int(after[1:]) and row["operation"] == kind), None)
    if not attempt:
        return None
    ref, row = attempt
    question = store.read(row["question"])
    if question["execution"].get("candidate", question["facts"].get("Candidate")) != candidate or any(
        body["attempt"] == ref for _, _, body in store.records("attempt_end")
    ):
        return None
    folder = next((Path(body["folder"]) for _, _, body in store.records("call_started")
                   if body["attempt"] == ref), None)
    native = NATIVE.get(row["provider"].get("provider"))
    if folder and native and (receipt := folder / "result.json").is_file():
        result = json.loads(receipt.read_bytes())
        if not result["cleanupVerified"] or result.get("walkStall"):
            return None
        try:
            output = (folder / "stdout.bin").read_text("utf-8", errors="replace")
            return question, (ref, native.answer(output), native.session(output))
        except (OSError, RuntimeError):
            return None


def call(store, provider, question, check=lambda answer: None, retries=2, binding=None,
         consume=lambda source, answer: None, field="answer", retained=None, normalise=None, completed=None,
         repair=None, rejected=None, planner_plan=None):
    kickoff = store.read(store.cursor().kickoff)
    setup = kickoff["setup"]
    from .model_settings import ROLES, effective
    labels = effective(store, setup)
    question = {**question, "execution": {**question["execution"], "lead2": True}}
    fresh = lead2_call(question)
    kind = question["kind"]
    role = role_for(kind, {})
    planner = role in ROLES["planner"]
    chosen = labels.get(role, {})
    copilot = chosen.get("provider") == "copilot"
    attempt = None
    execution = question.get("execution", {})
    lead, walk = execution.get("lead"), execution.get("walk")
    session = execution.get("session")
    threaded = planner_plan is not None
    if threaded:
        from seldon.lead2.planning import thread as memory
        session, through, sent = memory.prepare(store, question, chosen, planner_plan)
    elif session and chosen.get("provider"):
        attempts = {ref: row for ref, _, row in store.records("attempt")}
        for _, _, row in reversed(store.records("call_session")):
            if row["session"] == session:
                previous_provider = attempts[row["attempt"]]["provider"].get("provider")
                if previous_provider and previous_provider != chosen["provider"]:
                    session = None
                break
    # The builder already reconciled its native receipt, including an intentional fresh start.
    if copilot and not threaded and not session and not (kind == "WORK" and lead):
        calls = store.records("attempt")
        if calls and (last := calls[-1][2])["operation"] == kind:
            ref = calls[-1][0]
            prior = store.read(last["question"])
            if {**prior, "execution": {**prior["execution"], "session": execution.get("session")}} == {
                **question, "execution": {**execution, "session": execution.get("session")}
            }:
                session = next((row["session"] for _, _, row in reversed(store.records("provider_failure"))
                                if row["attempt"] == ref and not row["transient"]
                                and row["cleanupVerified"] and row.get("session")), None)

    def remember(key, native_session, *, delivered=True):
        marker = {"through": through if delivered else sent} if threaded and not drawing else {}
        store.record("call_session", {"attempt": key, "session": native_session, **marker})

    drawing = False

    def invoke(current):
        nonlocal attempt, session, completed, drawing
        if completed:
            attempt, raw, session = completed
            completed = None
            if session:
                remember(attempt, session)
            return raw
        drawing = threaded and current["execution"].get("drawing")
        if drawing:
            planner_session, session = session, None
        elif threaded:
            current = dict(current, execution=execution)
        previous, silences = attempt if fresh else None, 0
        waits = []
        recoveries = 3 if fresh else 2
        send = current
        for recovery in range(1 + recoveries + (2 if planner else 0)):
            current = send
            restoring = threaded and not drawing and not session and (sent is not None or attempt is not None)
            if restoring:
                current = memory.restore(store, current, planner_plan)
            if lead or walk or fresh or copilot:
                current = {**current, "execution": {**current["execution"], "session": session}}
            if planner and silences:
                current["execution"]["plannerSilences"] = silences
            if chosen != setup.get("providers", {}).get(role, {}):
                current = {**current, "execution": {**current["execution"], "providerChoice": chosen}}
            started_at, begin = time.time(), time.monotonic()
            timeout = call_timeout(provider, current)
            quiet = provider.silence_for(current) if fresh and hasattr(provider, "silence_for") else None
            with store.transaction():
                qref = store.record("question", current)
                attempt = store.record("attempt", {"operation": kind, "question": qref,
                    "unit": None, "provider": chosen, **({"restored": True} if restoring else {}),
                    **({k: execution[k] for k in ("bead", "beadStart")} if "bead" in execution else {}),
                    **({"progressWindowSeconds": timeout} if kind == "LEAD2-W3" else
                       {"deadline": started_at + timeout} if timeout is not None else {}),
                    **({"silenceWindowSeconds": quiet} if quiet is not None else {}),
                    "retryOf": previous, "startedAt": started_at,
                    **({"number": recovery + 1} if normalise else {})})
            native_folder = None

            def started(folder, attempt_ref=attempt):
                nonlocal native_folder
                native_folder = folder
                store.record("call_started", {"attempt": attempt_ref, "folder": str(folder),
                                              **({"background": True} if kind == "LEAD2-PREVIEW" else {})})

            try:
                if hasattr(provider, "invoke"):
                    raw, thread = provider.invoke(current, started)
                    if (lead or walk or fresh or copilot) and thread:
                        session = thread
                        remember(attempt, thread)
                    if drawing:
                        session = planner_session
                    return raw
                return provider(current)
            except ProviderFailure as error:
                action, rule, exhausted = None, "provider-recovery", False
                with store.transaction():
                    failure = store.record("provider_failure", {"attempt": attempt, "reason": str(error),
                        "transient": error.transient, "cleanupVerified": error.cleanup_verified,
                        "receipt": error.receipt, **({"session": error.session} if walk or copilot else {})})
                    same_session = copilot and not threaded and current["facts"].get("Exact corrections")
                    if threaded and error.cleanup_verified and error.session and not isinstance(error, ResumeUnavailable):
                        session = error.session
                        remember(attempt, session, delivered=False)
                    if fresh and isinstance(error, Frozen):
                        if error.cleanup_verified:
                            session = error.session or session
                            if session and not threaded:
                                remember(attempt, session)
                            if planner and quiet is not None:
                                waits.append(f"{quiet / 60:g}")
                            if planner and silences == 2:
                                duration = f" ({', '.join(waits)} minutes)" if waits else ""
                                error.pause_reason = (
                                    f"The planner went quiet three times{duration}. "
                                    "Check that your provider is available, then resume planning.")
                            elif planner or not silences:
                                silences += 1
                                rule = "provider-silence"
                                action = "resume-provider-thread" if session else "retry-provider-call"
                    elif session and not same_session and fresh and isinstance(error, ResumeUnavailable):
                        if error.cleanup_verified:
                            session, action, rule = None, "open-replacement-thread", "provider-session-unavailable"
                    elif walk:
                        session = session or error.session
                        if session and recovery < 2 and isinstance(error, Deadline) and error.cleanup_verified:
                            action, rule = "resume-provider-thread", "provider-deadline"
                    elif error.transient and error.cleanup_verified and not lead and not isinstance(error, ResumeUnavailable):
                        exhausted = recovery - silences >= 2
                        if not exhausted:
                            action = "retry-provider-call"
                            if isinstance(error, Deadline):
                                rule = "provider-deadline"
                    # Verified planner silence extends the next wait without spending transport retries.
                    charged = recovery - silences if planner else recovery
                    if action and charged < recoveries and kind != "LEAD2-PREVIEW":
                        rule_hits.hit(store, rule, attempt, recovery + 1, action, failure)
                        previous = attempt
                        continue
                if exhausted:
                    raise RuntimeError(f"{error}; receipt: {error.receipt}") from error
                raise
            finally:
                if fresh:
                    receipt = native_folder / "result.json" if native_folder else None
                    measured = json.loads(receipt.read_bytes()) if receipt and receipt.is_file() else {}
                    metric = {"attempt": attempt, "kind": kind,
                        "elapsedSeconds": measured.get("seconds", time.monotonic() - begin),
                        "freshPlusOutputTokens": measured.get("freshPlusOutputTokens"),
                        "routedModel": measured.get("routedModel"),
                        **({"walkTarget": execution["walkTarget"], "role": role, "requestedModel": chosen.get("model")}
                           if "walkTarget" in execution else {}),
                        **({"stop": measured["walkStall"]["reason"]} if measured.get("walkStall") else {}),
                        "frozen": measured.get("frozen", False), "usage": token_breakdown(measured.get("usage")),
                        **({"reasoningSummary": measured["reasoningSummary"],
                            "reasoningSummaryFallback": "reasoningSummaryFallback" in measured}
                           if "reasoningSummary" in measured else {})}
                    with store.transaction():
                        ref = store.record("lead2_call_metric", metric)
                        if measured.get("reasoningSummaryFallback"):
                            rule_hits.hit(store, "provider-summary-unsupported", attempt, 1,
                                          "retry-without-summary-setting", ref)

    changes = []

    def recorded(body, retry_count):
        changes[:] = body.get("normalisations", [])
        with store.transaction():
            ref = store.record("provider_reply", {"attempt": attempt, "finishedAt": time.time(), **body})
            if body["errors"] and retry_count is not None:
                rule_hits.hit(store, "provider-schema", attempt, retry_count, "ask-for-exact-correction", ref)
        return ref

    original, correction, apply_patch = question, None, None
    if rejected:
        question, apply_patch = repair(store.read(rejected))
    if not (repair or planner):
        if copilot:
            retries = 1
        elif normalise and kind != "WORK":
            retries = 0
    schema_normaliser = normalise or (declared_fields if planner else None)
    while True:
        if retained:
            body = store.read(retained)
            attempt, answer = body.get("attempt"), body["answer"]
        else:
            answer = questions.ask(invoke, question, recorded, retries=retries,
                                   normalise=schema_normaliser, correct_schema=copilot or planner)
        try:
            if apply_patch:
                answer = apply_patch(answer)
                apply_patch = None
            # Only answer-to-record work belongs here; provider calls and execution stay outside.
            # Roll back partial records so an exact correction never applies an answer twice.
            with store.transaction():
                check(answer)
                result = retained or store.record("answer", {"attempt": attempt, "kind": kind, "unit": None,
                    "answer": answer, "binding": binding})
                for change in changes:
                    store.record("answer_normalisation", {"answer": result, **change})
                consume(result, answer)
                if not retained:
                    store.record("attempt_end", {"attempt": attempt, "result": result, "finishedAt": time.time()})
            return result, answer
        except answers.ContractGap:
            raise  # A missing agreement is a planner decision, not an unusable answer.
        except Exception as error:
            failed_field = error.field if isinstance(error, Mismatch) else field
            reason = (error.reason if isinstance(error, Mismatch) else
                f"Seldon could not use {kind}.{failed_field}: "
                + (str(error) if isinstance(error, ValueError) else
                   f"unexpected {type(error).__name__} while turning this field into records. "
                   "Send this field using the supplied handles and facts; if it repeats, pause for a Seldon fix."))
            # An unbound operation needs fresh context against the retained draft.
            exact = fresh and isinstance(error, Mismatch) and (repair or session and correction is None)
            if exact and apply_patch:
                # A bad patch address cannot replace the draft it was meant to repair.
                draft = store.read(rejected)
                answer = draft["answer"]
                reason = "\n".join(dict.fromkeys([*draft["reason"].splitlines(), reason]))
            disabled = {name.strip() for name in os.getenv("SELDON_OFF", "").split(",")}
            fallback = normalise is None and correction is None and not walk and "answerRepair" not in disabled
            with store.transaction():
                failed = store.record("consumption_failure", {"attempt": attempt, "kind": kind,
                    "field": failed_field, "reason": reason, "exceptionType": type(error).__name__,
                    "answer": answer})
                if exact or fallback:
                    rule_hits.hit(store, "provider-consumption", attempt, 1, "ask-for-exact-correction", failed)
            if exact:
                correction, retained = reason, None
                if repair:
                    question, apply_patch = repair(store.read(failed), failed, rejected)
                    rejected = failed
                    continue
                schema = original["schema"]
                flat = original["renderContext"].get("flatAnswer")
                fields = (schema if flat else schema["properties"]["answer"])["properties"]
                corrected = obj(**fields, correction_note={"type": "string"})
                prompt = ("Return your previous answer with those fixes. If a fix cannot be made, "
                          "omit that item and give the reason and what you observed in correction_note. "
                          "Otherwise leave correction_note empty.")
                question = {**original, "prompt": prompt, "schema": corrected if flat else obj(answer=corrected),
                            "facts": {} if flat else {"Owner's words": ""}}
                question = coaching.retry(question, answer, [reason], field=failed_field)
                continue
            if not fallback:
                raise ConsumptionFailure(f"Seldon's fault using {kind}.{failed_field}: {reason}") from error
            correction = {"Rejected answer": answer, "Errors": [reason]}
            retained = None
            question = coaching.retry(original, answer, [reason], field=failed_field)
            question["facts"] = {**original["facts"], "Exact corrections": [correction]}
