"""C9/C15/C26: candidate-bound observations and release notes."""

from pathlib import Path

from seldon.shared import features, gitwork, inference, proof
from seldon.lead2.build import build_brief
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.store import SpecStore, plan_checks
from seldon.lead2.store.graph import Delta
from . import coverage, replay
from .observations import evidence_rows, observation, observations, read_walk
from .owner_guide import owner_text
from .preview import launch_recipe
from .release_coverage import OWNER_CHECK, release_coverage

CATEGORIES = {"quality": "Not high quality", "documentation": "Not documented properly",
              "untested": "Not tested here", "rough": "Known rough edges", "visual": "Visual check"}
RELEASE_SECTIONS = {"weaker": "What's weaker", "unverified": "Unverified here", "spec": "Spec gaps",
                    "untested": "Not tested here", "history": "Earlier evidence"}

def current_walk(store, revision):
    walks = store.records("lead2_walk")
    if (walks and "results" in (run := walks[-1][2]) and run["revision"] == revision
            and run["candidate"] == store.cursor().candidate):
        return read_walk(store, walks[-1][0], run)

def review_findings(store, candidate):
    return {f"{ref}:{i}": text for ref, _, row in store.records("lead2_end_review")
            if row.get("candidate", candidate) == candidate for i, text in enumerate(row["notes"], 1)}

def blocks(row, stories):
    return row.get("unresolvedReplay") or row.get("wrong_or_lost_result") or (row.get("outcome") == "broken"
           and row.get("story") in stories and stories[row["story"]]["priority"] == "must")

def _row_record(store, stamp, row, stories, evidence):
    allowed = {p for story in row["stories"] for p in stories[story]["promises"]}
    linked = {item["promise"] for item in row.get("coverage", ())}
    kind = "lead2_story_result" if row.get("story") else "lead2_release_item"
    return store.record(kind, {**row, **stamp, "promises": sorted(allowed & linked),
                               "artifact": _artifact(evidence, row.get("screenshot"))})

def _open_id(key, remaining):
    if key in remaining:
        return key
    matches = {ref for ref in remaining if key and ref.startswith(key)}
    return next(iter(matches)) if len(matches) == 1 else ""

