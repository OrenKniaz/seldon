"""C3/C9/C15; R2/R4/R7/R12: one feature's behaviour across its contracts, without repair."""

from dataclasses import replace

from . import architecture, fixups, judgment, plan, unit_questions
from seldon.shared import observations, proof, questions
from seldon.shared.states import advance


def trace(document, feature):
    requirements = {r: b for r, b in plan.select(document, "requirement").items()
                    if feature in b["features"]}
    checks = {r: c for r, c in plan.select(document, "check").items()
              if set(requirements).intersection(c["requirements"])}
    return requirements, checks


def evidence(store, feature):
    cursor = store.cursor()
    document = plan.execution(store)
    requirements, checks = trace(document, feature)
    refs = [r for r in cursor.finalObservations if store.read(r)["check"] in checks]
    if (not requirements or cursor.finalCommit != cursor.candidate
            or {store.read(r)["check"] for r in refs} != set(checks)
            or any(store.read(r)["commit"] != cursor.candidate for r in refs)):
        raise ValueError("Flow review needs every traced check on the final candidate")
    if proof.failures(store, refs):
        raise ValueError("Return failed checks as check Gaps before flow review")
    owned = {r: u for r, u in plan.select(document, "unit").items()
             if set(requirements).intersection(u["requirements"])}
    trees = judgment.scope_trees(store, owned)
    verdicts = []
    for ref in owned:
        row = store.unit(ref)
        if row.state == "DROPPED":
            verdicts.append({"unit": ref, "why": "left out by the user"})
            continue
        verdict = store.read(row.judgment) if row.judgment else None
        if not verdict or verdict["scopeTree"] != trees[ref]:
            raise ValueError(f"{ref} needs its own unit JUDGE before flow review")
        verdicts.append({"unit": ref, "commit": verdict["commit"], **verdict["answer"]})
    return requirements, checks, refs, trees, verdicts


def row(body):
    return {**{k: body[k] for k in ("check", "requirements", "exitCode", "stdout", "stderr",
                                   "executionStarted", "cleanupVerified", "timedOut")},
            **observations.judge_fields(body)}


def brief(store, feature):
    document = plan.execution(store)
    requirements, checks, refs, _, verdicts = evidence(store, feature)
    facts = {
        "Left out by the user": plan.left_out(store),
        "Feature": {k: document["nodes"][feature]["body"][k] for k in ("story", "acceptance")},
        "Requirements": {r: {k: b[k] for k in ("acceptance",)}
                         for r, b in requirements.items()},
        "Checks": {r: {k: c[k] for k in ("purpose", "expectedEvidence", "requirements")}
                   for r, c in checks.items()},
        "Final observations": [row(store.read(r)) for r in refs],
        # Same fields as final rows: commands can carry check source, which is judged once at the unit.
        "Wave-start observations": [row(b) for _, _, b in store.records("observation")
            if b["purpose"] == "wave-start" and b["check"] in checks],
        "Crossed contracts": architecture.crossed_contracts(document, requirements),
        "Correction owners": {u: {k: plan.select(document, "unit")[u][k]
                                   for k in ("instructions", "scope", "requirements")}
                              for u in plan.traced_units(document, checks)},
        "Source judgment": verdicts}
    images = questions.images(store, refs)
    question = {
        "kind": "FLOW",
        "prompt": unit_questions.PROMPTS["FLOW"],
        "facts": facts, "targets": list(requirements), "schema": judgment.review_schema(document, "FLOW"),
        "examples": [{"answer": {"verdict": "satisfied", "gaps": [],
                     "why": "The observed flow meets its acceptance across the supplied contracts"}}],
        "execution": {}, "images": images,
        "renderContext": {"audience": document["nodes"]["vision"]["body"]["users"]}}
    return question


def review(store, feature, source, answer):
    """Consume one recorded FLOW answer; the caller owns dispatch, cursor updates and fixups."""
    cursor = store.cursor()
    requirements, _, refs, trees, _ = evidence(store, feature)
    if answer["verdict"] == "uncertain":
        answer = {**answer, "verdict": "not judged", "gaps": []}
    else:
        answer = {**answer, "verdict": "gap" if questions.must_fix(answer) else "satisfied"}
    with store.transaction():
        verdict = store.record("feature_verdict", {
            "feature": feature, "commit": cursor.candidate, "answer": answer,
            "source": source, "scopeTrees": trees, "observations": refs})
        gaps = judgment.corrections(store, feature, verdict, answer)
    return {"verdict": verdict, "gaps": gaps}


