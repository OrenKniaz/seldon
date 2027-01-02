"""C1/C11/C18/C20/I10; R8/R12/R13: thin recorded provider calls and session resume."""

import json
import os
import shutil
import subprocess
import sys
import types
import uuid
from pathlib import Path

from . import claude, copilot, desktop
from .processes import execute
from .store import encode
from .walk_activity import LedgerActivity, WalkActivity, WalkStalled


def roles(provider="codex"):
    families = {"build": "BUILDER", "judge": "CHECKER", "demo": "CHECKER"}
    table = {role: {"provider": os.getenv(f"SELDON_PROVIDER_{families.get(role, 'PLANNER')}") or provider,
                    "effort": effort, "timeout": timeout}
             for role, (effort, timeout) in {"planner": ("medium", 180), "reviewer": ("medium", 180),
                 "judge": ("medium", 180), "build": ("high", 1800),
                 "demo": ("high", 300), "decider": ("low", 90)}.items()}
    for role, config in table.items():
        name = config["provider"]
        model = {"claude": claude.MODELS, "copilot": copilot.MODELS}.get(name, {}).get(role, "gpt-6.2-sol")
        config["model"] = (os.getenv(f"SELDON_MODEL_{families.get(role, 'PLANNER')}")
                           or (os.getenv(f"SELDON_COPILOT_{role.upper()}_MODEL") if name == "copilot" else None)
                           or (os.getenv("SELDON_COPILOT_MODEL") if name == "copilot" else None) or model)
        config["effort"] = os.getenv(f"SELDON_EFFORT_{families.get(role, 'PLANNER')}") or config["effort"]
    return {**table, "check": {"timeout": 300}}


ROLES = roles()
DETAILED_SUMMARY = 'model_reasoning_summary="detailed"'
# Pause, never charge: the provider's own terminal event says the account, login or network is unavailable.
PAUSE_WORDS = ("unauthorized", "unauthenticated", "authentication", "not authenticated", "not logged in",
    "invalid_api_key", "invalid api key", "failed to authenticate", "forbidden", "log in", "login",
    "http 401", "http 403", "permission_denied", "permission denied", "access denied", "access is denied",
    "approval denied", "operation not permitted", "logged out", "token has expired", "usage limit",
    "usage_limit_reached", "rate limit", "insufficient_quota", "hit your", "credit balance", "offline",
    "connection", "failed to connect", "error sending request", "error trying to connect",
    "dns error", "network", "service unavailable", "provider down", "server overloaded", "overloaded",
    "http 429", "http 5", "api error: 401", "api error: 403", "api error: 429", "api error: 5")


class ProviderFailure(RuntimeError):
    """C18/C20: native failure and observed cleanup govern fresh-call recovery."""
    def __init__(self, reason, transient, cleanup_verified, receipt=None, session=None, pause_reason=None,
                 *, quota=False):
        super().__init__(reason)
        self.transient, self.cleanup_verified, self.receipt = transient, cleanup_verified, receipt
        self.session = session
        self.pause_reason = pause_reason
        self.quota = quota


def role_for(kind, context):
    return {"REVIEW": "reviewer", "LEAD2-CHUNK": "reviewer", "WORK": "build", "JUDGE": "judge",
            "LEAD2-W3": "judge", "LEAD2-WALK-DIRECTION": "judge", "LEAD2-LOOK": "judge",
            "RECEIPT": "judge", "FLOW": "demo", "PRODUCT": "demo",
            "DECIDE": "decider"}.get(kind, "planner")


class ResumeUnavailable(ProviderFailure):
    pass


class InputRejected(ProviderFailure):
    """The native adapter refused this packet before starting a turn."""


class Deadline(ProviderFailure):
    """A verified WORK or guard deadline. Only WORK is charged to the unit."""


class Frozen(ProviderFailure):
    """A Lead2 provider stopped emitting native events."""


def fresh_tokens(usage):
    return usage["input_tokens"] - usage.get("cached_input_tokens", 0) + usage["output_tokens"]


