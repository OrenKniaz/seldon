"""The builder owns meaning. Seldon carries the assigned IDs through successive returns."""

from seldon.shared import desktop, inference
from seldon.shared.schema import TEXT, array, choice, obj
from seldon.lead2.common import context_files
from seldon.lead2.common.field_access import access_fields
from .build_brief import STRING, question
from .items import catalog

REPORT = array(obj(id=STRING, status=choice("met", "not_yet", "blocked", "needs_env"), evidence=STRING,
                   advanced={"type": "boolean"}, progress=STRING, owner_need=STRING,
                   environment_check=STRING, conflicting_rule=STRING))

GUIDE = """Remaining outcomes define done, including approved changes. Report each listed ID in outcomes.
Owner-approved scope overrides generic house rules. Keep generated files out of Git unless explicitly
approved for tracking. Stage any such ignored files by exact path for Seldon to commit. Never include
secrets or exceed granted access. If a real conflict remains, finish independent work and report
the project rule and what it requires in conflicting_rule on the affected outcome. Otherwise leave it empty.
Test tools limit verification only. Finish the local checks and leave owner_try for the demonstration.
Use met with evidence (tests or commands you ran and what happened), not_yet for unfinished
work, blocked only for a specific input only the owner can provide. Put that request in
owner_need with action, limits and duration. Leave unused fields empty. Set advanced
only for material progress on that ID this turn. Summarize progress and what remains.
Preserve completed work and report any regression by ID. Finish all independent work around
a clearly labelled local stand-in within the approved limits. Keep the real outcome open.
Only when a missing environment or input is the sole remaining gap, propose needs_env.
Name the exact input in owner_need, explain in progress which check it alone prevents and why,
give evidence of absence in environment_check and what already works locally in evidence.
An owner hold or documented absence suffices. Never connect or change permissions to prove absence.
Link known access IDs in dependencies. In offline_task name the next useful local task, or leave it
empty if none is known. Keep unexplained gaps open as not_yet.
Enabling work counts as progress even before a check passes.
The Mission is already approved. Report done when this wave is ready for independent QA.
Leave independent QA to Seldon. Reuse Owner decisions by ID. Report only materially new needs. In dependencies give new links
from a listed access ID to affected promises or its revised need in access_change. A promise can require
several inputs. Leave unplanned needs unlinked.
Leave Git commits to Seldon. Start summary with a short commit subject describing the actual
changes, including partial work or repairs. Put any details on subsequent lines."""


def unfinished(row):
    return row.get("status", "not_yet") == "not_yet" and not row.get("toQA")


def review_rules(store, provider, source, last, graph):
    """Ask about meaning before turning a reported constraint into an owner decision."""
    pending = {k: row for k, row in last["outcomes"].items() if unfinished(row)}
    conflicts = {k: row for k, row in pending.items() if row.get("conflicting_rule")}
    if not conflicts:
        return {}
    settled, known = {}, {}
    for ref, _, direction in store.records("lead2_build_direction"):
        if direction["revision"] != last["revision"] or not direction.get("blockers"):
            continue
        if direction["source"] == source:
            return {}
        if direction["option"] in ("scope", "rule"):
            report = store.read(direction["source"])["outcomes"]
            for key in direction["blockers"]:
                if rule := report[key].get("conflicting_rule"):
                    known[rule] = ref
                    settled[ref] = direction["words"]
    if last.get("ruleReview"):
        return conflicts
    related = {ref for key in conflicts for ref in graph.follow(key)}
    facts = store.read(store.read(last["attempt"])["question"])["facts"]
    checks = {k: v for k, v in facts.get(context_files.TESTS, {}).items() if k in related}
    # An unfinished parent can inherit the same constraint without naming it again.
    for key in conflicts.copy():
        for parent in graph.follow(key, upstream=True) & pending.keys():
            if pending[parent].get("reported"):
                conflicts[parent] = pending[parent]
    decisions = {}
    for key, row in conflicts.items():
        rule = row.get("conflicting_rule")
        options = [known[rule]] if rule in known else ["new" if rule else "work", *settled]
        decisions[key] = obj(decision=choice("tool", *options), check=choice("", *checks), owner_try=STRING)
    draft = question("REVIEW", obj(reason=TEXT, decisions=obj(**decisions)),
        "Which reported conflicts need an owner decision? Use tool for a limitation of Test tools alone. "
        "Identify the affected check and write just the untested step in one plain line in owner_try. "
        "Use the settled decision ID for the same rule even if rephrased or affecting more outcomes. "
        "Use new for a genuine unresolved rule, including a different rule on a familiar outcome. "
        "Use work if a parent has independent work left. Leave unused fields empty. No answer grants access.",
        Conflicts=conflicts, Checks=checks, **{"Test tools": desktop.CHECK_TOOLS, "Settled rules": settled})

    def save(ref, answer):
        store.record("lead2_rule_review", dict(source=source, answer=ref))

    _, answer = inference.call(store, provider, draft, consume=save)
    apply_review(store, source, last)
    return {k: conflicts[k] for k, row in answer["decisions"].items() if row["decision"] == "new"}


