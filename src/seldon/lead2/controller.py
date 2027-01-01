"""C1/C18/C23: run Fresh Lead independently of the legacy execution loop."""

from dataclasses import replace
from subprocess import TimeoutExpired

from seldon.shared import rule_hits

from seldon.shared.decisions import Waiting
from seldon.shared.processes import UncertainCleanup
from seldon.shared.providers import Deadline, Frozen, ProviderFailure
from seldon.shared.questions import AnswerRejected
from seldon.shared.run import Run
from seldon.shared.states import ACCEPTED_RELEASE, LEAD2_READY, LEAD2_WALK, TERMINAL, advance
from . import build, planning, walk
from .planning import release_change
from .common import chat, disk, inbox
from .store import SpecStore


class FreshRun(Run):
    def step(self):
        from seldon.shared import model_settings
        from seldon.lead2.build import environment

        cursor = self.store.cursor()
        if not cursor.decision and (notes := inbox.unread(self.store)):
            # Resume under the same lease. Never interrupt a provider or a candidate write.
            chat.set_paused(self.store, False)
            if cursor.state == "L2-REVIEW" and not cursor.requestedChange and (urgent := inbox.urgent(notes)):
                return advance(self.store, "revise", urgent, review=None).state
            if cursor.state in {LEAD2_WALK, "C"}:
                return advance(self.store, "repair", next(iter(notes))).state
        demo = cursor.decision and self.store.read(cursor.decision)["gate"] in {"Walk decision", "C"}
        if (not cursor.decision or demo) and cursor.state in {LEAD2_READY, LEAD2_WALK, "C"}:
            if environment.consume(self.store, SpecStore(self.store).snapshot().revision, self.provider):
                return cursor.state
        pending = cursor.decision
        if not pending and release_change.review_pending(self.store, self.provider, SpecStore(self.store)):
            return self.store.cursor().state
        if pending and self.store.read(pending)["gate"] == model_settings.GATE:
            model_settings.accept(self.store, self.user)
            return self.store.cursor().state
        if self.store.cursor().state in ACCEPTED_RELEASE | {LEAD2_WALK, "C"}:
            walk.step(self.store, SpecStore(self.store), self.provider, self.user)
            return self.store.cursor().state
        if self.store.cursor().state == LEAD2_READY:
            build.step(self.store, SpecStore(self.store), self.provider, self.user)
            current = self.store.cursor()
            if current.leadReturn and current.leadReturn != cursor.leadReturn:
                disk.checkpoint(self.store, current.leadReturn)
            return current.state
        return planning.step(self.store, self.provider, self.user)

    def run(self, wait=None):
        try:
            chat.set_paused(self.store, False)
            while self.step() not in TERMINAL:
                pass
        except Waiting:
            pass
        except Exception as error:
            cause = error if isinstance(error, ProviderFailure) else error.__cause__
            with self.store.transaction():
                cursor = self.store.cursor()
                reason = _reason(error, cursor.state == LEAD2_READY)
                fault = {"reason": str(error)}
                if isinstance(error, AnswerRejected) and cursor.state in {
                    "ALIGN", "L2-STACK", "L2-SPEC", "L2-REVIEW", "B"
                }:
                    reason = "Seldon couldn’t write the plan down. Resume to try again."
                    fault = {"reason": reason, "details": "\n".join(error.errors)}
                fault = self.store.record("lead2_fault", fault)
                self.store.cursor(replace(cursor, failure=reason))
                if isinstance(cause, ProviderFailure):
                    failures = self.store.records("provider_failure")
                    ref, _, failure = failures[-1] if failures else (fault, None, {"attempt": cursor.kickoff})
                    rule = ("provider-silence" if isinstance(cause, Frozen) else "provider-deadline"
                            if isinstance(cause, Deadline) else "provider-unavailable")
                    action = "pause-for-cleanup" if not cause.cleanup_verified else "pause"
                    rule_hits.hit(self.store, rule, failure["attempt"], 1, action, ref)
                elif isinstance(error, (TimeoutExpired, AnswerRejected, planning.UnusableAnswer)):
                    rule = "git-or-process-timeout" if isinstance(error, TimeoutExpired) else "provider-answer-limit"
                    rule_hits.hit(self.store, rule, cursor.leadReturn or cursor.kickoff, 1, "pause", fault)
            if isinstance(cause, ProviderFailure) and cause.quota and cause.cleanup_verified:
                from seldon.shared import model_settings
                model_settings.suggest_quota(self.store)
        finally:
            self._lease.close()
        return self.store.cursor()


def _reason(error, building):
    if isinstance(error, (planning.UnusableAnswer, AnswerRejected)):
        return str(error)
    cause = error if isinstance(error, ProviderFailure) else error.__cause__
    if (isinstance(error, UncertainCleanup)
            or isinstance(cause, ProviderFailure) and not cause.cleanup_verified):
        return "Waiting for provider process cleanup to be verified."
    if isinstance(cause, ProviderFailure):
        if cause.pause_reason:
            return cause.pause_reason
        if isinstance(cause, Frozen) or str(cause) == "Provider paused this request under its safety policy.":
            return str(cause)
        actor = "Provider" if building else "The planner"
        return actor + (" timed out." if "timed out" in str(cause).lower() else " could not answer.")
    return ("Build" if building else "Planning") + " stopped unexpectedly. See the run log."
