"""C8/C11/C17. Follow the same commitments from Lock through the approved B offer."""

import json
from contextlib import closing

import pytest

from seldon.lead2.store import SpecStore
from test_journey import (
    Run, _align3_enter_expand, _align3_offer, _align3_reply, _card_browser, expanding, expansion,
    understanding,
)


def _locked_run(tmp_path, plan):
    def provider(question):
        if question["kind"] != "LEAD2-ALIGN":
            return json.dumps(plan(question["kind"], question["facts"]))
        return json.dumps(expansion() if expanding(question) else understanding(dict(
            reason="Work in two stages", product_name="Drafts", size="small", size_reason="One view",
            story=[dict(ref="start", story="Save and restore every version")],
            link=[dict(source="brief", targets=["start"])])))

    run = Run(tmp_path / "product", tmp_path / "work", "Give me two milestones, save then share.",
              {"scriptedUser": True}, provider, None)
    _align3_enter_expand(run)
    assert _align3_reply(run, ("round", "review")) == "A"
    assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
    return run


def _promise(ref, text):
    return dict(ref=ref, action="Open", result=text, not_met_if="Missing after restart")


def _story(ref, text):
    return dict(ref=ref, story=text, core_job=True, core_job_why="Requested", nice=False, nice_why="")


@pytest.mark.fast
@pytest.mark.parametrize("saved_choices", [False, True])
def test_fresh_lead_keeps_locked_scope_choices_and_review_through_qualified_b(tmp_path, monkeypatch,
                                                                           saved_choices):
    """Shared journeys use unique option IDs and unchanged proof targets. Crossed edits, silent scope
    loss or reuse of the earlier review would let the owner approve a different product here.
    """
    original, replacement = "Save and restore every version", "Save only the latest version"
    condition = "Only if the recipient can read it offline"
    revised = "The recipient can read offline"
    added = "Anyone with the link can read the archive"
    rewritten = "I must create an account before saving"
    change = added if saved_choices else rewritten
    warning = "Sharing now replaces the previous version instead of keeping a history."
    checks = [dict(ref=f"check{i}", action=f"Save version {i}", expected=f"Restore version {i}")
              for i in range(38)]

    def provider(kind, facts):
        proposal = facts["Current proposal"]
        if kind == "LEAD2-SPEC":
            if "B condition" in facts:
                assert facts["B condition"] == condition
                ref = next(line[1:].split("]")[0] for line in proposal.splitlines() if "Shared" in line)
                return dict(reason="Change acceptance", story_edits=[
                    dict(ref=ref, result=revised, not_met_if="Reading needs a connection")])
            return dict(reason="Plan both milestones", owner_staged=True, check=checks,
                        person=[dict(ref="reader", role="Recipient")],
                        link=[dict(source="reader", targets=["s1", "share"])],
                        scope_changes=[dict(sentence=warning, refs=["s1", "$share"])],
                        story=[_story("s1", replacement), _story("share", "Share a version")],
                        build_order=[dict(outcome="Save", stories=["s1"], demo="Reopen a version"),
                                     dict(outcome="Share", stories=["share"], demo="Read a shared version")])
        assert kind == "REVIEW"
        if revised in proposal:
            if change not in proposal:
                edits = (dict(promise=[_promise("public", added)],
                              link=[dict(source="s1", targets=["public"])]) if saved_choices else
                         dict(story_edits=[dict(ref="s1", story=rewritten)]))
                return dict(reason="Review access", findings=change, scope_changes=[], **edits,
                            finding_id="offline", unresolved_issue="Does the offline copy still work?")
            if saved_choices:
                reader = next(line[1:].split("]")[0] for line in proposal.splitlines() if "Recipient" in line)
                return dict(reason="Check the new rule", findings="Offline reading reviewed",
                            unlink=[dict(source="s1", targets=[reader])],
                            verified=["offline"], scope_changes=[])
            return dict(reason="Check the new rule", findings="Offline reading reviewed",
                        story_edits=[dict(ref="s1", decision="Include offline reading")],
                        verified=["offline"], scope_changes=[])
        choices = [("save", "a", "Local"), ("save", "b", "Remote"),
                   ("read", "a", "Private"), ("read", "b", "Shared")]
        return dict(reason="Choose access", findings="Two choices",
                    questions=[dict(id=key, question=title, recommended_id="a", alternative_id="b",
                                    recommended=first, recommended_means=first,
                                    alternative=second, alternative_means=second)
                               for key, title, first, second in (
                                   ("save", "Save where?", "Local", "Remote"),
                                   ("read", "Who can read?", "Private", "Shared"))],
                    option_story=[dict(question_id="read", option_id="b", ref="s1",
                                       story="Save a shared copy of the latest version", surface="")],
                    option_promise=[dict(question_id=key, option_id=pick, **_promise("access", text))
                                    for key, pick, text in choices])

    with closing(_locked_run(tmp_path, provider)) as run:
        spec = SpecStore(run.store)
        locked = spec.snapshot()
        story = next(ref for ref, row in locked.graph.nodes.items() if row.get("story") == original)
        run.step()
        assert spec.snapshot() == locked
        scope = _align3_offer(run)
        assert scope["gate"] == "scope"
        assert all(text in scope["ask"]["proposal"] for text in (original, replacement))
        from seldon.shared import card_run, frontdoor, owner_card_views

        decision = frontdoor.state(run.project)["waitingFor"]
        details = frontdoor.state(run.project, full_spec=True)["waitingFor"]
        assert decision["request"] == details["request"] == run.store.cursor().decision
        assert decision["subject"] == details["subject"] == scope["subject"]
        assert replacement in decision["ask"]["proposal"] and warning in decision["ask"]["notices"]
        assert details["ask"]["proposal"] == scope["ask"]["proposal"]
        assert all(row["expected"] not in str(decision) for row in checks)
        proposed = spec.snapshot(decision["subject"]["lead2_revision"])

        card = owner_card_views.offer(run.store, "drafts", run.store.cursor().decision, scope)
        short = owner_card_views.describe(owner_card_views.compact(card))
        assert warning in short and int(card["notices"][-1].split()[0]) == len(checks) + 1
        assert all(row["expected"] in card["proposal"] and row["expected"] not in short for row in checks)
        header = card_run.glance(run.store, "drafts", scope, [])
        state = dict(card=card, living=dict(header, cardButtons=not saved_choices))
        _card_browser(tmp_path, state, lambda *a, **kw: state, """
  const comparison = card.locator("#body details").filter({hasText:"Restore version 37"});
  await comparison.locator("summary").waitFor();
  assert.ok((await card.locator("#body").innerText()).includes(""" + json.dumps(warning) + """));
  assert.equal(await comparison.locator("li:visible").count(), 0);
  await comparison.locator("summary").click();
  assert.equal(await comparison.locator("li:visible").count(), 44);
  assert.equal(await comparison.locator("ul").last().locator("li").count(), 3);
""")
        assert spec.snapshot() == locked
        _align3_reply(run, ("round", "approve"))
        assert spec.snapshot().graph == proposed.graph
        assert spec.snapshot().graph.nodes[story]["story"] == replacement
        if saved_choices:
            # Earlier offers carried the edits on each option, without a separate approval binding.
            from seldon.lead2.common import chat

            request = chat.request

            def earlier_offer(*args, **kwargs):
                kwargs.pop("options", None)
                return request(*args, **kwargs)

            monkeypatch.setattr(chat, "request", earlier_offer)
        run.step()
        choices = _align3_offer(run)
        assert [g["id"] for g in choices["ask"]["groups"]] == ["save", "read"]
        _align3_reply(run, ("save", "a"))
        assert _align3_offer(run)["gate"] == "Review choices"
        _align3_reply(run, ("read", "b"))
        if saved_choices:
            pending = _align3_offer(run)
            assert pending["gate"] == "scope" and spec.snapshot().graph.nodes[story]["story"] == replacement
            assert pending["ask"]["notices"][:2] == ["Local", "Shared"]
            assert "Remote" not in pending["ask"]["proposal"] and "Private" not in pending["ask"]["proposal"]
            _align3_reply(run, ("round", "approve"))
        assert {n["result"] for n in spec.snapshot().graph.nodes.values() if n["kind"] == "promise"} == {
            "Local", "Shared"}
        run.step()
        first = _align3_offer(run)
        assert first["gate"] == "B"
        summary = first["ask"]["proposal"]
        assert "Local" in summary and "Shared" in summary
        assert [g["options"][1]["means"] for g in first["ask"]["groups"][:2]] == [
            "Reopen a version", "Read a shared version"]
        _align3_reply(run, ("round", "approve"), words=condition)
        assert "B" not in spec.pins()
        run.step()
        followup = _align3_offer(run)
        assert followup["gate"] == "scope"
        assert warning not in str(followup["ask"]["notices"]) and "2" in followup["ask"]["notices"][0]
        assert _align3_reply(run, ("round", "approve")) == "L2-REVIEW"
        assert "B" not in spec.pins()
        before = spec.snapshot()
        run.step()
        pending = _align3_offer(run)
        assert pending["gate"] == "scope" and spec.snapshot() == before
        assert change in pending["ask"]["proposal"] and change in str(pending["ask"]["notices"])
        assert _align3_reply(run, ("round", "approve")) == "L2-REVIEW"
        assert change in str(spec.snapshot().graph.nodes)
        assert run.step() == "B"
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and "B" not in spec.pins()
        review = run.store.read(offer["subject"]["review"])
        assert review["kind"] == "REVIEW" and review["answer"]["findings"] == "Offline reading reviewed"
        assert revised in offer["ask"]["proposal"]
        detail = "Recipient" if saved_choices else "Include offline reading"
        assert detail in str(offer["ask"]["changes"])
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"
        receipt = run.store.read(run.store.cursor().B)
        assert receipt["subject"] == offer["subject"]
        assert spec.pins()["B"] == offer["subject"]["lead2_revision"]
        plan = run.store.read(receipt["subject"]["plan"])
        assert [row["outcome"] for row in plan["build_order"]] == ["Save", "Share"]
        expected = {"Local", revised, added} if saved_choices else {"Local", revised}
        assert {spec.snapshot().graph.nodes[ref]["result"] for ref in plan["required_proof"]} == expected


