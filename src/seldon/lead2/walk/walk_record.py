"""C9/C15/C26: candidate-bound observations and release notes."""

from pathlib import Path

from seldon.shared import gitwork, inference, proof
from seldon.lead2.build import build_brief
from seldon.lead2.common.field_access import access_fields
from . import replay
from .owner_guide import owner_text
from .preview import launch_recipe

CATEGORIES = {"quality": "Not high quality", "documentation": "Not documented properly",
              "untested": "Not tested here", "rough": "Known rough edges", "visual": "Visual check"}
RELEASE_SECTIONS = {"weaker": "What's weaker", "untested": "Not tested here", "history": "Earlier evidence"}

def observation(store, ref):
    row = store.read(ref)
    return {**row, "ref": ref, "id": row.get("finding") or ref}

def read_walk(store, ref, run):
    return {**run, "ref": ref, "results": {key: observation(store, value) for key, value in run["results"].items()}}

def current_walk(store, revision):
    walks = store.records("lead2_walk")
    if (walks and "results" in (run := walks[-1][2]) and run["revision"] == revision
            and run["candidate"] == store.cursor().candidate):
        return read_walk(store, walks[-1][0], run)

def review_findings(store, candidate):
    return {f"{ref}:{i}": text for ref, _, row in store.records("lead2_end_review")
            if row.get("candidate", candidate) == candidate for i, text in enumerate(row["notes"], 1)}

def blocks(row, stories):
    return row.get("wrong_or_lost_result") or (row.get("outcome") == "broken"
           and row.get("story") in stories and stories[row["story"]]["priority"] == "must")

def observations(store, run):
    return {row["id"]: row for row in (*run["results"].values(), *(observation(store, r) for r in run["notes"]))}

def _row_record(store, stamp, row, stories, evidence):
    allowed = {p for story in row["stories"] for p in stories[story]["promises"]}
    kind = "lead2_story_result" if row.get("story") else "lead2_release_item"
    return store.record(kind, {**row, **stamp, "promises": sorted(allowed.intersection(row.get("promises", ()))),
                               "artifact": _artifact(evidence, row.get("screenshot"))})

def _open_id(key, remaining, related=()):
    if key in remaining:
        return key
    matches = {ref for ref in remaining if key and ref.startswith(key)} or set(related) or remaining
    return next(iter(matches)) if len(matches) == 1 else ""

def save_walk(store, target, snapshot, last, stories, chosen, prior, request, evidence, workspace, source, answer, *,
              field_ids):
    stamp = dict(source=source, candidate=last["candidate"], revision=snapshot.revision)
    results = {s: ref for s, ref in prior.get("results", {}).items() if s in stories and s not in chosen}
    items = request.get("items", {})
    selected = {key: observation(store, ref) for key, ref in items.items()}
    notes = [ref for ref in prior.get("notes", []) if ref not in items.values() and not store.read(ref).get("build_limit")]
    fields = build_brief.field_checks(last)
    findings = {} if request.get("prior") or prior else review_findings(store, last["candidate"])
    missing, expected = set(chosen), set(selected) | set(findings)
    untried = expected.copy()
    for row in sorted(answer["stories"], key=lambda row: row["story"] not in chosen):
        raw = row["story"]
        if raw in stories and raw not in missing:
            continue
        story = _open_id(raw, missing, [ref for ref in missing if set(row.get("promises", ())) & set(stories[ref]["promises"])])
        if not story:
            continue
        previous = observation(store, ref) if (ref := prior.get("results", {}).get(story)) else {}
        key = previous.get("id", "") if previous.get("outcome") == "broken" or blocks(previous, stories) else ""
        untried.discard(key)
        missing.remove(story)
        results[story] = _row_record(store, stamp, {**row, "story": story, "stories": [story], "kind": "rough",
                                                   "finding": key}, stories, evidence)
    for row in sorted(answer["notes"], key=lambda row: row["finding"] not in expected):
        raw = row["finding"]
        if raw in fields or raw in expected and raw not in untried:
            continue
        available = {key for key in untried if not selected.get(key, {}).get("story")}
        linked = {key for key in available if set(row["stories"]) & set(selected.get(key, {}).get("stories", ()))}
        key = (raw if raw in field_ids and (row["kind"] == "untested" or row["outcome"] == "can't-test-here")
               else _open_id(raw, available, linked) if raw else "")
        untried.discard(key)
        refs = [s for s in row["stories"] if s in stories] or [s for s in selected.get(key, {}).get("stories", []) if s in stories]
        notes.append(_row_record(store, stamp, {**row, "finding": key, "stories": refs}, stories, evidence))
    if missing or untried:
        inference.correct(store, source, answer, ["Give an observation for " + ", ".join(sorted(missing | untried))])
    files = gitwork.paths(store.root.parent, last["candidate"])
    guide = answer["guide_path"].replace("\\", "/").removeprefix("./")
    guide_text = gitwork.git(store.root.parent, "show", f"{last['candidate']}:{guide}") if guide in files else ""
    guide_text = guide_text or prior.get("guide_text", "")
    if not guide_text and not any(store.read(ref)["kind"] == "documentation" for ref in notes):
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "documentation",
            "reason": "A setup guide was not available to the walker.", "stories": []}))
    for key, limit in fields.items():
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "untested", "source": request["delivery"],
            "finding": key, "reason": f"{limit['check']} — {limit['why']}", "stories": [], "build_limit": True}))
    approved_review = store.read(store.cursor().B)["subject"].get("review")
    for ref, _, finding in store.records("lead2_planning_note"):
        if finding["review"] == approved_review and finding["id"] not in fields:
            notes.append(store.record("lead2_release_item", {**stamp, "kind": "untested", "source": ref,
                "finding": finding["id"], "reason": finding["reason"], "stories": [], "build_limit": True}))
    walk = store.record("lead2_walk", {**stamp, "target": target, "final": last["outcome"] == "done",
        "stories": stories, "results": results, "notes": notes, "suite": replay.capture(workspace, last["candidate"]),
        "guide_text": guide_text, "launch": launch_recipe(evidence, files) or prior.get("launch"),
        "missing": sorted(missing | untried)})
    store.record("lead2_release_notes", {"walk": walk, "source": source})