def save_walk(store, target, snapshot, last, stories, chosen, prior, request, evidence, workspace, source, answer, *,
              field_ids, passed=(), followup=None):
    followup = followup or {}
    stamp = dict(source=source, candidate=last["candidate"], revision=snapshot.revision)
    items = request.get("items", {})
    replayed = {row["id"] for row in passed}
    selected = {key: observation(store, ref) for key, ref in items.items() if key not in replayed}
    notes = [ref for ref in prior.get("notes", ()) if (row := store.read(ref)).get("finding") in field_ids
             and row.get("outcome") == "can't-test-here" and row["revision"] == snapshot.revision]
    results = {}
    fields = build_brief.field_checks(last)
    findings = {} if request.get("prior") or prior else review_findings(store, last["candidate"])
    diagnoses = {row["id"]: row for row in followup.values() if row.get("replayOutcome") == "failed"}
    missing, expected = set(chosen), set(selected) | set(findings) | diagnoses.keys()
    untried = expected.copy()
    for row in sorted(answer["stories"], key=lambda row: row["story"] not in chosen):
        raw = row["story"]
        if raw in stories and raw not in missing:
            continue
        story = _open_id(raw, missing)
        if not story:
            if not _open_id(raw, stories):
                notes.append(_row_record(store, stamp, {**row, "story": None, "stories": [], "kind": "rough",
                                                       "finding": ""}, stories, evidence))
            continue
        previous = observation(store, ref) if (ref := prior.get("results", {}).get(story)) else {}
        key = next((key for key, row in selected.items() if row.get("story") == story), "")
        if not key and (previous.get("outcome") == "broken" or blocks(previous, stories)):
            key = previous.get("id", "")
        if key not in diagnoses:
            untried.discard(key)
        missing.remove(story)
        results[story] = _row_record(store, stamp, {**row, "story": story, "stories": [story], "kind": "rough",
                                                   "finding": key}, stories, evidence)
    for row in sorted(answer["notes"], key=lambda row: row["finding"] not in expected):
        raw = row["finding"]
        if raw in fields or raw in expected and raw not in untried:
            continue
        available = {key for key in untried if key in diagnoses or not selected.get(key, {}).get("story")}
        key = (raw if raw in field_ids and (row["kind"] == "untested" or row["outcome"] == "can't-test-here")
               else _open_id(raw, available))
        untried.discard(key)
        prior_row = diagnoses.get(key) or selected.get(key, {})
        refs = [s for s in row["stories"] if s in stories] or prior_row.get("stories", [])
        witness = {**row, "finding": key, "stories": refs}
        if key in diagnoses:
            witness.update(replay=prior_row["replay"], diagnostic=prior_row["diagnostic"],
                           check=prior_row["check"], earlier=prior_row["ref"])
            owner_paths = coverage.tuples(prior_row, owner_path=True)
            if row["outcome"] == "broken":
                witness.update(outcome="broken", wrong_or_lost_result=True)
            elif row["outcome"] != "works" or owner_paths - coverage.tuples(row, owner_path=True):
                witness.update(outcome="can't-test-here", unresolvedReplay=True)
        if key in field_ids:
            notes = [ref for ref in notes if store.read(ref).get("finding") != key]
        notes.append(_row_record(store, stamp, witness, stories, evidence))
    for key in sorted(untried & diagnoses.keys()):
        row = diagnoses[key]
        notes.append(_row_record(store, {**stamp, "source": row["replay"]}, {
            "kind": "rough", "finding": key, "stories": row["stories"],
            "reason": row["reason"], "check": row["check"], "diagnostic": row["diagnostic"],
            "replay": row["replay"], "earlier": row["ref"], "outcome": "can't-test-here", "unresolvedReplay": True,
        }, stories, evidence))
        untried.remove(key)
    if missing or untried:
        inference.correct(store, source, answer, ["Give an observation for " + ", ".join(sorted(missing | untried))])
    evidence_refs = _save_passes(store, stamp, passed, stories, evidence, results, notes)
    results = _story_results(store, stamp, snapshot.graph, stories, results, evidence_refs, notes)
    files = gitwork.paths(store.root.parent, last["candidate"])
    guide = answer["guide_path"].replace("\\", "/").removeprefix("./")
    guide_text = gitwork.git(store.root.parent, "show", f"{last['candidate']}:{guide}") if guide in files else ""
    suite = replay.capture(workspace, last["candidate"])
    finish_walk(store, target, snapshot, last, stories, prior, request, evidence, stamp,
                results, notes, evidence_refs, suite, guide_text,
                replays=sorted({row["replay"] for row in (*passed, *followup.values()) if row.get("replay")}))


def finish_walk(store, target, snapshot, last, stories, prior, request, evidence, stamp,
                results, notes, evidence_refs, suite, guide_text, *, replays=(), checker=None, launch=None):
    fields = build_brief.field_checks(last)
    files = gitwork.paths(store.root.parent, last["candidate"])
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
    history = [*prior.get("history", ()), *prior.get("results", {}).values(), *prior.get("notes", ())]
    changed = prior.get("changes", {})
    if prior and prior["revision"] != snapshot.revision:
        before = SpecStore(store).snapshot(prior["revision"]).graph
        changed = {key: nodes for key, nodes in Delta(before, snapshot.graph).promises().items()
                   if key != "kept" and nodes}
    walk = store.record("lead2_walk", {**stamp, "target": target,
        "final": last["outcome"] == "done" or bool(request.get("fieldOnly")),
        "stories": stories, "results": results, "notes": notes, "suite": suite, "evidence": evidence_refs,
        "history": list(dict.fromkeys(history)), "replays": replays, "changes": changed,
        "guide_text": guide_text, "launch": launch or launch_recipe(evidence, files) or prior.get("launch"),
        **({"checker2": checker} if checker else {})})
    store.record("lead2_release_notes", {"walk": walk, "source": stamp["source"]})
    if checker or features.enabled("checkerDiagnostics"):
        from . import walk_digest

        walk_digest.write(store, walk)


