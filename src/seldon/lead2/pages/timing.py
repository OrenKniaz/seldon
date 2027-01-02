"""C20/P11: project recorded Lead phase time and native usage."""

from pathlib import Path

from seldon.lead2.common.chat import current_activity_attempts
from seldon.shared import copilot, model_settings
from seldon.shared.providers import token_breakdown
from seldon.shared.store import side

PHASES = {
    "LEAD2-PREVIEW": "preview",
    "LEAD2-ALIGN": "planning_pre_spec", "LEAD2-STACK": "planning_pre_spec",
    "LEAD2-SPEC": "planning_spec", "LEAD2-PLAN-DIRECTION": "planning_spec",
    "LEAD2-REQUIRED-PROOF": "planning_spec", "LEAD2-W3": "walk", "LEAD2-LOOK": "walk", "LEAD2-LEAN-CHECK": "walk",
    "LEAD2-HUNT": "walk", "LEAD2-WALK": "walk", "REVIEW": "planning_review",
    "WORK": "build", "LEAD2-CHUNK": "build", "LEAD2-STEER": "build", "LEAD2-BUILD-DIRECTION": "build",
    "LEAD2-WALK-DIRECTION": "walk", "LEAD2-REPAIR-DIRECTION": "walk", "LEAD2-SCOPE-DIRECTION": "build",
}
USAGE = ("fresh_input_tokens", "cached_input_tokens", "output_tokens")


def call_label(metric):
    route = metric.get("routedModel") or "model not reported"
    if not metric.get("routedModel") and (model := metric.get("requestedModel")):
        route += f" (requested {model})"
    return " · ".join(filter(None, (metric.get("role"), metric["attempt"], route, metric.get("stop"))))


def walk_calls(store, target):
    return [call_label(row) for _, _, row in store.records("lead2_call_metric")
            if row.get("walkTarget") == target]


def time_and_cost(store):
    phases = {key: {"seconds": 0.0, "rounds": 0, "usageMissing": 0, **dict.fromkeys(USAGE, 0)}
              for key in dict.fromkeys(PHASES.values())}
    metrics = {row["attempt"]: row for _, _, row in store.records("lead2_call_metric")}
    folders = {row["attempt"]: Path(row["folder"]).name for _, _, row in store.records("call_started")}
    attempts = store.records("attempt")
    review_rounds = 0
    for ref, _, row in attempts:
        phase = PHASES.get(row["operation"])
        if not phase:
            continue
        entry = phases[phase]
        metric = metrics.get(ref, {})
        if metric and (phase == "walk" or metric.get("routedModel")):
            entry.setdefault("calls", []).append(call_label(metric))
        if row["operation"] == "REVIEW" and not row.get("retryOf"):
            review_rounds += 1
        entry["rounds"] += 1
        entry["seconds"] += metric.get("elapsedSeconds") or 0
        usage = metric.get("usage")
        if metric and not usage and ref in folders and row.get("provider", {}).get("provider") == "copilot":
            # Older receipts omitted usage. Read the retained stream without rewriting the run.
            stream = side(store.project) / "calls" / folders[ref] / "stdout.bin"
            if stream.is_file():
                usage = token_breakdown(copilot.usage(stream.read_text("utf-8", errors="replace")))
        if usage:
            if usage.get("approximate"):
                entry["approximate"] = True
            for key in USAGE:
                entry[key] += usage[key]
        elif metric:
            entry["usageMissing"] += 1
    offered = {ref: row["offeredAt"] for ref, _, row in store.records("decision_request") if "offeredAt" in row}
    submitted = {(r["request"], r["replyId"]): r["submittedAt"]
                 for _, _, r in store.records("owner_card_submission") if "submittedAt" in r}
    waited = 0.0
    for _, _, row in store.records("user_words"):
        if "receivedAt" in row and row.get("request") in offered:
            sent = submitted.get((row["request"], row.get("replyId")), row["receivedAt"])
            waited += max(0.0, sent - offered.pop(row["request"]))
    cursor = store.cursor()
    active, started = None, None
    if not (cursor.failure or cursor.decision):
        for ref, _, row in reversed(current_activity_attempts(store, attempts)):
            if phase := PHASES.get(row["operation"]):
                if ref not in metrics:
                    active, started = phase, row.get("startedAt")
                break
    return {"phases": phases, "routes": model_settings.routes(attempts, metrics),
            "active": active, "activeStartedAt": started,
            "ownerWaitSeconds": waited, "reviewRounds": review_rounds}