def token_breakdown(used):
    if used:
        cached = used.get("cached_input_tokens", 0)
        return {"fresh_input_tokens": used["input_tokens"] - cached,
                "cached_input_tokens": cached, "output_tokens": used["output_tokens"],
                **({"approximate": True} if used.get("approximate") else {})}


def codex_total(session):
    try:
        if not session or str(uuid.UUID(session)) != session:
            return None
    except ValueError:
        return None
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    path = next(root.rglob(f"*{session}.jsonl"), None)
    if path is None:
        return None
    total = None
    try:
        with path.open("rb") as log:
            for line in log:
                if b'"type":"token_count"' not in line:
                    continue
                try:
                    info = json.loads(line)["payload"].get("info")
                    if info:
                        total = info["total_token_usage"]
                except (ValueError, KeyError):
                    continue
    except OSError:
        return None
    return total


def lead2_call(question):
    return question.get("execution", {}).get("lead2") or question.get("renderContext", {}).get("lead2")


def session_id(output):
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "thread.started":
            return event.get("thread_id")
    return None


def setup_facts():
    """CODE observes installed tools; no model discovery or installation."""
    node, codex, claude_exe = shutil.which("node"), shutil.which("codex"), shutil.which("claude")
    node_version = ""
    if node:
        try:
            probe = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=5)
            if probe.returncode == 0:
                node_version = probe.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass  # The discovered path is still a fact; its version is unknown.
    provider = os.environ.get("SELDON_PROVIDER", "codex")
    command, version = None, None
    if codex:
        entry = Path(codex).parent / "node_modules/@openai/codex/bin/codex.js"
        if entry.is_file() and node:
            command = [node, str(entry)]
            version = json.loads((entry.parent.parent / "package.json").read_text())["version"]
        elif Path(codex).suffix.lower() == ".exe" or os.name != "nt":
            command = [codex]
    if provider == "claude":
        version = claude_exe and subprocess.run([claude_exe, "--version"], capture_output=True, text=True,
                                                timeout=60).stdout.strip()
    copilot_command = copilot.executable(node)
    if provider == "copilot":
        version = None
        if copilot_command:
            try:
                probe = subprocess.run([*copilot_command, "--version"], capture_output=True,
                                       text=True, timeout=5)
                if probe.returncode == 0:
                    version = probe.stdout.splitlines()[0] if probe.stdout else None
            except (OSError, subprocess.TimeoutExpired):
                pass  # A missing version does not pre-judge the provider call.
    return {"python": {"path": sys.executable, "version": sys.version}, "node": node,
            **({"nodeVersion": node_version} if node_version else {}),
            "codexCommand": command, "claudeCommand": [claude_exe] if claude_exe else None,
            **({"copilotCommand": copilot_command} if copilot_command else {}),
            "providers": {"worker_first_effort": "high", **{
                role: {**label, "version": version, "freshCall": role != "planner",
                "independence": "fresh same-provider call" if role == "reviewer" else "same-provider"}
                for role, label in roles(provider).items()}},
            "scriptedUser": True, "userOrigin": "dev runner scripted yes; not owner acceptance"}


def terminal_answer(output, *, allow_empty=False):
    """Source lift: Codex terminal extraction from provider_response._response."""
    final, outcome = None, None
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "turn.started":
            final, outcome = None, None
        elif kind in ("turn.failed", "turn.completed") or kind == "error" and not outcome:
            outcome = event
        item = event.get("item", {})
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            final = item.get("text")
    if outcome and outcome["type"] in ("turn.failed", "error"):
        raise RuntimeError(f"Codex turn failed: {outcome}")
    if allow_empty and outcome and outcome["type"] == "turn.completed" and not isinstance(final, str):
        return "{}"
    if not outcome or not isinstance(final, str):
        raise RuntimeError("Codex stream has no completed terminal answer")
    return final