@pytest.mark.fast
def test_fresh_lead_small_owner_can_split_and_see_unmatched_proof(tmp_path):
    """An unlinked promise still needs proof even if the reviewer gives an unknown exception."""
    def provider(kind, facts):
        if kind == "REVIEW":
            return dict(reason="Check access", findings="Ready",
                        investigations=[dict(ref="unmatched", reason="The owner asked for a study.")])
        assert kind == "LEAD2-SPEC"
        if facts.get("Split into waves"):
            return dict(reason="Two milestones", build_order=[
                dict(outcome="Save", stories=["s1"]), dict(outcome="Share", stories=["s2"])])
        return dict(reason="One delivery", story=[_story("share", "Share a version")],
                    promise=[_promise("history", "Version history")],
                    build_order=[dict(outcome="All", stories=["s1", "share"])])

    with closing(_locked_run(tmp_path, provider)) as run:
        run.user = None
        run.run()
        first = _align3_offer(run)
        assert "Version history · Must work" in first["ask"]["proposal"]
        assert "Promise has no check yet: Version history" in first["ask"]["proposal"]
        split = next(g["id"] for g in first["ask"]["groups"] if any(o["id"] == "split" for o in g["options"]))
        _align3_reply(run, (split, "split"), ("round", "approve"))
        run.user = None
        run.run()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and not run.store.cursor().B
        assert "- Wave 1 · Save\n- Wave 2 · Share" in offer["ask"]["proposal"]
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"
