"""C9/C15/C26: candidate-bound observations and release notes."""

from seldon.shared import gitwork, inference
from seldon.shared.schema import REFS, obj
from seldon.lead2.build import build_brief, environment
from seldon.lead2.build.build_fields import field_checks
from seldon.lead2.build.build_exit import owner_items
from seldon.lead2.common.field_access import access_fields
from seldon.lead2.common import repeated_work as loop
from seldon.lead2.store import SpecStore
from seldon.lead2.store.graph import Delta
from . import bug_hunt, hunt_sequences
from .observations import observation, observations, read_walk
from .owner_guide import owner_text
from .preview import launch_recipe

CATEGORIES = {"quality": "Not high quality", "documentation": "Not documented properly",
              "untested": "Not tested here", "rough": "Known rough edges", "visual": "Visual check"}
RELEASE_SECTIONS = {"weaker": "What's weaker",
                    "untested": "Not tested here", "questions": "Owner questions", "history": "Earlier evidence"}

def current_walk(store, revision):
    walks = store.records("lead2_walk")
    if (walks and "results" in (run := walks[-1][2]) and run["revision"] == revision
            and run["candidate"] == store.cursor().candidate):
        return read_walk(store, walks[-1][0], run)

def finish_walk(store, target, snapshot, last, stories, prior, request, evidence, stamp,
                notes, evidence_refs, guide_text, *, lean, replays=()):
    fields = field_checks(last)
    files = gitwork.paths(store.root.parent, last["candidate"])
    guide_text = guide_text or last.get("launch_recipe") or prior.get("guide_text", "")
    if not guide_text and not any(store.read(ref)["kind"] == "documentation" for ref in notes):
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "documentation",
            "reason": "A setup guide was not available to the walker.", "stories": []}))
    for key, limit in fields.items():
        notes.append(store.record("lead2_release_item", {**stamp, "kind": "untested", "source": request["delivery"],
            "finding": key, "reason": f"{limit['check']} — {limit['why']}", "stories": [], "build_limit": True}))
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
        before = SpecStore(store).snapshot(prior["revision"]).graph
        changed = {key: nodes for key, nodes in Delta(before, snapshot.graph).promises().items()
                   if key != "kept" and nodes}
    walk = store.record("lead2_walk", {**stamp, "target": target,
        "final": last["outcome"] == "done" or bool(request.get("fieldOnly") or request.get("qaNow")),
        "stories": stories, "results": {}, "notes": notes, "evidence": evidence_refs,
        "history": list(dict.fromkeys(history)), "replays": replays, "changes": changed,
        "guide_text": guide_text, "launch": launch_recipe(evidence, files) or prior.get("launch"),
        "leanQA": lean})
    store.record("lead2_release_notes", {"walk": walk, "source": stamp["source"]})
    from . import walk_digest

    walk_digest.write(store, walk)