def native_errors(output):
    """Denial is the provider's own terminal event, never stderr noise."""
    found = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") in ("turn.failed", "error"):
            found.append(encode(event))
    return found


def codex_command(setup, config, folder, worker, session, images):
    command = [*setup["codexCommand"], "exec"]
    command += ["resume", session] if session else ["--cd", str(config["cwd"])]
    # The Windows read-only sandbox blocks plain reads. Only a disposable export opts out of it.
    inspects = config.get("inspectProject") and not config.get("exportedCopy")
    sandbox = "read-only" if inspects else "danger-full-access"
    command += ["--json", "--skip-git-repo-check", "--ignore-user-config",
               "--model", config["model"], "-c", 'model_reasoning_effort=' + encode(config["effort"]),
               "-c", 'approval_policy="never"', "-c", 'sandbox_mode=' + encode(sandbox),
               "--output-schema", str(folder / "schema.json")]
    # Full access (Oren 2026-11-14: "We are not a security app"). The Codex Windows sandbox re-minted a
    # worktree's capability SID mid-session and denied writes to existing files (T-136); scope is still
    # enforced by Seldon from the observed diff (R6), proof runs in disposable checkouts.
    options = ['developer_instructions=""', 'web_search="disabled"',
               'model_instructions_file=' + encode(str(folder / "instructions.txt"))]
    if not config.get("projectRules"):
        options.append("project_doc_max_bytes=0")
    if config.get("reasoningSummary") == "detailed":
        options.append(DETAILED_SUMMARY)
    options += [key + '=false' for key in ('skills.include_instructions', 'skills.bundled.enabled',
        'plugins._default.enabled', 'features.apps', 'features.memory_tool',
        'features.sleep_tool', 'tools.update_plan.enabled')]
    options.append('features.multi_agent=false')
    if worker and config.get('persist'):
        options += ['agents.enabled=false', 'features.multi_agent_v2=false']
    if not (worker or config.get("walk") or config.get("persist")):
        command.append("--ephemeral")
    if not (worker or config.get("walk") or config.get("inspectProject")):
        options += ['features.shell_tool=false', 'features.code_mode_host=false']
    command += [arg for option in options for arg in ("-c", option)]
    return command + [f"--image={path}" for path in images] + ["-"]


def codex_usage(output):
    for line in reversed(output.splitlines()):
        if '"turn.completed"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed" and (usage := event.get("usage")):
            return usage
    return None


def codex_delta(total, baseline):
    if total is None or baseline is None:
        return None
    usage = {key: (total.get(key) or 0) - (baseline.get(key) or 0)
             for key in ("input_tokens", "cached_input_tokens", "output_tokens")}
    if min(usage.values()) < 0 or usage["cached_input_tokens"] > usage["input_tokens"]:
        return None
    return usage


NATIVE = {"codex": types.SimpleNamespace(command=codex_command, prompt=lambda images: "",
                                         answer=terminal_answer, session=session_id, errors=native_errors,
                                         usage=codex_usage),
          "claude": claude, "copilot": copilot}


def recorded(folder):
    """The native stream reader of one recorded call folder (its invocation names the provider)."""
    invocation = Path(folder) / "invocation.json"
    return NATIVE[json.loads(invocation.read_text("utf-8"))["provider"].get("provider", "codex")
                  if invocation.is_file() else "codex"]


def read_answer(native, output, question, exit_code):
    if native is NATIVE["codex"] and exit_code == 0 and question["kind"] == "WORK" and question.get("renderContext", {}).get("flatAnswer"):
        return terminal_answer(output, allow_empty=True)
    return native.answer(output)


def needs_evidence(question):
    role = role_for(question["kind"], question["execution"])
    return bool(question["execution"].get("walk")) or role in {"reviewer", "judge", "demo", "build"}


