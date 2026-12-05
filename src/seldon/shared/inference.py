"""C1/C4/C18/I10; R8/R12/R13: recorded strict calls and two bounded transport recoveries."""

import json
import time
from dataclasses import replace
from pathlib import Path

from . import answers, features, questions
from .answers import ConsumptionFailure, Mismatch, normalised, recorder
from .providers import NATIVE, Deadline, Frozen, ProviderFailure, ResumeUnavailable, lead2_call, role_for
from .schema import obj


def correct(store, source, answer, errors):
    """Return mechanical errors once, retaining the model's explanation and unchecked evidence."""
    attempt = store.read(source)["attempt"]
    if errors and "correction_note" not in answer and any(
        row["attempt"] == attempt for _, _, row in store.records("call_session")
    ):
        raise Mismatch("answer", "\n".join(dict.fromkeys(errors)))
    if errors or "correction_note" in answer:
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
    if question["facts"].get("Candidate") != candidate or any(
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


def call(store, provider, question, unit=None, check=lambda answer: None, retries=2, binding=None,
         consume=lambda source, answer: None, field="answer", retained=None, normalise=None, completed=None,
         repair=None):
    kickoff = store.read(store.cursor().kickoff)
    setup = kickoff["setup"]
    from .model_settings import effective
    labels = effective(store, setup)
    if kickoff.get("mode") == "lead2":
        question = {**question, "execution": {**question["execution"], "lead2": True}}
    fresh = lead2_call(question)
    kind = question["kind"]
    role = role_for(kind, {})
    chosen = labels.get(role, {})
    copilot = chosen.get("provider") == "copilot"
    attempt = None
    execution = question.get("execution", {})
    lead, walk = execution.get("lead"), execution.get("walk")
    session = execution.get("session")
    if session and chosen.get("provider"):
        attempts = {ref: row for ref, _, row in store.records("attempt")}
        for _, _, row in reversed(store.records("call_session")):
            if row["session"] == session:
                previous_provider = attempts[row["attempt"]]["provider"].get("provider")
                if previous_provider and previous_provider != chosen["provider"]:
                    session = None
                break
    if copilot and not session:
        # Reopening an unchanged paused question uses the session the provider actually opened.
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

    def invoke(current):
        nonlocal attempt, session, completed
        if completed:
            attempt, raw, session = completed
            completed = None
            if session:
                store.record("call_session", {"attempt": attempt, "session": session})
            return raw
        if unit:
            current = {**current, "execution": {**current["execution"], "session": store.unit(unit).thread}}
        previous, resumed_frozen = attempt if correction is not None and fresh else None, False
        for recovery in range(4 if fresh else 3):
            if lead or walk or fresh or copilot:
                current = {**current, "execution": {**current["execution"], "session": session}}
            if chosen != setup.get("providers", {}).get(role, {}):
                current = {**current, "execution": {**current["execution"], "providerChoice": chosen}}
            started_at, begin = time.time(), time.monotonic()
            timeout = None if fresh else provider.timeout_for(kind, execution) if hasattr(
                provider, "timeout_for") else 30
            quiet = provider.silence_for(current) if fresh and hasattr(provider, "silence_for") else None
            with store.transaction():
                qref = store.record("question", current)
                attempt = store.record("attempt", {"operation": kind, "question": qref,
                    "unit": unit, "provider": chosen,
                    **({"deadline": started_at + timeout} if timeout is not None else {}),
                    **({"silenceWindowSeconds": quiet} if quiet is not None else {}),
                    "retryOf": previous, "startedAt": started_at,
                    **({"number": recovery + 1} if normalise else {})})
                if unit:
                    store.unit(unit, replace(store.unit(unit), callAttempt=attempt))

            native_folder = None

            def started(folder, attempt_ref=attempt):
                nonlocal native_folder
                native_folder = folder
                if unit:
                    with store.transaction():
                        store.unit(unit, replace(store.unit(unit), callFolder=str(folder)))
                store.record("call_started", {"attempt": attempt_ref, "folder": str(folder)})

            try:
                if hasattr(provider, "invoke"):
                    raw, thread = provider.invoke(current, started)
                    if unit and thread:
                        with store.transaction():
                            store.unit(unit, replace(store.unit(unit), thread=thread))
                    elif (lead or walk or fresh or copilot) and thread:
                        session = thread
                        store.record("call_session", {"attempt": attempt, "session": thread})
                    return raw
                return provider(current)
            except ProviderFailure as error:
                store.record("provider_failure", {"attempt": attempt, "reason": str(error),
                    "transient": error.transient, "cleanupVerified": error.cleanup_verified,
                    "receipt": error.receipt, **({"session": error.session} if walk or copilot else {}),
                    **({"resumeUnavailable": True}
                       if execution.get("checkerTarget") and isinstance(error, ResumeUnavailable) else {})})
                if fresh and isinstance(error, Frozen):
                    if not error.cleanup_verified:
                        raise
                    session = error.session or session
                    if session:
                        store.record("call_session", {"attempt": attempt, "session": session})
                    if resumed_frozen:
                        raise
                    resumed_frozen = True
                    if session and kind == "WORK" and correction is None:
                        current = {**current, "renderContext": {**current["renderContext"],
                            "resumePrompt": "Continue from the existing files and your last step."}}
                    previous = attempt
                    continue
                same_session = copilot and current["facts"].get("Exact corrections")
                if (session and not same_session and (fresh or lead and features.enabled("leadBoundProof"))
                        and isinstance(error, ResumeUnavailable) and error.cleanup_verified):
                    session, previous = None, attempt
                    if execution.get("checkerTarget"):
                        current = {**current, "facts": {**current["facts"],
                            "Checker session": "Replacement provider thread. Resume from the recorded scopes."}}
                    continue
                if walk:
                    session = session or error.session
                    if not (session and recovery < 2 and isinstance(error, Deadline) and error.cleanup_verified):
                        raise
                    previous = attempt
                    continue
                if (isinstance(error, ResumeUnavailable) or not error.transient
                        or not error.cleanup_verified or unit and isinstance(error, Deadline)
                        or lead):
                    raise
                if recovery - resumed_frozen >= 2:
                    raise RuntimeError(f"{error}; receipt: {error.receipt}") from error
                previous = attempt
            finally:
                if fresh:
                    receipt = native_folder / "result.json" if native_folder else None
                    measured = json.loads(receipt.read_bytes()) if receipt and receipt.is_file() else {}
                    used = measured.get("usage")
                    cached = used.get("cached_input_tokens", 0) if used else None
                    usage = ({"fresh_input_tokens": used["input_tokens"] - cached,
                              "cached_input_tokens": cached, "output_tokens": used["output_tokens"]}
                             if used else None)
                    store.record("lead2_call_metric", {"attempt": attempt, "kind": kind,
                        "elapsedSeconds": measured.get("seconds", time.monotonic() - begin),
                        "freshPlusOutputTokens": measured.get("freshPlusOutputTokens"),
                        "frozen": measured.get("frozen", False), "usage": usage,
                        **({"reasoningSummary": measured["reasoningSummary"],
                            "reasoningSummaryFallback": "reasoningSummaryFallback" in measured}
                           if "reasoningSummary" in measured else {})})

    changes = []

    def recorded(body):
        changes[:] = body.get("normalisations", [])
        return store.record("provider_reply", {"attempt": attempt, "finishedAt": time.time(), **body})

    original, correction, apply_patch = question, None, None
    while True:
        if retained:
            body = store.read(retained)
            attempt, answer = body.get("attempt"), body["answer"]
        else:
            answer = questions.ask(invoke, question, recorded,
                                   retries=1 if copilot else 0 if normalise else retries,
                                   normalise=normalise, correct_schema=copilot)
        try:
            if apply_patch:
                answer = apply_patch(answer)
            # Only answer-to-record work belongs here; provider calls and execution stay outside.
            # Roll back partial records so an exact correction never applies an answer twice.
            with store.transaction():
                record = recorder(store)
                if kind == "ARCHITECT" and original["facts"].get("Previous architecture") and "scope" not in answer:
                    from seldon.orchestrator import architecture
                    facts = original["facts"]
                    previous = facts["Previous architecture"]
                    finished = len(previous["waves"]) - len(facts.get("Remaining waves", previous["waves"]))
                    answer = {**architecture.merge(previous, answer, completed=previous["waves"][:finished], record=record),
                              "why": answer["why"]}
                    current = store.cursor().wave
                    if len(answer["waves"]) < current:
                        # Steering after closed waves needs a next wave. Normalise when the answer
                        # carries commitments no wave holds; otherwise ask once in plain words.
                        planned = {c for w in answer["waves"] for c in w["commitments"]}
                        open_ = sorted({c for a in answer["areas"] for c in a["commitments"]} - planned)
                        if open_:
                            wave = {"goal": "Deliver the requested change", "commitments": open_}
                            answer["waves"].append(normalised(record, "waves", None, wave,
                                "Added a wave for the unplanned commitments."))
                        else:
                            raise Mismatch("waves", f"Seldon has closed {current - 1} wave(s) and is planning "
                                f"wave {current}, but your waves list has {len(answer['waves'])}. Add the "
                                "next wave: its goal and the commitments it delivers for the requested change.")
                if answer.get("verdict") != "uncertain":
                    if answer.get("verdict") == "gap" and not answer["gaps"]:
                        raise Mismatch("gaps", "Seldon expected the corrections behind a gap verdict; "
                            "got an empty gaps list. Send the gaps, or a satisfied verdict.")
                    if "gaps" in answer:
                        verdict = "gap" if questions.must_fix(answer) else "adequate" if kind == "REVIEW" else "satisfied"
                        answer = {**answer, "verdict": normalised(record, "verdict", answer["verdict"], verdict,
                            f"Used the recorded findings to set the {kind} verdict to {verdict}.")}
                    checked = check(answer)
                    if kind == "ALIGN" and checked:
                        changes.extend(checked)
                if answer.get("verdict") == "uncertain" and kind == "JUDGE":
                    answer = {**answer, "verdict": "not judged", "gaps": []}
                result = retained or store.record("answer", {"attempt": attempt, "kind": kind, "unit": unit,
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
            store.record("consumption_failure", {"attempt": attempt, "kind": kind,
                "field": failed_field, "reason": reason, "exceptionType": type(error).__name__,
                "answer": answer})
            if fresh and isinstance(error, Mismatch) and correction is None and session:
                correction, retained = reason, None
                if repair:
                    question, apply_patch = repair(original, reason, answer)
                    continue
                schema = original["schema"]
                flat = original["renderContext"].get("flatAnswer")
                fields = (schema if flat else schema["properties"]["answer"])["properties"]
                corrected = obj(**fields, correction_note={"type": "string"})
                prompt = (f"{reason}\nReturn your previous answer with those fixes. If a fix cannot be made, "
                          "omit that item and give the reason and what you observed in correction_note. "
                          "Otherwise leave correction_note empty.")
                question = {**original, "prompt": prompt, "schema": corrected if flat else obj(answer=corrected),
                            "facts": {} if flat else {"Owner's words": ""}}
                continue
            if (normalise is not None or correction is not None or not features.enabled("answerRepair")
                    or (walk or kind == "RECEIPT") and features.enabled("leadPlausibleGuard")):
                raise ConsumptionFailure(f"Seldon's fault using {kind}.{failed_field}: {reason}") from error
            correction = {"Rejected answer": answer, "Errors": [reason]}
            retained = None
            question = {**original, "facts": {**original["facts"], "Exact corrections": [correction]}}