def trace_gaps(store, run, rows):
    delivery = store.read(store.read(run["target"])["delivery"])
    mapped = {row["promise"]: row for row in delivery["code_map"]}
    exercised = {p for row in rows.values() for p in row.get("promises", ())}
    for key, story in run["stories"].items():
        for promise in story["promises"]:
            entry = mapped.get(promise, {})
            missing = [name for name in ("modules", "tests") if not entry.get(name)]
            if promise not in exercised:
                missing.append("walk observation")
            if missing:
                yield f"{story['title']} · {promise[:8]}: missing " + ", ".join(missing) + "."
    for key, fix in delivery.get("fixes", {}).items():
        missing = [name for name in ("cause", "modules", "tests") if not fix.get(name)]
        if missing:
            yield f"{key}: repair has no linked " + ", ".join(missing) + "."


def release_notes(store, run):
    for release, _, record in reversed(store.records("lead2_release_notes")):
        if record["walk"] == run["ref"]:
            break
    else:
        return None
    attempted = [item["defects"] for ref, _, item in store.records("lead2_walk_repair")
                 if int(ref[1:]) < int(run["ref"][1:])]
    approval = store.read(store.cursor().B)["subject"]
    fields = access_fields(store.read(approval["plan"]))
    works, items = [], []
    rows, advice = observations(store, run), record.get("notes", {})
    for key in sorted(rows, key=lambda key: not advice.get(key, {}).get("surprise_later")):
        row, note = rows[key], advice.get(key, {})
        outcome, kind = row.get("outcome"), row["kind"]
        text = owner_text(note.get("sentence", row["reason"]), store.cursor().scratch)
        blocked = blocks(row, run["stories"])
        base = dict(id=key, text=text, artifact=row.get("artifact"))
        if outcome == "works" and not blocked and row.get("story"):
            if row["candidate"] != run["candidate"]:
                base["text"] += f" Walked on {row['candidate'][:8]} and carried forward."
            works.append(base)
        elif outcome != "works" or blocked:
            untested = kind == "untested" or outcome == "can't-test-here"
            candidate, revision = row.get("candidate"), row.get("revision")
            field_limit = untested and key in fields
            # An unresolved agreed field check still applies on the same spec.
            applies = revision == run["revision"] and (candidate == run["candidate"] or field_limit)
            section = ("untested" if untested else "weaker") if applies else "history"
            items.append(dict(**base, label=CATEGORIES["untested" if untested else kind],
                section=section, candidate=candidate, revision=revision,
                blocked=bool(blocked), repair=bool(blocked), repeated=sum(key in batch for batch in attempted) >= 2,
                fixable=not untested, stories=row["stories"], observation=row["ref"]))
    return dict(ref=release, candidate=run["candidate"], revision=run["revision"],
                works=works, items=items, gaps=list(trace_gaps(store, run, rows)))


def matches_offer(run, notes, subject):
    return notes and (run["ref"], run["candidate"], run["revision"], notes["ref"]) == (
        subject.get("walk"), subject.get("candidate"), subject["lead2_revision"], subject.get("release"))


def _artifact(evidence, name):
    if not name or Path(name).name != name or Path(name).suffix.lower() != ".png":
        return None
    path = evidence / name
    try:
        if path.resolve().parent == evidence.resolve() and proof.image(path.read_bytes()):
            return f"{evidence.name}/{name}"
    except OSError:
        return None
