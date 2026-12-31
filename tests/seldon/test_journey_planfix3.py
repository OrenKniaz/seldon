"""C8/C11/C17. Follow the same commitments from Lock through the approved B offer."""

import json
from contextlib import closing

import pytest

from shared.align_fixture import project_records, last_words
from seldon.lead2.store import SpecStore
from test_journey import (
    Run, _align3_enter_expand, _align3_offer, _align3_reply, expanding, expansion,
    understanding,
)


def _locked_run(tmp_path, plan):
    def provider(question):
        if question["kind"] != "LEAD2-ALIGN":
            return json.dumps(plan(question["kind"], project_records(question)))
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
def test_fresh_lead_keeps_locked_scope_choices_and_review_through_qualified_b(tmp_path):
    """Shared journeys use unique option IDs and unchanged proof targets. Crossed edits, silent scope
    loss or reuse of the earlier review would let the owner approve a different product here.
    """
    original, replacement = "Save and restore every version", "Save only the latest version"
    condition = "Only if the recipient can read it offline"
    revised = "The recipient can read offline"
    rewritten = "Save a shared copy for offline reading"
    warning = "You can now share a version."
    checks = [dict(ref=f"check{i}", action=f"Save version {i}", expected=f"Restore version {i}")
              for i in range(38)]

    def provider(kind, facts):
        proposal = facts["Current proposal"]
        if kind == "LEAD2-SPEC":
            if "B condition" in facts:
                assert last_words(facts) == condition
                ref = next(line[1:].split("]")[0] for line in proposal.splitlines() if "Shared" in line)
                return dict(reason="Change acceptance", story_edits=[
                    dict(ref=ref, result=revised, not_met_if="Reading needs a connection")])
            return dict(reason="Plan both milestones", owner_staged=True, check=checks,
                        person=[dict(ref="reader", role="Recipient")],
                        link=[dict(source="reader", targets=["s1", "share"])],
                        scope_changes=[dict(sentence=warning, refs=["s1", "$share"])],
                        story=[_story("s1", original + " from disk"), _story("share", "Share a version")],
                        build_order=[dict(outcome="Save", stories=["s1"], demo="Reopen a version"),
                                     dict(outcome="Share", stories=["share"], demo="Read a shared version")])
        assert kind == "REVIEW"
        if revised in proposal:
            if rewritten not in proposal:
                return dict(reason="Review access", findings=rewritten, scope_changes=[],
                            story_edits=[dict(ref="s1", story=rewritten)],
                            finding_id="offline", unresolved_issue="Does the offline copy still work?")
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
                                       story=replacement, surface="")],
                    option_promise=[dict(question_id=key, option_id=pick, **_promise("access", text))
                                    for key, pick, text in choices])

    with closing(_locked_run(tmp_path, provider)) as run:
        spec = SpecStore(run.store)
        locked = spec.snapshot()
        story = next(ref for ref, row in locked.graph.nodes.items() if row.get("story") == original)
        run.step()
        assert spec.snapshot().graph.nodes[story]["story"] == original + " from disk"
        assert spec.snapshot(locked.revision) == locked
        run.step()
        choices = _align3_offer(run)
        assert [g["id"] for g in choices["ask"]["groups"]] == ["save", "read"]
        _align3_reply(run, ("save", "a"))
        assert _align3_offer(run)["gate"] == "Review choices"
        _align3_reply(run, ("read", "b"))
        assert spec.snapshot().graph.nodes[story]["story"] == replacement
        assert {n["result"] for n in spec.snapshot().graph.nodes.values() if n["kind"] == "promise"} == {
            "Local", "Shared"}
        run.step()
        first = _align3_offer(run)
        assert first["gate"] == "B"
        summary = first["ask"]["proposal"]
        assert "Local" in summary and "Shared" in summary
        from seldon.shared import frontdoor
        brief = frontdoor.state(run.project)["waitingFor"]["ask"]["proposal"]
        assert warning in brief and all(row["expected"] not in brief for row in checks)
        assert all(row["expected"] in summary for row in checks)
        assert [g["options"][1]["means"] for g in first["ask"]["groups"][:2]] == [
            "Reopen a version", "Read a shared version"]
        _align3_reply(run, ("round", "approve"), words=condition)
        assert "B" not in spec.pins()
        assert run.step() == "L2-REVIEW" and "B" not in spec.pins()
        assert run.step() == "L2-REVIEW" and not run.store.cursor().decision
        assert rewritten in str(spec.snapshot().graph.nodes)
        assert run.step() == "B"
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and "B" not in spec.pins()
        review = run.store.read(offer["subject"]["review"])
        assert review["kind"] == "REVIEW" and review["answer"]["findings"] == "Offline reading reviewed"
        assert revised in offer["ask"]["proposal"]
        assert rewritten in str(offer["ask"]["changes"]) and warning not in str(offer["ask"])
        assert "Include offline reading" in str(offer["ask"]["changes"])
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"
        receipt = run.store.read(run.store.cursor().B)
        assert receipt["subject"] == offer["subject"]
        assert spec.pins()["B"] == offer["subject"]["lead2_revision"]
        plan = run.store.read(receipt["subject"]["plan"])
        assert [row["outcome"] for row in plan["build_order"]] == ["Save", "Share"]
        expected = {"Local", revised}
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
