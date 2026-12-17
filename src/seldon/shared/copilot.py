"""C1/C4/C18/C20: GitHub Copilot CLI transport and native receipts."""

import os
import re
import shutil
import uuid
from pathlib import Path

from .claude import events
from .store import encode

MODELS = dict(planner="gpt-6.2-sol", reviewer="gpt-6.2-sol", judge="gpt-6.2-sol",
              build="gpt-6.1-sol", demo="gpt-6.1-sol", decider="gpt-6-luna")


def executable(node):
    # On Windows the npm shim is a batch file. Start the same loader without a shell.
    if os.name == "nt" and node and (shim := shutil.which("copilot.cmd")):
        entry = Path(shim).parent / "node_modules/@github/copilot/npm-loader.js"
        if entry.is_file():
            return [node, str(entry)]
    binary = shutil.which("copilot.exe" if os.name == "nt" else "copilot")
    return [binary] if binary else None


def fusion(model):
    return model == "fusion" or model.startswith("fusion:")


def tier(model):
    return model.partition(":")[2] or None


def command(setup, config, folder, worker, session, images):
    # The full question arrives on stdin. Windows command lines have a 32K limit.
    line = [*setup["copilotCommand"], "--output-format", "json", "-C", str(config["cwd"]),
            "--yolo", "--no-ask-user",
            "--disable-builtin-mcps", "--disable-mcp-server", "seldon", "--sync-session=off",
            "--deny-tool", "shell(gh:*)", "--deny-tool", "shell(git push)"]
    if not config.get("projectRules"):
        line.append("--no-custom-instructions")
    if config.get("inspectProject"):
        line += ["--available-tools", "view", "grep", "glob"]
    model = config["model"]
    if fusion(model):
        line += ["--model", "fusion"]
        if preference := tier(model):
            line += ["--auto-tier", preference]
    else:
        line += ["--model", model, "--reasoning-effort", config["effort"]]
    if session:
        line += ["--resume", session]
    else:
        line += ["--session-id", str(uuid.uuid4())]
    return line + [arg for path in images for arg in ("--attachment", str(path))]


def prompt(images):
    return ""


def question(prompt, instructions, schema):
    return (f"{instructions}\n\n{prompt}\n\n"
            "Do not run gh or git push, or read .env files or sealed directories.\n"
            "Return exactly one final JSON object. Use no Markdown fences or surrounding prose.\n"
            f"Required JSON schema:\n{encode(schema)}")


def answer(output):
    final = None
    for event in events(output):
        data = event.get("data", {})
        if event.get("type") == "session.error":
            raise RuntimeError(data.get("message", "Copilot session error"))
        if event.get("type") == "assistant.message" and not data.get("toolRequests"):
            final = data.get("content")
    if not isinstance(final, str):
        raise RuntimeError("Copilot stream has no final assistant message")
    return final


def session(output):
    for event in events(output):
        if event.get("type") in {"session.start", "session.resume"}:
            if identifier := event.get("data", {}).get("sessionId"):
                return identifier
        if event.get("type") == "result":
            return event.get("sessionId")
    return None


def errors(output):
    return [encode(event) for event in events(output) if event.get("type") == "session.error"]


QUOTA_STATUSES = (402, 429)
PAUSE_STATUSES = (401, 403, *QUOTA_STATUSES)


_LIMIT = r"(?:prompt budget|context (?:length|window|limit))"
_OVERFLOW = re.compile(rf"\b(?:exceeds? (?:the )?(?:model's )?(?:maximum )?{_LIMIT}|{_LIMIT} exceeded)\b", re.I)


def rejected_before_generation(output):
    """Only an explicit input overflow in a saved CLI error invalidates an idle thread."""
    rejected = False
    for event in events(output):
        kind = event.get("type")
        if kind in {"model.call_start", "assistant.message", "assistant.usage",
                    "tool.execution_start", "tool.execution_complete"}:
            return False
        if kind == "session.error":
            data = event.get("data", {})
            if data.get("statusCode") in PAUSE_STATUSES:
                return False
            if not _OVERFLOW.search(str(data.get("message", "")).replace("_", " ")):
                return False
            rejected = True
    return rejected


def failure(output):
    for event in events(output):
        if event.get("type") == "session.error":
            data = event.get("data", {})
            status = data.get("statusCode")
            if status in PAUSE_STATUSES:
                return status, data.get("message")
    return None, None


def pause_reason(status, message):
    if status == 403:
        return f"Copilot denied the request: {message or 'No details provided.'}"
    if status == 401:
        return f"Copilot sign-in required. {message or 'Run copilot login.'}"
    return f"Copilot paused. {message or 'Check Copilot usage.'}"


def billing(output):
    return next((event.get("usage") for event in events(output) if event.get("type") == "result"), None)


def routed_model(output):
    models = {}
    for event in events(output):
        if event.get("parent_tool_use_id"):
            continue
        if event.get("type") in {"model.call_start", "assistant.usage"}:
            data = event.get("data", {})
            if not isinstance(data, dict) or data.get("parentToolCallId"):
                continue
            model = data.get("model")
        elif event.get("type") == "assistant" and isinstance(event.get("message"), dict):
            model = event["message"].get("model")
        else:
            model = event.get("model")
        if isinstance(model, str) and model:
            models[model] = None
    return ", ".join(models) or None


def usage(output):
    counts = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    known = False
    generated = context = 0
    prompt = {}
    for event in events(output):
        kind = event.get("type")
        data = event.get("data", {})
        if kind == "assistant.message":
            generated += data.get("outputTokens") or 0
        elif kind == "session.usage_checkpoint":
            for row in data.get("promptCacheBreakState") or ():
                prompt = row.get("models", {}).get(row.get("lastActiveModel"), prompt)
        elif kind == "tool.execution_complete":
            metrics = (data.get("toolTelemetry") or {}).get("metrics") or {}
            context = metrics.get("context_current_tokens") or context
        if kind != "assistant.usage":
            continue
        if data.get("inputTokens") is None or data.get("outputTokens") is None:
            continue
        known = True
        cached = data.get("cacheReadTokens") or 0
        counts["input_tokens"] += data["inputTokens"]
        counts["cached_input_tokens"] += cached
        counts["output_tokens"] += data["outputTokens"]
    if known:
        return counts
    # Checkpoints and context sizes are snapshots, not additive per-tool charges.
    inputs = prompt.get("prompt_tokens") or round(context)
    if inputs or generated:
        return {"input_tokens": inputs, "cached_input_tokens": prompt.get("cache_read") or 0,
                "output_tokens": generated, "approximate": True}
