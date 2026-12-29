"""C9/C15/C26: candidate-bound observations and release notes."""

from seldon.shared import gitwork
from seldon.shared.states import ACCEPTED_RELEASE
from seldon.lead2.build import environment
from seldon.lead2.build.build_fields import field_checks
from seldon.lead2.build.build_exit import owner_items
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import Delta
from .check_results import required_checks, same_walk, uses_current_qa
from .findings import walk_findings
from .observations import observation, observations, observed_reason, read_walk
from .owner_guide import owner_text, try_command
from .preview import launch_fields

CATEGORIES = {"quality": "Not high quality", "documentation": "Not documented properly",
              "untested": "Not tested here", "rough": "Known rough edges", "visual": "Visual check"}
RELEASE_SECTIONS = {"weaker": "What's weaker",
                    "untested": "Not tested here", "questions": "Owner questions", "history": "Earlier evidence"}

def candidate_walk(store, revision):
    walks = store.records("lead2_walk")
    if (walks and "results" in (run := walks[-1][2]) and run["revision"] == revision
            and run["candidate"] == store.cursor().candidate):
        return walks[-1][0], run
    return None, {}


def current_walk(store, revision):
    ref, run = candidate_walk(store, revision)
    if ref and (uses_current_qa(run) or store.cursor().state in ACCEPTED_RELEASE):
        return read_walk(store, ref, run)


def superseded_qa_offer(store, address):
    item = store.read(address)
    subject = item["subject"]
    if item["gate"] in {"Walk stall", loop.GATE}:
        return "stall" in subject or "check_target" in subject
    return bool(subject.get("walk") and not uses_current_qa(store.read(subject["walk"])))


def evidence_link(delivery, walk):
    mission = delivery.get("mission")
    return f"walk-evidence/{mission['through']}#{walk}" if mission else ""


def _step_images(store, folder, frames):
    """Keep only the ledger's step associations for frames admitted by this walk."""
    from . import w3

    if not frames:
        return {}
    admitted = {store.read(ref)["artifact"]: ref for ref in frames}
    ledger = w3._ledger(folder)
    images = {}
    for group in ("positiveProofClaims", "findings"):
        for row in w3._rows(ledger, group):
            paths = w3._ids(row.get("screenshots")) + w3._ids(row.get("witness"))
            for name in paths:
                path = w3.artifact(folder, name)
                if path and (ref := admitted.get(f"{folder.name}/{path}")):
                    for key in w3._ids(row.get("evidenceIds")):
                        images.setdefault(key, []).append(ref)
    return images


def finish_walk(store, target, snapshot, last, stories, prior, request, evidence, stamp,
                notes, evidence_refs, guide_text, *, lean, tier, workspace=None):
    fields = field_checks(last)
    files = gitwork.paths(store.project, last["candidate"])
    guide_text = guide_text.strip()
    if not guide_text and not any(store.read(ref)["kind"] == "documentation" for ref in notes):
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "documentation",
            "reason": "A setup guide was not available to the walker.", "stories": []}))
    for detail in last.get("deviations", ()):
        notes.append(store.record("lead2_release_item", dict(
            stamp, kind="rough", deviation=True, reason=f"Builder reported a change of plan — {detail}", stories=[])))
    approved_review = store.read(store.cursor().B)["subject"].get("review")
    for ref, _, finding in store.records("lead2_planning_note"):
        if (finding["review"] == approved_review or finding.get("correction")) and finding["id"] not in fields:
            kind = "rough" if finding.get("limited") and not finding.get("environment_bound") else "untested"
            notes.append(store.record("lead2_release_item", {**stamp, "kind": kind, "source": ref,
                "finding": finding["id"], "reason": finding["reason"], "stories": [], "build_limit": True,
                "cannot_complete": bool(finding.get("limited"))}))
    history = [*prior.get("history", ()), *prior.get("results", {}).values(), *prior.get("notes", ())]
    changed = prior.get("changes", {})
    if prior and prior["revision"] != snapshot.revision:
        # Evidence is wave-scoped. Changes to the agreement compare two full revisions.
        spec = SpecStore(store, readonly=True)
        before = spec.snapshot(prior["revision"]).graph
        current = spec.snapshot(snapshot.revision).graph
        changed = {key: nodes for key, nodes in Delta(before, current).promises().items()
                   if key != "kept" and nodes}
    preview = launch_fields(evidence, files, workspace, prior.get("launch"))
    guide = (store.read(lean).get("tryIt") or {}) if lean and not preview["launch"] else {}
    walk = store.record("lead2_walk", {**stamp, "target": target,
        "final": last["outcome"] == "done" or bool(request.get("fieldOnly") or request.get("qaNow")),
        "stories": stories, "results": {}, "notes": notes, "evidence": evidence_refs,
        "history": list(dict.fromkeys(history)), "replays": [], "changes": changed,
        "guide_text": guide_text or last.get("launch_recipe", ""), "hasGuide": bool(guide_text),
        **preview, "command": try_command(guide.get("argv", []), files),
        "stepImages": _step_images(store, evidence, evidence_refs),
        "leanQA": lean, "tier": tier})
    store.record("lead2_release_notes", {"walk": walk, "source": stamp["source"]})
    from . import walk_digest

    walk_digest.write(store, walk)