def _save_passes(store, stamp, passed, stories, evidence, results, notes):
    refs = list(results.values())
    for prior_row in passed:
        row = {"reason": f"Saved check {prior_row['check']} passed on this build.",
               "finding": prior_row["id"], "kind": prior_row["kind"], "story": prior_row.get("story"),
               "stories": prior_row["stories"],
               "coverage": prior_row["coverage"],
               "outcome": "works", "wrong_or_lost_result": False, "script": prior_row["check"],
               "earlier": prior_row["ref"], "replay": prior_row["replay"],
               "screenshot": prior_row["screenshot"]}
        ref = _row_record(store, {**stamp, "source": prior_row["replay"]}, row, stories, evidence)
        (refs if row["story"] else notes).append(ref)
    return refs


def _story_results(store, stamp, graph, stories, results, evidence_refs, notes, *, excluded=()):
    recorded = [(ref, store.read(ref)) for ref in (*evidence_refs, *notes)]
    combined = {}
    for story, info in stories.items():
        witnesses = [(ref, row) for ref, row in recorded if story in row["stories"]
                     and (row["candidate"], row["revision"]) == (stamp["candidate"], stamp["revision"])]
        good = [row for _, row in witnesses if row.get("outcome") == "works"]
        failed = [row for _, row in witnesses if blocks(row, stories)]
        required, _ = coverage.obligations(graph, story, info)
        required = coverage.local_required(required, excluded)
        observed = coverage.scoped([row for row in good if not blocks(row, stories)], story, required)
        missing = coverage.outstanding(required, observed)
        primary = store.read(results[story]) if story in results else next(
            iter(good), {"reason": "No current observation was available."})
        status = ("broken" if failed or primary.get("outcome") == "broken" else
                  "works" if observed and not missing else "can't-test-here")
        promises = {p for _, row in witnesses for p in row.get("promises", ())}
        reason = " ".join(dict.fromkeys([primary["reason"], *(row["reason"] for row in good)]))
        artifact = next((row["artifact"] for row in [primary, *good] if row.get("artifact")), None)
        combined[story] = store.record("lead2_story_result", {
            **primary, **stamp, "kind": "rough", "story": story, "stories": [story], "outcome": status,
            "source": primary.get("source", stamp["source"]),
            "artifact": artifact,
            "reason": failed[0]["reason"] if failed else reason, "promises": sorted(promises),
            "wrong_or_lost_result": False,
            "observations": [{"ref": ref, "promises": row.get("promises", [])} for ref, row in witnesses],
        })
    return combined