def apply_review(store, source, last):
    for _, _, review in reversed(store.records("lead2_rule_review")):
        if review["source"] != source:
            continue
        last["ruleReview"] = review["answer"]
        for key, choice in store.read(review["answer"])["answer"]["decisions"].items():
            if choice["decision"] in ("new", "work"):
                continue
            row = last["outcomes"][key]
            row["toQA"] = True
            if choice["decision"] == "tool":
                row["check"] = choice["check"] or key
                row["owner_try"] = " ".join(choice["owner_try"].split()) or row["label"]
        break
    for row in last.get("outcomes", {}).values():
        if step := row.get("owner_try"):
            last.setdefault("ownerTry", {}).setdefault(row["check"], step)


def assigned(store, spec, graph, job):
    """The assigned stories plus changes to the already delivered prefix since its demo."""
    # Scope already excludes future stories. Subtract unchanged earlier work only.
    prior = set(job["preserve"])
    due = {key for key, node in graph.nodes.items() if node["kind"] in ("story", "promise")}
    if prior:
        revision = job.get("preserveRevision") or store.read(store.read(job["previous"])["point"])["revision"]
        before = spec.snapshot(revision).graph
        preserved = prior | {key for story, key in before.links if story in prior}
        due -= {key for key in preserved if graph.nodes.get(key) == before.nodes.get(key)}
        due.update(key for story, key in graph.links if story not in prior and graph.nodes[key]["kind"] == "promise")
        due.update(key for story, key in set(graph.links) - set(before.links)
                   if story in prior and graph.nodes[key]["kind"] == "promise")
    return catalog(graph, due)


def available(graph, plan, wave, debts):
    """Project the approved prerequisite links, without moving any story to a different wave."""
    fields = access_fields(plan)
    stories = {s: {p for p in graph.follow(s) if graph.nodes[p]["kind"] == "promise"}
               for s in wave["stories"] if s in graph.nodes}
    labels = catalog(graph, {p for s, promises in stories.items() for p in promises or {s}})
    after = set(wave.get("after", ()))
    prerequisites = {ref for story in after if story in graph.nodes for ref in graph.follow(story)}
    waiting = {}
    for key, debt in debts.items():
        inputs = set(debt["inputs"])
        linked = {p for ref in inputs for p in fields.get(ref, {}).get("promises", ())}
        if (inputs & after or key in prerequisites
                or inputs.intersection(wave.get("access", ())) and not linked.intersection(labels)):
            linked = labels.keys()
        for ref in labels.keys() & linked:
            item = waiting.setdefault(ref, dict(debt, label=labels[ref], inputs=[], dependent=True))
            item["inputs"] = sorted(inputs.union(item["inputs"]))
    for story, promises in stories.items():
        if promises and promises <= waiting.keys():
            waiting[story] = dict(waiting[min(promises)], label=graph.nodes[story]["story"],
                                  inputs=sorted({i for p in promises for i in waiting[p]["inputs"]}))
    return [label for ref, label in labels.items() if ref not in waiting], waiting


def attach(facts, due, previous, grants, held):
    if previous:
        facts["Previous progress"] = previous
    # A grant can reopen an earlier wave. Put those checks before today's assignment.
    reopened = {key: row["label"] for key, row in previous.items()
                if key not in held and grants.keys() & set(row.get("inputs", ()))}
    facts["Remaining outcomes"] = reopened | {
        key: label for key, label in due.items()
        if unfinished(previous.get(key, {}))
    }


def collect(facts, answer, inputs):
    previous = facts.get("Previous progress", {})
    reports = {row["id"]: row for row in answer["outcomes"]}
    requested = facts["Remaining outcomes"]
    result = {key: dict(row) for key, row in previous.items()}
    for key in sorted(requested.keys() | (reports.keys() & previous.keys())):
        row = reports.get(key, {})
        status = row.get("status", "not_yet")
        rule = row.get("conflicting_rule")
        if (rule or status == "needs_env" or status == "met" and not row["evidence"]
                or status == "blocked" and not row["owner_need"]):
            status = "not_yet"
        old = previous.get(key, {})
        if old.get("status") == "deferred" and key not in requested:
            continue
        item = dict(label=requested.get(key, old.get("label")), status=status)
        if status == "blocked":
            item.update(need=row["owner_need"], probe=row["environment_check"])
        if status == "not_yet":
            item["advanced"] = row.get("advanced", False)
            item["reported"] = row.get("status") == status
            if rule:
                item["conflicting_rule"] = rule
            elif row.get("status") == "needs_env" and all(
                    row[k] for k in ("owner_need", "progress", "environment_check", "evidence")):
                item.update(need=row["owner_need"], probe=row["environment_check"], inputs=inputs(key))
        if progress := row.get("progress") or old.get("progress"):
            item["progress"] = progress
        if row.get("evidence"):
            item["evidence"] = row["evidence"]
        result[key] = item
    for key, row in result.items():
        if row["status"] == "blocked":
            row["inputs"] = inputs(key)
    return result