def _main_story(store, run, guide, required, manual):
    if guide.get("mainStory") != "worked" or not guide["steps"]:
        return False
    steps = {key: step for check in required.values() for key, step in check["scenarios"].items()}
    # A checklist scenario can cover other branches. Only a specific positive witness
    # can support the narrower action while the wider scenario remains open.
    observed = {(key, row["file"]) for _, _, row in store.records("lead2_w3_witness")
                if same_walk(row, run) and not row["failed"] for key in row["evidenceIds"]}
    for action in guide["steps"]:
        if not action["action"] or not action["evidenceIds"]:
            return False
        for key in action["evidenceIds"]:
            step = steps.get(key, {})
            if step.get("status") == "proven":
                continue
            if (step.get("status") != "open" or step["scenario"] in manual or step["promise"] in manual
                    or (key, action["witness"]) not in observed):
                return False
    return True


def _repair_results(store, run, rows):
    requested = store.read(run["target"]).get("items", {})
    if not requested:
        return {}
    witnesses = {key: (ref, row) for ref, _, row in store.records("lead2_w3_witness")
                 if same_walk(row, run) and not row["failed"] for key in row.get("rechecked", ())}
    results = {}
    for key, ref in requested.items():
        old = store.read(ref)
        text = old.get("reproduction", {}).get("observed") or old["reason"]
        receipt, witness = witnesses.get(key, (None, {}))
        steps = old.get("steps", [])
        verified = receipt and (not steps or any(step in steps for step in witness["steps"]))
        if key in rows:
            status = "open" if rows[key].get("outcome") == "broken" else "unverified"
        else:
            status = "verified" if verified else "unverified"
        results[key] = dict(text=owner_text(text, store.cursor().scratch), status=status,
                            receipt=receipt if status == "verified" else None)
    return results


