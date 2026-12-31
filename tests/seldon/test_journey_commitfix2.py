"""C8/C9/C11. One approved comparison from a flawed draft to the first builder assignment."""

import json
from contextlib import closing
from pathlib import Path

import pytest


from shared.align_fixture import project_records, met
from seldon.lead2.store import SpecStore
from seldon.shared import card_run, frontdoor, owner_card_views
from seldon.shared.walk_activity import WalkStalled
from shared.w3_fixture import Walker
from test_journey import (
    Run, _align3_enter_expand, _align3_offer, _align3_reply, _card_browser, expanding, expansion, understanding,
)
from test_journey_planfix3 import _story


@pytest.mark.fast
def test_comparison_survives_review_and_selective_demos(tmp_path):
    """A proof edit after two reviews exposes stale diffs and raw markup missed by text-only offers."""
    product = tmp_path / "archive"
    later = "Package later, after the pilot"
    goal = "Restore the original rows exactly"
    study = "Investigate whether older files can be read"
    weak, reference = "recorded failure", "green,blue"
    handoffs = []
    guide = {}
    silent = []

    def provider(question):
        kind, facts = question["kind"], project_records(question)
        if kind == "LEAD2-ALIGN":
            return json.dumps(expansion() if expanding(question) else understanding(dict(
                reason=goal, product_name="Archive", size="big", size_reason="Multiple releases",
                person=[dict(ref="editor", role="Editor")], story=[dict(ref="copy", story=goal)],
                link=[dict(source=ref, targets=["copy"]) for ref in ("brief", "editor")])))
        if kind == "LEAD2-STACK":
            return json.dumps(dict(reason="Keep the pilot simple",
                stack=[dict(ref="codec", decision="Use a reversible encoding", reason="No loss", words=goal)],
                questions=[dict(question="When to package?", recommended=later,
                                recommended_means="Run from source for now",
                                alternative="Package now", alternative_means="Delay the pilot")]))
        if kind == "WORK":
            handoffs.append(facts)
            # A broken restore writes only a failure report, exactly what the draft would accept.
            (Path(question["execution"]["cwd"]) / "restored.txt").write_text(weak)
            return json.dumps(dict(outcome="done", outcomes=met(facts, "Read restored.txt"), launch_recipe="Read restored.txt"))
        if kind == "LEAD2-W3":
            walker = Walker(question)
            if guide:
                if "Previous attempt" in walker.context:
                    return json.dumps(guide)
                assert not silent, "The same silent tester was asked for a final answer twice"
                silent.append(question["execution"].get("session"))
                raise WalkStalled(stall, walker.target, "archive-tester")
            (key, check), = walker.nodes.items()
            walker.record("restore", [key], observed=(walker.product / "restored.txt").read_text(),
                          expected=check["expected"], failure="Only a failure report was restored.")
            # The tester claims success but cites the very step that failed.
            step = dict(action="Read the restored row", evidenceIds=walker.evidence([key]))
            guide.update(tryIt=dict(mainStory="worked", steps=[step]))
            raise WalkStalled(stall, walker.target, "archive-tester")
        proposal = facts["Current proposal"]
        assert later in proposal and "Run from source for now" in proposal
        if kind == "LEAD2-SPEC":
            return json.dumps(dict(reason="Make the comparison explicit",
                story=[_story("s1", goal + " including order"), _story("older", study)],
                promise=[dict(ref="copy", action="Restore the sample",
                              result="Rows match or failure is logged",
                              not_met_if="No log"), dict(ref="study", action="Try an old file",
                              result="An evidenced diagnosis", not_met_if="No attempt")],
                check=[dict(ref="read", action="Read the restored row", expected=weak)],
                link=[dict(source="s1", targets=["copy"]), dict(source="copy", targets=["read"]),
                      dict(source="brief", targets=["older"]), dict(source="older", targets=["study"])],
                access=[dict(id="original", need="Observe the original", supplier="Archive lead",
                             stand_in="Check formatting only", deferred=True)],
                build_order=[dict(outcome=f"Stage {i}", demo=f"Inspect stage {i}", recommend_demo=i in (1, 10),
                                  stories=["s1"] if i == 1 else ["older"] if i == 10 else [],
                                  access=["original"] if i == 1 else [], after=["s1"] if i == 10 else [])
                             for i in range(1, 11)],
                story_effort=[dict(story="s1", low=2, high=4), dict(story="older", low=1, high=2)],
                owner_first=[dict(story="older", why="Need a reader.", start_now="Inspect the header.")]))
        assert kind == "REVIEW"
        assert facts["Proposed access needs"][0]["deferred"] is False
        assert goal in facts["Owner's words"]
        records = dict(line[1:].split("] ", 1) for line in proposal.splitlines() if line.startswith("["))

        def ref(text):
            return next(key for key, body in records.items() if text in body)

        if reference in proposal:
            return json.dumps(dict(reason="Clarify the check", findings="Compare in order", verified=["order"],
                check=[dict(ref=ref(reference), action="Compare both rows", expected=reference)],
                investigations=[dict(ref=ref("No attempt"), reason=study)]))
        assert any("reversible encoding" in gap for gap in facts["Missing proof links"])
        assert weak in proposal
        return json.dumps(dict(reason="A log cannot restore rows", findings="Test the output instead",
            unresolved_issue="Which rows should be read?", finding_id="order",
            promise=[dict(ref=ref("No log"), action="Restore the sample", result="Rows match in order",
                          not_met_if="Any row differs or is missing")],
            check=[dict(ref=ref(weak), action="Read the restored row", expected=reference)],
            investigations=[dict(ref=ref("No attempt"), reason=study)],
            link=[dict(source=ref("No log"), targets=[ref("reversible encoding")])]))

    approve = ("round", "approve")
    with closing(Run(product, tmp_path / "work", goal + ". " + study, {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        _align3_reply(run, approve)
        run.step()
        _align3_reply(run, ("q1", "o1"), approve)
        assert run.step() == "L2-REVIEW"
        assert run.step() == "L2-REVIEW"
        assert run.step() == "B"
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "B"
        card = owner_card_views.offer(run.store, "archive", run.store.cursor().decision, offer)
        state = dict(card=card, living=dict(card_run.glance(run.store, "archive", offer, []), cardButtons=True))
        _card_browser(tmp_path, state, lambda *a, **kw: state, """
  await card.locator(".actions button").first().waitFor();
  await card.locator(".full-plan > summary").press("Enter");
  const first = card.getByRole("group", {name:/demo.*\\b1\\b/i});
  assert.match(await first.locator("label").first().innerText(), /Show me this working\\s+Recommended/);
  assert.equal(await first.locator("input:checked").count(), 0);
  const list = card.locator("ul.changes").filter({hasText:"green,blue"});
  await list.locator("xpath=../summary").press("Enter");
  const item = list.getByRole("listitem").filter({hasText:"green,blue"});
  assert.match(await item.innerText(), /Compare both rows/);
  assert.doesNotMatch(await item.innerText(), /Read the restored row|recorded failure/);
""")
        assert "Wave 1 · Stage 1 · 2–4 person-hours" in card["overview"]
        assert "Inspect the header." in card["overview"]
        demos = [g["question"] for g in card["groups"] if g["id"].startswith("delivery-")]
        assert len(demos) == 10 and all("wave" not in question.lower() for question in demos)
        _align3_reply(run, ("delivery-2", "show"), ("delivery-6", "show"))
    with closing(Run.reopen(product, provider, None)) as run:
        resumed = _align3_offer(run)
        ask = resumed["ask"]
        # A reopened card must distinguish the owner's demo picks from recommendations.
        card = owner_card_views.offer(run.store, "archive", run.store.cursor().decision, resumed)
        assert sorted((p["groupId"], p["optionId"]) for p in card["retained"]) == [
            ("delivery-2", "show"), ("delivery-6", "show")]
        assert all(text in ask["proposal"] for text in (
            later, "Restore the sample", "Must work", "Any row differs", "negative finding is allowed",
            "Needed for this check", "Archive lead", "Check formatting only", "Inspect stage 6"))
        assert "Field check after delivery" not in ask["proposal"]
        assert "reversible encoding" not in ask["proposal"]
        assert _align3_reply(run, ("delivery-10", "show"), approve) == "L2-READY"
        spec = SpecStore(run.store)
        revision = spec.pins()["B"]
        status = frontdoor.state(product)["approvedSpec"]
        assert status["demonstrations"] == ["delivery-2", "delivery-6", "delivery-10"]
        assert status["buildOrder"][-1]["after"]
        plan = run.store.read(offer["subject"]["plan"])
        assert len(plan["required_proof"]) == 2 and list(plan["investigations"].values()) == [study]
        run.step()
        work, = handoffs
        assert work["Mission"]["revision"] == revision == offer["subject"]["lead2_revision"]
        assert work["Mission"]["demo"] == "Inspect stage 2" and work["Mission"]["through"] == 2
        assert "Archive lead" in str(work["Access and local substitutes"])
        assert later in str(work["Approved spec"])
        test, = work["Test these yourself before you return done"].values()
        assert reference in test and weak not in test
        assert run.step() == "L2-WALK"
        stall = dict(walkStall=dict(limit="silence", reason="No final answer"), cleanupVerified=True)
        run.step()
        assert silent == ["archive-tester"] and not run.store.records("lead2_walk"), (
            "The tester left evidence but never answered. There is no verdict to publish.")
        run.step()
        notes = frontdoor.state(product)["releaseNotes"]
        assert notes["mainStoryProven"] is False and not notes["recommendAccept"]
        result, = notes["requiredPromises"].values()
        assert result["label"] == "Rows match in order" and result["status"] == "failed"