def trace_gaps(store, run, *, include_walk=True):
    delivery = store.read(store.read(run["target"])["delivery"])
    mapped = {row["promise"]: row for row in delivery["code_map"]}
    tool = delivery.get("plan_tool")
    linked = ({row["promise"] for row in plan_checks.linked(store, run["revision"], run["candidate"])}
              if tool else set())
    unobserved = set()
    if include_walk:
        graph = SpecStore(store, readonly=True).snapshot(run["revision"]).graph
        witnesses = coverage.witnesses(evidence_rows(store, run), run)
        excluded = store.read(run["checker2"]).get("excludedLinks", ()) if run.get("checker2") else ()
        for story, info in run["stories"].items():
            required, _ = coverage.obligations(graph, story, info)
            required = coverage.local_required(required, excluded)
            observed = coverage.scoped(witnesses, story, required)
            unobserved.update((story, p) for p, _, _ in coverage.outstanding(required, observed))
    for key, story in run["stories"].items():
        for promise in story["promises"]:
            entry = mapped.get(promise, {})
            missing = (["linked check"] if promise not in linked else []) if tool else [
                name for name in ("modules", "tests") if not entry.get(name)
            ]
            if (key, promise) in unobserved:
                missing.append("walk observation")
            if missing:
                yield f"{story['title']} · {promise[:8]}: missing " + ", ".join(missing) + "."
    for key, fix in delivery.get("fixes", {}).items():
        missing = [name for name in ("cause", "modules", "tests") if not fix.get(name)]
        if missing:
            yield f"{key}: repair has no linked " + ", ".join(missing) + "."
    if tool:
        fixed = {row["finding"] for _, _, row in store.records("lead2_plan_fix")
                 if row["revision"] == run["revision"] and row["candidate"] == run["candidate"]}
        for key in sorted({key for ref in delivery["repairs"] for key in store.read(ref)["defects"]} - fixed):
            yield f"{key}: repair has no linked fix on this candidate."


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
    works, gaps = release_coverage(store, run)
    items = []
    rows, advice = observations(store, run), record.get("notes", {})
    history = [observation(store, ref) for ref in run.get("history", ())]
    for key in sorted(rows, key=lambda key: not advice.get(key, {}).get("surprise_later")):
        row, note = rows[key], advice.get(key, {})
        outcome, kind = row.get("outcome"), row["kind"]
        text = owner_text(note.get("sentence", row["reason"]), store.cursor().scratch)
        current = row["candidate"] == run["candidate"] and row["revision"] == run["revision"]
        blocked = current and blocks(row, run["stories"]) and not row.get("observations")
        if row.get("observations") and outcome == "broken":
            for entry in row["observations"]:
                witness = observation(store, entry["ref"])
                if witness.get("story") and blocks(witness, run["stories"]):
                    blocked = True
                    row = {**row, "ref": witness["ref"]}
                    break
        base = dict(id=key, text=text, artifact=row.get("artifact"))
        if row.get("observations") and outcome == "broken" and not blocked and any(
                blocks(observation(store, entry["ref"]), run["stories"]) for entry in row["observations"]):
            continue
        if outcome == "can't-test-here" and row.get("story") and "observations" in row and not blocked:
            skipped = next((w for entry in row["observations"] if
                            (w := observation(store, entry["ref"])).get("story") == row["story"]
                            and w["outcome"] == outcome), None)
            if not skipped:
                continue
            base["text"] = owner_text(skipped["reason"], store.cursor().scratch)
        if outcome != "works" or blocked:
            untested = kind == "untested" or outcome == "can't-test-here"
            candidate, revision = row.get("candidate"), row.get("revision")
            field_limit = untested and key in fields
            # An unresolved agreed field check still applies on the same spec.
            applies = current or revision == run["revision"] and field_limit
            section = ("spec" if row.get("checkerSpecGap") else
                       "untested" if untested else "weaker") if applies else "history"
            items.append(dict(**base, label=CATEGORIES["untested" if untested else kind],
                section=section, candidate=candidate, revision=revision,
                blocked=bool(blocked), repair=bool(blocked and not row.get("unresolvedReplay")),
                repeated=(any(key in batch for batch in attempted) if run.get("checker2") else
                          sum(key in batch for batch in attempted) >= 2),
                fixable=not untested, stories=row["stories"], observation=row["ref"]))
    current_ids = {row["id"] for row in items}
    items.extend(dict(id=row["id"], text=row["reason"], artifact=row.get("artifact"), label="Earlier observation",
                      section="history", candidate=row["candidate"], revision=row["revision"], blocked=False,
                      repair=False, repeated=False, fixable=row.get("outcome") == "broken"
                      and bool(set(row["stories"]) & run["stories"].keys()),
                      stories=row["stories"], observation=row["ref"])
                 for row in history if row["id"] not in current_ids and row.get("outcome") != "works")
    result = dict(ref=release, candidate=run["candidate"], revision=run["revision"],
                works=works, items=[*items, *gaps], changes=run.get("changes", {}), ownerCheck=OWNER_CHECK,
                gaps=list(trace_gaps(store, run, include_walk=False)))
    if run.get("checker2"):
        from .checker_projection import status

        checker = status(store, run["revision"], run["candidate"], target=run["target"])
        if checker:
            result["checkerCoverage"] = checker["counts"]
            result.update({key: checker[key] for key in ("ownerFieldChecks", "notApplicableLinks") if key in checker})
    return result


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