def requirement_verdicts(store, verdicts):
    """AND all flows reaching a requirement, once, for canonical closure and C eligibility."""
    cursor = store.cursor()
    document = plan.execution(store)
    features = {store.read(r)["feature"]: r for r in verdicts}
    if len(features) != len(verdicts) or set(features) != set(plan.select(document, "feature")):
        raise ValueError("Requirement closure needs one verdict for every feature")
    rows = []
    with store.transaction():
        for subject, requirement in plan.select(document, "requirement").items():
            sources = [features[f] for f in requirement["features"]]
            selected = [store.read(r) for r in sources]
            _, _, _, trees, _ = evidence(store, requirement["features"][0])
            answers = []
            for row in selected:
                if row["commit"] != cursor.candidate or not judgment.ready(row["answer"]):
                    raise ValueError("Requirement closure needs current satisfied or not judged flows")
                answer = row["answer"]
                answers.append({"answer": {**answer,
                    "verdict": ("not judged" if answer["verdict"] == "not judged" else
                                "gap" if any(g["target"] == subject for g in questions.must_fix(answer))
                                else "satisfied"),
                    "gaps": [g for g in answer["gaps"] if g["target"] == subject]}})
            owned = judgment.owners(document, "FLOW", subject)
            body = {
                "subject": subject, "kind": "FLOW", "commit": cursor.candidate, "sources": sources,
                "scopeTrees": {u: trees[u] for u in owned}, "answer": judgment.combined(answers)}
            retained = next((r for r in cursor.requirementVerdicts if store.read(r) == body), None)
            rows.append(retained or store.record("subject_verdict", body))
    return rows


def step(store, provider):
    cursor = store.cursor()
    document = plan.execution(store)
    if owner := judgment.folded_owner(store, document):
        source, trees, findings = judgment.folded_answer(store, document, owner)
        with store.transaction():
            features = {}
            for feature in plan.select(document, "feature"):
                _, checks = trace(document, feature)
                refs = [r for r in cursor.finalObservations if store.read(r)["check"] in checks]
                features[feature] = store.record("feature_verdict", {
                    "feature": feature, "commit": cursor.candidate, "answer": findings[feature],
                    "source": source, "scopeTrees": trees, "observations": refs, "foldedFrom": source})
            requirements = [store.record("subject_verdict", {"subject": subject, "kind": "FLOW",
                "commit": cursor.candidate, "sources": [source, *(features[f] for f in row["features"])],
                "scopeTrees": trees, "answer": findings[subject], "foldedFrom": source})
                for subject, row in judgment.subjects(document, "FLOW").items()]
            verdicts = list(features.values())
            advance(store, "satisfied", verdicts, demoVerdicts=verdicts, requirementVerdicts=requirements)
        return
    trees = judgment.scope_trees(store, plan.select(document, "unit"))
    with store.transaction():
        refs = []
        for ref in cursor.demoVerdicts:
            row = store.read(ref)
            if not row.get("foldedFrom") and judgment.current(row, trees):
                refs.append(ref if row["commit"] == cursor.candidate else store.record(
                    "feature_verdict", {**row, "commit": cursor.candidate, "reusedFrom": ref}))
        store.cursor(replace(cursor, demoVerdicts=refs))
    cursor = store.cursor()
    done = {store.read(r)["feature"] for r in cursor.demoVerdicts}
    selected = [f for f in plan.select(document, "feature") if f not in done]
    batch = {f: brief(store, f) for f in selected}
    reviewed = {}
    unit_questions.batch(store, provider, batch,
        consume=lambda feature, source, answer: reviewed.update({feature: review(store, feature, source, answer)}),
        field="gaps.target/owners")
    gaps, verdicts = [], list(cursor.demoVerdicts)
    with store.transaction():
        for result in reviewed.values():
            gaps.extend(result["gaps"])
            if not result["gaps"]:
                verdicts.append(result["verdict"])
        store.cursor(replace(store.cursor(), demoVerdicts=verdicts))
        contracted = [g for g in gaps if g["kind"] == "contract"]
        if gaps and not contracted:
            fixups.apply(store, gaps)
        elif not gaps:
            closures = requirement_verdicts(store, verdicts)
            advance(store, "satisfied", verdicts, requirementVerdicts=closures)
    if contracted:
        fixups.replan(store, contracted)
