"""C8/C11/C17. Follow the same commitments from Lock through the approved B offer."""

import json
from contextlib import closing

import pytest

from seldon.lead2.store import SpecStore
from test_journey import (
    Run, _align3_enter_expand, _align3_offer, _align3_reply, expanding, expansion, understanding,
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
def test_fresh_lead_keeps_locked_scope_choices_and_review_through_qualified_b(tmp_path):
    """Shared journeys use unique option IDs and valid proof targets. Crossed edits, silent scope
    loss or reuse of the earlier review would let the owner approve a different product here.
    """
    original, replacement = "Save and restore every version", "Save only the latest version"
    condition = "Only if the recipient can read it offline"
    revised = "The recipient can read offline"

    def provider(kind, facts):
        if kind == "LEAD2-REQUIRED-PROOF":
            targets = {row["result"]: ref for ref, row in facts["Promises"].items()}
            picks = [targets[revised]] if revised in targets else [targets["Local"], "missing-id"]
            return dict(required=picks)
        proposal = facts["Current proposal"]
        if kind == "LEAD2-SPEC":
            if "B condition" in facts:
                assert facts["B condition"] == condition
                ref = next(line[1:].split("]")[0] for line in proposal.splitlines() if "Shared" in line)
                return dict(reason="Change acceptance", amendments=[
                    dict(ref=ref, result=revised, not_met_if="Reading needs a connection")])
            return dict(reason="Plan both milestones", owner_staged=True,
                        story=[_story("s1", replacement), _story("share", "Share a version")],
                        build_order=[dict(outcome="Save", stories=["s1"], demo="Reopen a version"),
                                     dict(outcome="Share", stories=["share"], demo="Read a shared version")])
        assert kind == "REVIEW"
        if revised in proposal:
            return dict(reason="Check the new rule", findings="Offline reading reviewed")
        choices = [("save", "a", "Local"), ("save", "b", "Remote"),
                   ("read", "a", "Private"), ("read", "b", "Shared")]
        return dict(reason="Choose access", findings="Two choices",
                    questions=[dict(id=key, question=title, recommended_id="a", alternative_id="b",
                                    recommended=first, recommended_means=first,
                                    alternative=second, alternative_means=second)
                               for key, title, first, second in (
                                   ("save", "Save where?", "Local", "Remote"),
                                   ("read", "Who can read?", "Private", "Shared"))],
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
        _align3_reply(run, ("round", "approve"))
        assert spec.snapshot().graph.nodes[story]["story"] == replacement
        run.step()
        choices = _align3_offer(run)
        assert [g["id"] for g in choices["ask"]["groups"]] == ["save", "read"]
        _align3_reply(run, ("save", "a"))
        assert _align3_offer(run)["gate"] == "Review choices"
        _align3_reply(run, ("read", "b"))
        assert {n["result"] for n in spec.snapshot().graph.nodes.values() if n["kind"] == "promise"} == {
            "Local", "Shared"}
        run.step()
        first = _align3_offer(run)
        assert first["gate"] == "B"
        summary = first["ask"]["proposal"]
        assert "missing-id" in summary
        assert "Reopen a version" in summary and "Read a shared version" in summary
        _align3_reply(run, ("round", "approve"), words=condition)
        assert "B" not in spec.pins()
        run.step()
        assert _align3_offer(run)["gate"] == "scope"
        assert _align3_reply(run, ("round", "approve")) == "L2-REVIEW"
        assert "B" not in spec.pins()
        assert run.step() == "B"
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and "B" not in spec.pins()
        review = run.store.read(offer["subject"]["review"])
        assert review["kind"] == "REVIEW" and review["answer"]["findings"] == "Offline reading reviewed"
        delta = offer["ask"]["delta"]
        assert "Local" in delta and "missing-id" in delta and revised in delta
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"
        receipt = run.store.read(run.store.cursor().B)
        assert receipt["subject"] == offer["subject"]
        assert spec.pins()["B"] == offer["subject"]["lead2_revision"]
        plan = run.store.read(receipt["subject"]["plan"])
        assert [row["outcome"] for row in plan["build_order"]] == ["Save", "Share"]
        assert [spec.snapshot().graph.nodes[ref]["result"] for ref in plan["required_proof"]] == [revised]


@pytest.mark.fast
def test_fresh_lead_small_owner_can_split_and_see_unmatched_proof(tmp_path):
    """A single small draft with only unknown targets used to hide both issues at B."""
    def provider(kind, facts):
        if kind == "LEAD2-REQUIRED-PROOF":
            return dict(required=["unmatched"])
        if kind == "REVIEW":
            return dict(reason="Check access", findings="Ready")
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
        assert "unmatched" in first["ask"]["proposal"]
        split = next(g["id"] for g in first["ask"]["groups"] if any(o["id"] == "split" for o in g["options"]))
        _align3_reply(run, (split, "split"), ("round", "approve"))
        run.user = None
        run.run()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and not run.store.cursor().B
        assert "1. Save" in offer["ask"]["proposal"] and "2. Share" in offer["ask"]["proposal"]
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"