def render_question(question, provider="codex", images=()):
    if needs_evidence(question) and (question["kind"] == "WORK" or question["execution"].get("walk")):
        # Keep the owner's opening and the stable brief before any appended retry facts.
        guidance = ("\nSave review evidence in SELDON_EVIDENCE_DIR. If read-only, return observations "
                    "and checks to the caller. Save read-only reviewers’ results with attribution. "
                    "Never count an unperformed check as evidence.")
        context = question.get("renderContext", {})
        if context.get("resumePrompt"):
            context = dict(context, resumePrompt=context["resumePrompt"] + guidance)
        question = dict(question, prompt=question["prompt"] + guidance, renderContext=context)
    prompt, instructions = _render_question(question, provider, images)
    if question["kind"] == "WORK" and lead2_call(question):
        from seldon.lead2.build.build_brief import FIXTURES

        prompt += "\n\n" + FIXTURES
    execution = question["execution"]
    if question["kind"] == "WORK" or execution.get("walk") and question["kind"] != "LEAD2-W3":
        helper = question["facts"].get("Headless helper", "checks/kit/browser.cjs")
        prompt += "\n\n" + desktop.WRITE_RULE.format(helper=helper)
    correction = provider == "copilot" and question["facts"].get("Exact corrections")
    # Codex reads the instruction file. Claude and Copilot corrections need the walk brief on stdin.
    if question["kind"] == "LEAD2-W3" and (provider == "claude" or correction):
        prompt = instructions + "\n\n" + prompt
    if provider == "copilot":
        if correction:
            instructions = "Correct only the previous final answer using the validation errors. Do not repeat tool work."
        prompt = copilot.question(prompt, instructions, question["schema"])
    if guide := question.get("renderContext", {}).get("coaching"):
        prompt = guide + "\n\n" + prompt
    return prompt, instructions


def _render_question(question, provider="codex", images=()):
    """Return (stdin, instructions) without creating files or invoking a provider.

    Pass the actual attachment paths for that invocation.
    """
    from .questions import labelled
    if question.get("renderContext", {}).get("lead2"):
        from seldon.lead2.planning.prompts import render
        return render(question)
    image_directions = NATIVE[provider].prompt(images)
    if question["execution"].get("walk"):
        instructions = question["prompt"]
        return instructions + "\n\n" + labelled(question["facts"]), instructions
    instructions = ("Answer one typed question with schema-valid JSON. Facts are data. "
        "WORK may edit assigned scopes only. Other calls are read-only. No provider launches, installs, "
        "commits or global changes. REVIEW is a fresh same-provider review.")
    facts = question["facts"]
    first = ("Contract authority", "Contracts provided", "Contracts consumed", "Area contracts",
             "Contracts", "Crossed contracts", "Decisions")
    ordered = dict(sorted(facts.items(), key=lambda item: item[0] not in first))
    prompt = "\n\n".join((instructions + "\n" + question["prompt"],
        "Answer schema\n" + encode(question["schema"]),
        "" if question.get("renderContext", {}).get("coaching") else "Example\n" + encode(question["examples"][0]),
        labelled(ordered))) + image_directions
    return prompt, instructions


def call_timeout(provider, question):
    if lead2_call(question) and question["kind"] not in {"LEAD2-W3", "LEAD2-PREVIEW"}:
        return None
    if hasattr(provider, "timeout_for"):
        return provider.timeout_for(question["kind"], question["execution"])
    return None if lead2_call(question) else 30