def release_notes(store, run, provider=None):
    release, _, record = next((entry for entry in reversed(store.records("lead2_release_notes"))
                               if entry[2]["walk"] == run["ref"]), (None, None, None))
    if record is None:
        return None
    deferred = {finding for _, _, row in store.records("lead2_repair_disposition")
                if row["revision"] == run["revision"] for finding in row["findings"]}
    fields = access_fields(store.read(store.read(store.cursor().B)["subject"]["plan"]))
    lean = store.read(run["leanQA"]) if run.get("leanQA") else None
    items = []
    rows = observations(store, run)
    limits = loop.limits(store, run["revision"])
    owner_replies = {ref for ref, _, _ in store.records("user_words")} if limits else set()
    required = lean["required"] if lean else {}
    env_fields, env_passed = environment.release(store, run["revision"])
    history = [observation(store, ref) for ref in run.get("history", ())]
    delivery = store.read(store.read(run["target"])["delivery"])
    checks = field_checks(delivery) | env_fields
    for key, row in rows.items():
        if row.get("build_limit") and row.get("source") and store.read(row["source"]).get("environment_bound"):
            checks[key] = {"check": row["reason"], "why": "Owner check."}
        outcome, kind = row.get("outcome"), row["kind"]
        candidate, revision = row.get("candidate"), row.get("revision")
        current = (candidate, revision) == (run["candidate"], run["revision"])
        blocked = current and outcome == "broken" and bool(row.get("wrong_or_lost_result"))
        held = key in env_fields or key in env_passed
        limit = limits.get(key)
        if outcome == "works" or (not blocked and (held or limit and limit["environment_bound"])):
            continue
        if limit and (not blocked or key not in required or limit["source"] in owner_replies):
            continue
        untested = kind == "untested" or outcome == "can't-test-here"
        applies = current or (revision == run["revision"] and untested and key in fields)
        section = "questions" if row.get("ownerQuestion") else "untested" if untested else "weaker"
        label = "Owner question" if row.get("ownerQuestion") else CATEGORIES["untested" if untested else kind]
        items.append(dict(id=key, text=owner_text(row["reason"], store.cursor().scratch),
                          artifact=row.get("artifact"), label=label, section=section if applies else "history",
                          candidate=candidate, revision=revision, blocked=blocked,
                          repair=blocked and not held and key not in deferred, fixable=not held and not untested,
                          stories=row["stories"], observation=row["ref"]))
    for key, row in limits.items():
        text = " ".join(filter(None, (row["reason"], row["owner_need"])))
        if row["environment_bound"]:
            checks[key] = {"check": row["check"] or row["reason"], "why": text}
        items.append(dict(id=key, text=text, artifact=None, label="Cannot complete here",
                          section="untested" if row["environment_bound"] else "weaker",
                          candidate=run["candidate"], revision=run["revision"], blocked=False,
                          repair=False, fixable=False, stories=[], observation=None))
    for key, reason in env_passed.items():
        items.append(dict(id=key, text=reason, artifact=None, label="Verification skipped",
                          section="untested", candidate=run["candidate"], revision=run["revision"],
                          blocked=False, repair=False, fixable=False, stories=[], observation=None))
    checks.update(owner_items(store, run["revision"], "field"))
    current_ids = {row["id"] for row in items}
    items.extend(dict(id=row["id"], text=row["reason"], artifact=row.get("artifact"), label="Earlier observation",
                      section="history", candidate=row["candidate"], revision=row["revision"], blocked=False,
                      repair=False, fixable=row.get("outcome") == "broken" and row["id"] not in checks
                      and bool(set(row["stories"]) & run["stories"].keys()),
                      stories=row["stories"], observation=row["ref"])
                 for row in history if row.get("outcome") != "works" and (
                     row["id"] not in current_ids
                     or row["candidate"] != run["candidate"] and row.get("outcome") == "broken"))
    exclusions = owner_items(store, run["revision"], "drop")
    result = dict(ref=release, candidate=run["candidate"], revision=run["revision"],
                ownerFieldChecks={key: dict(label=key, observable=row["check"], procedure=row["why"])
                                  for key, row in checks.items()},
                deliveryExclusions={key: row["check"] for key, row in exclusions.items()},
                works=[], items=items, changes=run.get("changes", {}), gaps=list(trace_gaps(store, run)))
    if run["final"]:
        hunt = bug_hunt.recorded(store, run["ref"]) or {}
        result["hunterSequences"] = hunt_sequences.project(hunt.get("sequences", {}))
    if lean:
        failures = {key: row for key, row in rows.items() if row.get("outcome") == "broken"
                    and (row["candidate"], row["revision"]) == (run["candidate"], run["revision"])
                    and row.get("reproduction", {}).get("receipt")}
        required = {key: dict(row, status="passed") if row["status"] == "proven" else row
                    for key, row in required.items()}
        unlinked = {key: row for key, row in failures.items() if not row["promises"]}
        if provider is not None and required and unlinked and "linkSource" not in record:
            graph = SpecStore(store, readonly=True).snapshot(run["revision"]).graph
            question = build_brief.question("LEAD2-WALK", obj(**dict.fromkeys(unlinked, REFS)),
                "For each replayed finding, link the required promise IDs it contradicts by meaning. "
                "Use an empty list if none apply.", Candidate=run["candidate"],
                **{"Required promises": {key: graph.nodes[key] for key in required},
                   "Findings": {key: {field: row["reproduction"][field]
                                      for field in ("expected", "observed", "actions")}
                                for key, row in unlinked.items()}})
            recovered, completed = inference.completed_call(store, release, "LEAD2-WALK", run["candidate"]) or (None, None)
            inference.call(store, provider, recovered or question, completed=completed,
                normalise=build_brief.normalise, consume=lambda source, _: store.record(
                    "lead2_release_notes", dict(record, linkSource=source)))
            return release_notes(store, run)
        links = store.read(record["linkSource"])["answer"] if "linkSource" in record else {}
        for key, row in failures.items():
            for promise in set(row["promises"] or links.get(key, ())) & required.keys():
                check = required[promise]
                prior = f"passed: {check['reason']}" if check["status"] == "passed" else check["reason"]
                reason = owner_text(row["reason"], store.cursor().scratch)
                required[promise] = dict(check, status="failed", reason=f"{prior} · [{key}] {reason}")
        result.update(requiredPromises=required, builderTest=lean["builder"],
                      recommendAccept=not (limits or env_fields or env_passed)
                      and not any(row.get("cannot_complete") for row in rows.values())
                      and all(row["status"] == "passed" for row in required.values())
                      and lean["builder"]["status"] != "failed"
                      and not any(row.get("outcome") == "broken" and row["candidate"] == run["candidate"]
                                  for row in rows.values()))
    return result


def matches_offer(run, notes, subject):
    return notes and (run["ref"], run["candidate"], run["revision"], notes["ref"]) == (
        subject.get("walk"), subject.get("candidate"), subject["lead2_revision"], subject.get("release"))


def trace_gaps(store, run):
    delivery = store.read(store.read(run["target"])["delivery"])
    mapped = {row["promise"]: row for row in delivery["code_map"]}
    for story in run["stories"].values():
        for promise in story["promises"]:
            entry = mapped.get(promise, {})
            missing = [name for name in ("modules", "tests") if not entry.get(name)]
            if missing:
                yield f"{story['title']} · {promise[:8]}: missing " + ", ".join(missing) + "."
    for key, fix in delivery.get("fixes", {}).items():
        missing = [name for name in ("cause", "modules", "tests") if not fix.get(name)]
        if missing:
            yield f"{key}: repair has no linked " + ", ".join(missing) + "."
