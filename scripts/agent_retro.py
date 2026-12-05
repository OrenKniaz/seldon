"""Resume the recorded agent sessions for the development retro on a completed run."""

import argparse
import json
import re
from contextlib import closing
from pathlib import Path

from seldon.shared import providers
from seldon.shared.desktop import environment
from seldon.shared.processes import execute
from seldon.shared.schema import obj
from seldon.shared.store import Store, encode

ROLES = {"planner": {"LEAD2-ALIGN", "LEAD2-STACK", "LEAD2-SPEC"},
         "builder": {"WORK"}, "walker": {"LEAD2-WALK"}}
FIELDS = ("change", "cited_moment", "how_to_notice", "efficiency_change", "efficiency_moment",
          "estimated_saving", "efficiency_theme", "skill_wanted", "skill_moment", "skill_saving")
QUESTIONS = (
    "1. What ONE change to the process, tools, or your instructions would have made this run easier, "
    "faster or better? Say how we would notice it worked.\n"
    "2. What ONE change would have produced the same quality result with less time or fewer tokens? "
    "Cite the moment and estimate the time or tokens saved. 'Nothing' is valid. For question 2 choose an "
    "existing theme or a short kebab-case name. Use 'nothing' for no change.\n"
    "3. Was there a moment where a ready-made skill (a reusable how-to, script or tool you could have "
    "loaded) would have helped? Name the skill, the moment and what it would have saved, or say no.\n"
)
PLAN_QUESTION = (
    "4. Did the plan tool help you? What did you look up, what was missing or annoying, "
    "and what would you change? If you didn't use it, say so and explain what you used instead."
)


def append(path, body):
    with path.open("a", encoding="utf-8") as output:
        output.write(encode(body) + "\n")


def rows(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line] if path.exists() else []


def sessions(project):
    with closing(Store(project, readonly=True)) as store:
        ended = {row["attempt"] for _, _, row in store.records("attempt_end")
                 if row.get("result") and not store.read(row["result"]).get("interrupted")}
        threads = {row["attempt"]: row["session"] for _, _, row in store.records("call_session")}
        attempts = store.records("attempt")
        for role, operations in ROLES.items():
            latest = next(((ref, row) for ref, _, row in reversed(attempts)
                           if ref in ended and ref in threads and row["operation"] in operations), None)
            if latest:
                ref, row = latest
                scoped = store.read(row["question"])["execution"].get("planTool")
                yield role, (ref, threads[ref], role in {"builder", "walker"} and bool(scoped))


def retro(project, output, roles):
    found = dict(sessions(project))
    output.mkdir(parents=True, exist_ok=True)
    themes = output / "themes.jsonl"
    retros = output / "retros.jsonl"
    prior = rows(retros)
    existing = rows(themes)
    known = sorted({row["theme"] for row in existing})
    codex = providers.setup_facts()["codexCommand"]
    if not codex:
        raise ValueError("Codex executable unavailable.")
    for role in roles:
        if role not in found:
            raise ValueError(f"{role}: no completed agent session.")
        ref, thread, plan = found[role]
        previous = next((row for row in prior if row["source"] == ref and row.get("session") == thread), None)
        if previous:
            record_themes(themes, existing, previous)
            continue
        folder = output / f"{role}-{ref}"
        folder.mkdir()
        fields = (*FIELDS, "plan_tool") if plan else FIELDS
        schema = folder / "schema.json"
        schema.write_text(encode(obj(**{field: {"type": "string"} for field in fields})), "utf-8")
        prompt = folder / "prompt.txt"
        prompt.write_text(
            "Answer about your completed turn. Cite a record or a specific step. Read only task evidence. "
            "Do not read .env files or any sealed benchmark material.\n"
            + QUESTIONS + (PLAN_QUESTION + "\n" if plan else "") + ", ".join(known), "utf-8",
        )
        command = [*codex, "exec", "resume", thread, "--json", "--ignore-user-config",
                   "--skip-git-repo-check", "-m", "gpt-6.1-terra", "-c", 'model_reasoning_effort="medium"',
                   "-c", 'sandbox_mode="read-only"',
                   "-c", 'approval_policy="never"', "-c", 'web_search="disabled"', "-c",
                   "features.multi_agent=false", "-c", "agents.enabled=false",
                   "-c", "features.multi_agent_v2=false",
                   "--output-schema", str(schema), "-"]
        process = execute(command, project, timeout=300, input_path=prompt,
                          env=environment(), output_dir=folder)
        receipt = {key: value for key, value in process.items() if key not in {"stdout", "stderr"}}
        (folder / "result.json").write_text(encode(receipt), "utf-8")
        if process["exitCode"] != 0 or not process["cleanupVerified"]:
            raise ValueError(f"{role}: inspect the native retro receipt in {folder}.")
        reply = json.loads(providers.terminal_answer(process["stdout"].decode("utf-8", errors="replace")))
        if not all(isinstance(reply.get(field), str) for field in fields):
            raise ValueError(f"{role}: incomplete structured retro.")
        row = dict(run=project.parent.name, role=role, source=ref, session=thread, **reply)
        append(retros, row)
        record_themes(themes, existing, row)
        print(f"{role}: {ref}", flush=True)


def record_themes(path, existing, row):
    key = re.sub(r"[^a-z0-9-]+", "-", row["efficiency_theme"].lower()).strip("-") or "nothing"
    for theme in dict.fromkeys((key, "plan-tool") if "plan_tool" in row else (key,)):
        if not any(item["theme"] == theme and item.get("session") == row["session"] for item in existing):
            entry = dict(theme=theme, **row)
            append(path, entry)
            existing.append(entry)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--role", action="append", choices=ROLES)
    args = parser.parse_args()
    retro(args.project.resolve(), args.output.resolve(), args.role or ROLES)