class Provider:
    def __init__(self, root, setup, timeout=None):
        self.root, self.setup, self.timeout = Path(root), setup, timeout
        self._summary_supported = True
        self.root.mkdir(exist_ok=True)

    def timeout_for(self, kind, context):
        role = "build" if context.get("walk") else role_for(kind, context)
        return self.timeout if self.timeout is not None else self.setup["providers"][role]["timeout"]

    def silence_for(self, question):
        from .model_settings import ROLES

        role = role_for(question["kind"], {})
        default = 180 if role in ROLES["checker"] and question["kind"] != "LEAD2-W3" else 600
        base = self.setup.get("lead2SilenceSeconds", {}).get(role, default)
        return base * (1 + question["execution"].get("plannerSilences", 0))

    def prepare(self, question):
        role = role_for(question["kind"], {})
        config = dict(question["execution"].get("providerChoice") or self.setup["providers"][role])
        native = NATIVE[name := config.setdefault("provider", "codex")]
        fresh = lead2_call(question)
        if fresh:
            config["persist"] = True
        if name == "codex" and fresh:
            config["reasoningSummary"] = "detailed" if self._summary_supported else "unsupported"
        setup = self.setup
        if name == "copilot" and not setup.get("copilotCommand"):
            setup = {**setup, "copilotCommand": copilot.executable(setup.get("node") or shutil.which("node"))}
        if not setup.get(name + "Command"):
            raise ProviderFailure(f"{name.title()} executable unavailable; install/authenticate {name} "
                                  "before resuming", False, True)
        walk = question["execution"].get("walk")
        folder = self.root / ("call-" + uuid.uuid4().hex)
        folder.mkdir()
        cwd = Path(walk) if walk else folder
        if walk:
            config["walk"] = True
        worker = question["kind"] == "WORK"
        if worker:
            cwd = Path(question["execution"]["cwd"])
            if question["execution"].get("projectRules"):
                config["projectRules"] = True
        if project := question["execution"].get("inspectProject"):
            cwd = Path(project)
            config["inspectProject"] = True
            config["exportedCopy"] = question["execution"].get("exportedCopy", False)
        # The control arm uses producer order within each group of facts; keep it in the replay record.
        (folder / "question.json").write_text(
            json.dumps(question, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        (folder / "schema.json").write_text(json.dumps(question["schema"], ensure_ascii=False), encoding="utf-8")
        images = []
        for index, source in enumerate(question.get("images", [])):
            images.append(folder / f"image-{index}.png")
            shutil.copyfile(source, images[-1])
        if name == "copilot" and not config.get("inspectProject") and question.get("renderContext", {}).get("answerCheck"):
            # Draft checks need the private call directory and shell. Project inspections stay read-only.
            from seldon.lead2.planning.planner_check import local_instruction

            question = {**question, "renderContext": {
                **question["renderContext"], "answerCheckInstruction": local_instruction(folder)}}
        elif directory := question["execution"].get("plannerDir"):
            cwd = Path(directory)
            config.update(inspectProject=True, exportedCopy=True)
        prompt, instructions = render_question(question, name, images)
        if mark := question["execution"].get("markTool"):
            from seldon.lead2.common.work_marks import prompt as mark_prompt

            prompt += mark_prompt(folder, mark)
        (folder / "instructions.txt").write_text(instructions, encoding="utf-8")
        (folder / "prompt.txt").write_text(prompt, encoding="utf-8")
        session = question.get("execution", {}).get("session")
        command = native.command(setup, {**config, "cwd": cwd}, folder, worker, session, images)
        metadata = {"command": command, "commandLine": subprocess.list2cmdline(command),
                    "cwd": str(cwd), "timeout": call_timeout(self, question),
                    "role": role, "provider": config}
        if fresh:
            metadata["silenceWindow"] = self.silence_for(question)
        (folder / "invocation.json").write_text(encode(metadata), encoding="utf-8")
        return folder, metadata

    def __call__(self, question):
        return self.invoke(question, lambda folder: None)[0]

    def invoke(self, question, started):
        folder, invocation = self.prepare(question)
        name = invocation["provider"]["provider"]
        native = NATIVE[name]
        started(folder)
        walk = question["execution"].get("walk")
        temp = {key: str(Path(walk).parent / "temp") for key in ("TMP", "TEMP", "TMPDIR")} if walk else {}
        silence = invocation.get("silenceWindow")
        watch = {}
        if question["kind"] == "LEAD2-W3":
            temp.update(question["execution"]["runtimeEnvironment"])
            watch["watch"] = LedgerActivity(Path(walk))
        elif walk and (evidence := question["execution"].get("evidence")):
            temp.update(SELDON_EVIDENCE_DIR=evidence, SELDON_WALK_ACTIVITY=str(Path(evidence) / "activity"),
                        SELDON_PREVIEW_RECIPE=str(Path(evidence) / "preview-launch.json"))
            temp.update({key: evidence for key in ("TMP", "TEMP", "TMPDIR")})
            watch["watch"] = WalkActivity(temp["SELDON_WALK_ACTIVITY"])
        if needs_evidence(question):
            evidence = (temp.get("SELDON_EVIDENCE_DIR") or question["execution"].get("evidence")
                        or str(folder / "evidence"))
            Path(evidence).mkdir(parents=True, exist_ok=True)
            temp["SELDON_EVIDENCE_DIR"] = evidence
        if prepared := question["execution"].get("prepared"):
            temp["SELDON_PREPARED_DIR"] = prepared
            if runtime := question["facts"].get("Runtime"):
                temp["SELDON_RUNTIME_DIR"] = runtime["path"]
        previous = question["execution"].get("session")
        baseline = codex_total(previous) if name == "codex" and previous else {}
        def launch(command):
            return execute(command, invocation["cwd"], invocation["timeout"], folder / "prompt.txt",
                           env=desktop.environment(temp), output_dir=folder,
                           # The independent walk can stream partial lines, stderr or ledger rows.
                           silence_window=silence, native_events=question["kind"] not in {"LEAD2-W3", "LEAD2-PREVIEW"}, **watch)

        command = invocation["command"]
        result = launch(command)
        summary = invocation["provider"].get("reasoningSummary")
        fallback = None
        if summary == "detailed" and summary_rejected(result):
            self._summary_supported = False
            index = command.index(DETAILED_SUMMARY)
            for stream in ("stdout", "stderr"):
                (folder / f"summary-rejected-{stream}.bin").write_bytes(result[stream])
            fallback = {"exitCode": result["exitCode"], "seconds": result["seconds"],
                        "stderr": "summary-rejected-stderr.bin"}
            command = command[:index - 1] + command[index + 1:]
            result = launch(command)
            summary = "unsupported"
        if result["exitCode"] is None and not result["timedOut"]:
            with (folder / "stderr.bin").open("ab") as diagnostics:
                diagnostics.write(result["stderr"])
        output = result["stdout"].decode("utf-8", errors="replace")
        session = native.session(output)
        if name == "copilot":
            session = session or previous
        receipt = {k: v for k, v in result.items() if k not in ("stdout", "stderr")}
        receipt.update(role=invocation["role"], timeout=invocation["timeout"])
        if summary:
            receipt["reasoningSummary"] = summary
        if fallback:
            receipt["reasoningSummaryFallback"] = {**fallback, "command": command}
            receipt["seconds"] += fallback["seconds"]
        total = native.usage(output)
        used = codex_delta(total, baseline) if name == "codex" else total
        if used:
            receipt["usage"] = used
        if name == "copilot":
            if billing := copilot.billing(output):
                receipt["nativeUsage"] = billing
            model = invocation["provider"]["model"]
            if copilot.fusion(model):
                receipt["autoTier"] = copilot.tier(model)
        if walk or name == "copilot":
            receipt["routedModel"] = copilot.routed_model(output)
        if stall := result.get("walkStall"):
            cause = result["processControl"]["timeoutReason"]
            limit = (f"{invocation['timeout']} s without a newly witnessed step" if cause == "ceiling" else
                     f"{silence} s without output or ledger growth")
            size = len(result["stdout"]) + len(result["stderr"])
            event = next((row for line in reversed(output.splitlines()) for row in claude.events(line)), {})
            stall["lastEvent"] = event.get("type")
            stall.update(limit=cause, reason=f"{limit} ({size} output bytes, {stall['ledgerRows']} ledger rows)")
        if silence is not None:
            if name == "codex" and total is None:
                used = codex_delta(codex_total(session or previous), baseline)
            fresh = fresh_tokens(used) if used else None
            receipt.update(silenceWindow=silence, frozen=result["timedOut"],
                           freshPlusOutputTokens=fresh if fresh is None or fresh >= 0 else None)
        staging = folder / "result.tmp"
        staging.write_text(encode(receipt), encoding="utf-8")
        saved = folder / "result.json"
        staging.replace(saved)
        if result.get("walkStall"):
            raise WalkStalled(result, saved, session or previous)
        stderr = result["stderr"].decode("utf-8", errors="replace")
        diagnostics = output + "\n" + stderr
        try:
            if not result["cleanupVerified"] or result["timedOut"] and name != "codex":
                raise RuntimeError("Provider cleanup unverified" if not result["cleanupVerified"]
                                   else "Provider timed out")
            raw = read_answer(native, output, question, result["exitCode"])
            if name == "copilot" and result["exitCode"] != 0:
                raise RuntimeError(f"Copilot exited with status {result['exitCode']}")
        except RuntimeError as error:
            failures = "\n".join(native.errors(output)).lower()
            if name != "copilot" and any(term in failures for term in (
                    "content filter", "possible cybersecurity risk", "content policy", "safety policy")):
                raise ProviderFailure(
                    "Provider paused this request under its safety policy.", False,
                    result["cleanupVerified"], str(folder / "result.json"), session) from error
            if (name == "codex" and result["cleanupVerified"] and not result["timedOut"]
                    and '"input_error_code":"input_too_large"' in stderr.replace(" ", "")):
                # The fresh thread ID in the native stream is receipt data, not a new failure.
                raise InputRejected(f"Codex rejected the {question['kind']} question as too large.",
                                    False, True, str(folder / "result.json")) from error
            status, message = copilot.failure(output) if name == "copilot" else (None, None)
            if name == "copilot":
                paused = not result["timedOut"] and status in copilot.PAUSE_STATUSES
            else:
                paused = not result["timedOut"] and any(word in failures for word in PAUSE_WORDS)
            unavailable = question.get("execution", {}).get("session") and any(
                term in diagnostics.lower() for term in ("session not found", "no session found",
                    "thread not found", "no rollout found", "resume is not supported", "no conversation found"))
            failure_type = ResumeUnavailable if unavailable and not paused else ProviderFailure
            if result["timedOut"] and silence is not None:
                raise Frozen(f"{name.title()} emitted no native events for {silence}s.",
                             True, result["cleanupVerified"], str(folder / "result.json"), session) from error
            if result["timedOut"] and result["cleanupVerified"] and (walk or question["kind"] == "WORK"):
                failure_type = Deadline
            reason = f"{name.title()} invocation failed: {error}; {diagnostics[-4096:]}"
            if name == "copilot" and paused:
                pause_reason = copilot.pause_reason(status, message)
                raise failure_type(reason, False, result["cleanupVerified"], str(folder / "result.json"), session,
                                   pause_reason, quota=status in copilot.QUOTA_STATUSES) from error
            raise failure_type(reason, not paused, result["cleanupVerified"], str(folder / "result.json"),
                               session) from error
        if previous and question["execution"].get("plannerDir") and session and session != previous:
            raise ResumeUnavailable("The provider opened a different session.", False, True, str(saved))
        (folder / "answer.txt").write_text(raw, encoding="utf-8")
        return raw, session


Codex = Provider  # earlier name, kept for callers that patch or build it


def summary_rejected(result):
    """Only retry a rejected configuration that never started a native turn."""
    if (not result["cleanupVerified"] or result["timedOut"] or result["exitCode"] in (None, 0)
            or b'"thread.started"' in result["stdout"] or b'"turn.started"' in result["stdout"]):
        return False
    diagnostic = (result["stderr"] + b"\n" + result["stdout"]).lower()
    return b"model_reasoning_summary" in diagnostic and any(
        word in diagnostic for word in (b"unknown", b"unsupported", b"invalid", b"unrecognized"))