def release_notes(store, run):
    release, _, _ = next((entry for entry in reversed(store.records("lead2_release_notes"))
                               if entry[2]["walk"] == run["ref"]), (None, None, None))
    if release is None:
        return None
    snapshot = SpecStore(store, readonly=True).snapshot(run["revision"])
    pending, closed = walk_findings(store, snapshot, run["ref"])
    fields = access_fields(store.read(store.read(store.cursor().B)["subject"]["plan"]))
    lean = store.read(run["leanQA"]) if uses_current_qa(run) and run.get("leanQA") else None
    items = []
    rows = observations(store, run)
    repairs = _repair_results(store, run, rows)
    limits = loop.limits(store, run["revision"])
    owner_replies = {ref for ref, _, _ in store.records("user_words")} if limits else set()
    required = required_checks(store, run)
    rows.update(pending)
    env_fields, verified = environment.release(store, run["revision"])
    carried = {row["ref"] for row in pending.values()}
    retired = [ref for ref, resolution in closed.items() if resolution == "promise-retired"]
    history = [observation(store, ref) for ref in dict.fromkeys([*run.get("history", ()), *retired])
               if ref not in carried]
    active = {p for story in run["stories"].values() for p in story["promises"]}
    delivery = environment.delivery(store, run["source"])
    checks = field_checks(delivery) | env_fields
    for key, step in delivery.get("ownerTry", {}).items():
        checks[key] = dict(check=step, why="", label="Not tested · Try at the demonstration")
    for key, row in environment.deferred(delivery).items():
        needs = [env_fields[ref]["check"] for ref in row["inputs"] if ref in env_fields]
        checks[key] = dict(check=f"Needs {row['need']}: {row['label']} — {row['progress']}",
                           why="Reopens on access to " + (" · ".join(needs) or row["need"]))
    for key, row in rows.items():
        if row.get("build_limit") and (source := row.get("source")):
            if source == run["source"]:
                # Older walks copied the delivery into untested notes. Read its duties directly.
                continue
            if store.read(source).get("environment_bound"):
                checks[key] = {"check": row["reason"], "why": "Owner check."}
        outcome, kind = row.get("outcome"), row["kind"]
        candidate, revision = row.get("candidate"), row.get("revision")
        current = (candidate, revision) == (run["candidate"], run["revision"])
        deviation = current and row.get("deviation", False)
        blocked = key in pending
        held = key in env_fields
        limit = limits.get(key)
        if outcome == "works" or (not blocked and (held or limit and limit["environment_bound"])):
            continue
        if limit and (not blocked or key not in required or limit["source"] in owner_replies):
            continue
        untested = kind == "untested" or outcome == "can't-test-here"
        applies = blocked or uses_current_qa(run) and (current or (
            revision == run["revision"] and untested and key in fields))
        section = "questions" if row.get("ownerQuestion") else "untested" if untested else "weaker"
        label = "Owner question" if row.get("ownerQuestion") else CATEGORIES["untested" if untested else kind]
        if deviation:
            label = "Plan deviation"
        replay = row.get("reproduction", {})
        scratch = store.cursor().scratch
        items.append(dict(id=key, deviation=deviation, text=owner_text(observed_reason(row), scratch),
                          symptom=owner_text(replay.get("observed", ""), scratch),
                          mustFix=bool(blocked or row.get("mustFix") or row.get("wrong_or_lost_result")),
                          artifact=row.get("artifact"), label=label, section=section if applies else "history",
                          candidate=candidate, revision=revision, blocked=blocked,
                          repair=blocked and not held and (not row["currentPromises"]
                                 or bool(active.intersection(row["currentPromises"]))),
                          fixable=applies and not held and section == "weaker" and not deviation,
                          stories=row["stories"], observation=row["ref"]))
    for key, row in limits.items():
        text = " ".join(filter(None, (row["reason"], row["owner_need"])))
        if row["environment_bound"]:
            checks[key] = {"check": row["check"] or row["reason"], "why": text}
        items.append(dict(id=key, text=text, artifact=None, label="Cannot complete here",
                          section="untested" if row["environment_bound"] else "weaker",
                          candidate=run["candidate"], revision=run["revision"], blocked=False,
                          repair=False, fixable=False, stories=[], observation=None))
    checks.update(owner_items(store, run["revision"], "field"))
    items.extend(dict(id=key, label="Builder status before QA", text=f"Unfinished — {row['label']}",
                      section="history", candidate=delivery["candidate"], revision=delivery["revision"],
                      blocked=False, repair=False, fixable=False, stories=[], artifact=None, observation=run["source"])
                 for key, row in delivery.get("outcomes", {}).items() if row["status"] == "not_yet")
    current_ids = {row["id"] for row in items}
    items.extend(dict(id=row["id"], text=row["reason"], artifact=row.get("artifact"), label="Earlier observation",
                      section="history", candidate=row["candidate"], revision=row["revision"], blocked=False,
                      repair=False, fixable=False,
                      stories=row["stories"], observation=row["ref"])
                 for row in history if row.get("outcome") != "works" and (
                     row["id"] not in current_ids
                     or row["candidate"] != run["candidate"] and row.get("outcome") == "broken"))
    for item in items:
        if resolution := closed.get(item["observation"]):
            item["resolution"] = resolution
            item["fixable"] = False
            if resolution == "promise-retired":
                item["label"] = "Closed · owner retired the promise"
    exclusions = owner_items(store, run["revision"], "drop")
    result = dict(ref=release, candidate=run["candidate"], revision=run["revision"],
                ownerFieldChecks={key: dict(label=row.get("label", key), observable=row["check"],
                                            procedure=row["why"])
                                  for key, row in checks.items()},
                deliveryExclusions={key: row["check"] for key, row in exclusions.items()},
                works=[], items=items, repairs=repairs, changes=run.get("changes", {}), recommendAccept=False,
                gaps=list(trace_gaps(delivery, run, required)))
    if verified:
        result["environmentChecks"] = verified
    if tier := run.get("tier"):
        result["tier"] = tier
    if lean and same_walk(lean, run):
        guide = lean.get("tryIt") or {}
        if any(value for key, value in guide.items() if key != "mainStory" or value != "pending"):
            result["tryIt"] = guide
            result["mainStoryProven"] = _main_story(store, run, guide, required, delivery.get("ownerTry", {}))
        if "checksRun" in lean:
            result.update(checksRun=lean["checksRun"], walkSummary=lean["walkSummary"], allHeld=lean["allHeld"])
        result.update(requiredPromises=required, builderTest=lean["builder"],
                      recommendAccept=bool(required and run.get("hasGuide"))
                      and result.get("mainStoryProven", True)
                      and not (guide.get("owner") or guide.get("untested"))
                      and not (limits or checks or pending)
                      and not any(item.get("deviation") or item["section"] in {"questions", "untested"} for item in items)
                      and not any(row.get("cannot_complete") for row in rows.values())
                      and all(row["status"] == "passed" for row in required.values())
                      and lean["builder"]["status"] != "failed"
                      and not any(row.get("outcome") == "broken" and row["candidate"] == run["candidate"]
                                  for row in rows.values()))
    result["recommendTry"] = bool(
        result.get("mainStoryProven") and not result["recommendAccept"]
        and result["builderTest"]["status"] != "failed"
        and not any(row["status"] == "failed" for row in required.values())
        and not any(row["status"] == "blocked" for row in delivery.get("outcomes", {}).values())
        and not any(row["section"] != "history" and (row.get("mustFix") or row.get("deviation"))
                    for row in items))
    return result


def matches_offer(run, notes, subject):
    return notes and (run["ref"], run["candidate"], run["revision"], notes["ref"]) == (
        subject.get("walk"), subject.get("candidate"), subject["lead2_revision"], subject.get("release"))


def trace_gaps(delivery, run, required):
    mapped = {row["promise"]: row for row in delivery["code_map"]}
    for key, story in run["stories"].items():
        for promise in story["promises"]:
            entry = mapped.get(promise, {})
            steps = required.get(promise, {}).get("scenarios", {}).values()
            missing = [name for name in ("modules", "tests") if not entry.get(name)
                       and not any(step.get("story") == key and step.get(name) for step in steps)]
            if missing:
                yield f"{story['title']} · {promise[:8]}: missing " + ", ".join(missing) + "."
    for key, fix in delivery.get("fixes", {}).items():
        missing = [name for name in ("cause", "modules", "tests") if not fix.get(name)]
        if missing:
            yield f"{key}: repair has no linked " + ", ".join(missing) + "."
