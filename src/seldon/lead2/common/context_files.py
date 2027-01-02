"""Read-only inputs for one assignment. Keep the recorded facts intact for recovery and review."""

import json
import re
from datetime import date
from pathlib import Path
from textwrap import shorten

TESTS = "Test these yourself before you return done"
PRODUCT = "Whole product"
FILES = {"Approved spec": "spec.json", PRODUCT: "product.json", TESTS: "tests.json",
         "Plan references": "references.json",
         "Owner decisions": "decisions.json", "Approved changes": "changes.json"}
INLINE = {"On hold. Do not build or test", "Test tools",
          "Runtime", "Approved look", "Access and local substitutes", "Granted checks",
          "Owner's change", "Owner's direction", "Owner notes", "Owner's words", "Planner direction", "Bead feedback",
          "Replay argv", "Integration repair", "Crossing checks", "Exact corrections"}


def _write(path, value):
    # Every turn gets a new, private directory. Publish the path only after staging all inputs.
    text = value if path.suffix == ".md" else json.dumps(value, ensure_ascii=False, indent=2)
    path.write_bytes(text.encode())
    path.chmod(0o444)


def _title(text):
    # Display labels only. No entry or part of its source is discarded.
    return shorten(text, width=54, placeholder="…")


def _decisions(store, rows):
    from seldon.lead2.planning import align_questions, alignment

    choices = align_questions.decisions(alignment.state(store))
    dates = {row["request"]: date.fromtimestamp(row["receivedAt"]).isoformat()
             for _, _, row in store.records("user_words") if row.get("receivedAt") and not row.get("rejected")}
    lines = []
    for key, row in rows.items():
        if isinstance(row, str):
            request, pick = choices[key]
            ref = request.partition("/")[0]
            title = _title(pick["question"])
            answer = align_questions.picked_label(pick)
        else:
            ref = row.get("request", key)
            answer = row["answer"]
            if "directed" in row:
                title = f"Owner-directed revision {row['revision']} · {_title(row['directed'])}"
            elif "revision" in row:
                title = f"Approved revision {row['revision']} · {_title(row['approved'])}"
            elif "proposal_revision" in row:
                title = f"Proposal {row['proposal_revision']} (not approved)"
            elif "question" in row:
                title = row["question"]
            else:
                title = row.get("check", "Approved waves")
        lines.append(f"{key} {title} · {answer} · {dates.get(ref, 'undated')}")
    return "\n".join(lines)


def _recipe(guide, source):
    path, _, anchor = source.get("fresh_copy_guide", "").replace("\\", "/").partition("#")
    if path and not anchor:
        recipe = source.get("launch_recipe", "").replace("\\", "/")
        match = re.search(re.escape(path) + r"#([\w-]+)", recipe)
        anchor = match[1] if match else ""
    if not anchor:
        return ""
    start = None
    for heading in re.finditer(r"^(#{1,6})[ \t]+(.+)$", guide, re.M):
        if start is not None:
            if len(heading[1]) <= level:
                return guide[start:heading.start()]
        elif re.sub(r"[^\w -]", "", heading[2]).strip().lower().replace(" ", "-") == anchor.lower():
            start, level = heading.start(), len(heading[1])
    return guide[start:] if start is not None else ""


def work(store, question):
    facts, execution = question["facts"], question["execution"]
    folder = Path(execution["evidence"]).with_name("context")
    folder.mkdir(parents=True)
    for key, name in FILES.items():
        _write(folder / name, facts.get(key, {}))
    demo = dict(facts.get("Last demonstration", {}))
    guide = demo.pop("guide", "")
    _write(folder / "guide.md", guide)
    brief = {"Owner decisions": _decisions(store, facts["Owner decisions"])}
    if demo:
        brief["Last demonstration reply"] = demo["words"]
        source = store.read(store.read(demo["point"])["source"])
        demo.update(guide="guide.md", source=source.get("fresh_copy_guide"), recipe=source.get("launch_recipe"))
        if section := _recipe(guide, source):
            brief["Last demonstration recipe"] = section.replace("\r\n", "\n")
    _write(folder / "last-demo.json", demo)
    assignment = {k: v for k, v in facts.items() if k not in FILES and k != "Last demonstration"}
    _write(folder / "assignment.json", dict(assignment, candidate=execution["mission"]["base"],
                                           revision=execution["revision"], instructions=question["prompt"],
                                           schema=question["schema"], files=FILES | {"Last demonstration": "last-demo.json"}))
    for key in ("Remaining outcomes", TESTS):
        labels = facts["Plan references"] if key == TESTS else facts[key]
        if key in facts:
            brief[key] = "\n".join(f"{ref} {_title(labels[ref])}" for ref in facts[key])
    if progress := facts.get("Previous progress"):
        brief["Open progress"] = {key: _title(row.get("need") or row.get("progress", ""))
                                  for key, row in progress.items() if row["status"] != "met"}
    if held := facts.get("Verification on hold"):
        brief["Verification on hold"] = list(held)
    if repairs := facts.get("Repair records"):
        brief["Repair records"] = {k: row["reason"] for batch in repairs.values()
                                   for k, row in batch["findings"].items()}
    question["renderContext"] = dict(question["renderContext"], brief=brief, folder=str(folder))
