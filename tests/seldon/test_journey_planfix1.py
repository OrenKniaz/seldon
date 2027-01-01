"""C6/C8/C23/C29. Exercise the stored offer, planner, owner and A pin together."""

from contextlib import closing

import pytest

from shared.align_fixture import project_records
from seldon.lead2.store import SpecStore
from seldon.shared import owner_card_views, owner_cards
from test_journey import (
    _align3_enter_expand, _align3_idea, _align3_offer, _align3_question, _align3_reply,
    _align3_run, _align3_understanding, expansion,
)

pytestmark = pytest.mark.fast
READY = [dict(ready=True, why="The remaining choices can wait.")]
CORE = dict(id="core", topic="Core result", ideaIds=[], reason="The current result meets the stated need.")


def card(run):
    return owner_card_views.offer(run.store, "demo", run.store.cursor().decision, _align3_offer(run))


def move(kind, text, *focus):
    return dict(kind=kind, focus=list(focus), text=text, payoff="", cost="One extra entry.", branches=[],
                evidence="A missing record.", alternative="Keep a copy.")


def test_mixed_reply_survives_bad_references_and_reaches_the_pinned_plan(tmp_path):
    """A valid link journey misses blank continuations, crossed answers and steps lost between pages."""
    initial = _align3_understanding(turn=[move("challenge", "Check the first record.", "lead")])
    questions = [_align3_question(i) for i in range(1, 7)]
    note = ("Use your recommendations for the rest. Add history, pass reminders and review now. "
            "Keep a copy, then restore it. What else is missing?")
    advice = "Verify the copy before relying on it."

    def grow(question):
        facts = project_records(question)
        if not facts["Alignment"].get("newDirection"):
            return dict(expansion(), questions=questions, readiness=READY,
                        ideas=[_align3_idea(k) for k in ("history", "reminders", "alerts")],
                        topics=[dict(CORE, ideaIds=["reminders"], reason="")])
        ideas = {r["title"]: r["id"] for r in facts["Alignment"]["ideas"]}
        ids = {g["id"]: g["issueId"] for g in facts["Alignment"]["issues"]}
        return dict(expansion(), readiness=READY, questions=[questions[2]],
                    matched_answers=[
                        dict(question="q3", action="continue", decision="", why="Same choice."),
                        dict(question="q4", action="answer", decision=ids["q5"], why="Crossed."),
                        dict(question="q5", action="answer", decision="", why="Save.")],
                    selections=[dict(group="questions", option="recommended", text=""),
                                dict(group=ideas["Review history"], option="accept", text=""),
                                dict(group=ideas["Review reminders"], option="pass", text=""),
                                dict(group="round", option="review", text="")],
                    ideas=[_align3_idea("history")],
                    named=[dict(id=k, kind=kind, quote=quote, person="", reason=reason,
                                source=facts["Handles"][facts["Alignment"]["replySource"]])
                           for k, kind, quote, reason in [
                               ("copy", "step", "Keep a copy", ""), ("restore", "step", "restore it", ""),
                               ("advice", "question", "What else is missing?", advice),
                               ("checks", "topic", "Verify the copy", "")]],
                    turn=[move("reflect", "Save a copy.", "copy", "lead"),
                          move("challenge", "Check the copy.", "lead")],
                    placements=[dict(tile="lead", stories=[], feature="Copies", scope="in",
                                     confidence="asked for", decision="", why="Requested.")])

    def plan(question):
        facts = project_records(question)
        assert "restore it" in str(facts["Alignment"]["thin"])
        assert "review history in the queue" in facts["Current proposal"]
        return dict(reason="Deliver history", build_order=[dict(outcome="See changes", stories=["s1"])])

    with closing(_align3_run(tmp_path, initial, grow, plan=plan)) as run:
        _align3_enter_expand(run)
        first = card(run)
        assert "q6" in first["turn"]["remaining"]
        alerts = first["mapView"]["ideas"][2]["id"]
        assert _align3_reply(run, ("q1", "o2"), ("q6", "other", "Keep both."),
                             (alerts, "reject"), words=note) == "ALIGN"
        assert run.step() == "A"
        review = card(run)
        turn = review["turn"]
        assert turn["stage"] == "lock" and not turn["issues"]
        assert review["passage"][0] == ("Answer", advice)
        assert "Check the copy." in owner_card_views.describe(review)
        assert len(turn["decisions"]) == 6
        assert {d["group"]: d["text"] or d["label"] for d in turn["decisions"]} == {
            "q1": "Print", "q2": "Save", "q3": "Save", "q4": "Save", "q5": "Save", "q6": "Keep both."}
        assert [row["status"] for row in review["mapView"]["ideas"]] == ["accepted", "passed", "rejected"]
        assert any(t["ownerSource"] == turn["owner"]["receipt"] for t in review["mapView"]["tiles"])
        for phrase in ("restore it", "Verify the copy", "Core result"):
            assert any(phrase in risk for risk in turn["risks"])
        assert any("restore it" in row["label"] for row in review["mapView"]["unplaced"])
        assert "Save" in str(project_records(run.store.records("question")[-1][2])["conversation"])
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert len(run.store.records("decision_request")) == 3
        assert run.step() == "L2-REVIEW"


def test_crossed_answer_and_stale_qualification_never_pin(tmp_path):
    """Whole-request staleness misses stale qualifiers, and a clean handoff misses changed risk."""
    initial = _align3_understanding(questions=[_align3_question(1), _align3_question(2)])
    risk = "Recovery has never been tried."

    def grow(question):
        facts = project_records(question)
        if facts["Alignment"].get("pendingLock"):
            return dict(expansion(), thin=[risk], readiness=[],
                        note_effect=[dict(effect="handoff", why="For planning only.")])
        if facts["Alignment"].get("newDirection"):
            ids = {g["id"]: g["issueId"] for g in facts["Alignment"]["issues"]}
            return dict(expansion(), topics=[CORE], readiness=READY, matched_answers=[
                dict(question="q1", action="answer", decision=ids["q2"], why="Print."),
                dict(question="q2", action="answer", decision="", why="Keep both.")])
        return dict(expansion(), topics=[CORE], readiness=READY)

    with closing(_align3_run(tmp_path, initial, grow)) as run:
        _align3_enter_expand(run)
        assert _align3_reply(run, ("round", "review"), words="Print the first. Keep both for the second.") == "ALIGN"
        assert run.step() == "A"
        review = card(run)
        assert review["turn"]["stage"] == "lock"
        assert [g["id"] for g in review["turn"]["issues"]] == ["q1"]
        assert [d["text"] for d in review["turn"]["decisions"]] == ["Keep both."]
        assert _align3_reply(run, ("q1", "o2")) == "ALIGN"
        assert run.step() == "A"
        ref = run.store.cursor().decision
        picks = [dict(groupId="round", optionId="approve"),
                 dict(groupId="old", optionId="other", text="Only with a copy.")]
        with pytest.raises(ValueError, match="old"):
            owner_cards.submit(run.store, ref, None, "bad", picks, None, ValueError)
        assert not SpecStore(run.store).pins() and run.store.cursor().decision == ref
        assert _align3_reply(run, ("round", "approve-note"), words="Explain recovery in the plan.") == "ALIGN"
        assert run.step() == "A"
        assert not SpecStore(run.store).pins() and risk in card(run)["turn"]["risks"]
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"


def test_words_only_resolve_missing_readiness_without_accepting_open_defaults(tmp_path):
    """Clicks mask missing verbal bindings. Optional questions must stay visible without becoming designs."""
    note = "Use your recommendations, add history, pass alerts and review now."

    def grow(question):
        facts = project_records(question)
        if "Rejected draft addresses" in facts:
            return dict(changes=[dict(field="topics", id="core", value=CORE)],
                        retry=[], cannot_complete=[], correction_note="")
        if not facts["Alignment"].get("newDirection"):
            return dict(expansion(), questions=[_align3_question(1)], readiness=[],
                        ideas=[_align3_idea(key) for key in ("history", "alerts")])
        return dict(expansion(), readiness=READY, questions=[_align3_question(2)],
                    topics=[dict(CORE, ideaIds=["missing"], reason="")],
                    selections=[dict(group=g, option=o, text="") for g, o in [
                        ("questions", "recommended"), ("history", "accept"), ("alerts", "pass"),
                        ("round", "review")]])

    first = _align3_understanding()
    with closing(_align3_run(tmp_path, first, grow)) as run:
        assert run.step() == "A"
        # Agreement in words must move on like the button, not return the same card.
        first.update(lock_intent="continue", person=[], story=[],
                     map={key: [] for key in first["map"]})
        assert _align3_reply(run, words="Looks right, go on.") == "ALIGN"
        while run.step() == "ALIGN":
            pass
        assert card(run)["turn"]["stage"] == "expand" and not SpecStore(run.store).pins()
        assert _align3_reply(run, ("round", "review")) == "A"
        assert card(run)["turn"]["required"] and not SpecStore(run.store).pins()
        assert _align3_reply(run, words=note) == "ALIGN" and run.step() == "A"
        offer = card(run)
        assert offer["turn"]["stage"] == "lock"
        assert "How should shift 2 close?" in owner_card_views.describe(offer)
        assert [d["label"] for d in offer["turn"]["decisions"]] == ["Save"]
        assert [i["status"] for i in offer["mapView"]["ideas"]] == ["accepted", "passed"]
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        graph = SpecStore(run.store).snapshot().graph
        assert not any(n["kind"] == "design" for n in graph.nodes.values())
        [story] = [k for k, n in graph.nodes.items() if n["kind"] == "story"]
        [source] = [k for k, n in graph.nodes.items() if n.get("words") == note]
        assert (source, story) in graph.links


def test_polite_go_ahead_still_offers_the_first_idea(tmp_path):
    """Wording that sounds like a wish to lock must not hide an idea the owner never saw."""
    def grow(question):
        return dict(expansion(), readiness=READY, topics=[CORE], ideas=[_align3_idea("history")])

    first = _align3_understanding()
    with closing(_align3_run(tmp_path, first, grow)) as run:
        assert run.step() == "A"
        first.update(lock_intent="stated", person=[], story=[],
                     map={key: [] for key in first["map"]})
        assert _align3_reply(run, words="The rest is fine, that's it.") == "ALIGN"
        while run.step() == "ALIGN":
            pass
        [idea] = [g for g in _align3_offer(run)["ask"]["groups"] if g["id"].startswith("idea:")]
        assert {"accept", "pass"} <= {o["id"] for o in idea["options"]}


def test_review_shows_unbound_concerns_and_recovers_a_stalled_edit(tmp_path):
    """A working revision ID and explicit readiness conceal lost edits and invisible blockers."""
    def grow(question):
        alignment = project_records(question)["Alignment"]
        if alignment.get("newChoices"):
            return dict(expansion(), topics=[CORE], readiness=READY)
        if not alignment.get("ideas"):
            return dict(expansion(), ideas=[_align3_idea("history")], topics=[CORE])
        return dict(expansion(), questions=[_align3_question(1)], readiness=[],
                    concerns=[dict(question="When should this close?", disposition="material",
                                   why="A record could be lost.")])

    with closing(_align3_run(tmp_path, _align3_understanding(), grow)) as run:
        _align3_enter_expand(run)
        idea = card(run)["mapView"]["ideas"][0]["id"]
        assert _align3_reply(run, (idea, "other", "Keep a copy."), ("round", "review")) == "ALIGN"
        assert run.step() == "A"
        review = card(run)
        assert review["turn"]["stage"] == "lock"
        text = owner_card_views.describe(review)
        assert "A record could be lost." in text and "How should shift 1 close?" in text
        assert review["turn"]["required"] and not SpecStore(run.store).pins()
        assert any(o["id"] == "accept" for g in review["groups"] if g["id"] == idea for o in g["options"])
        assert _align3_reply(run, (idea, "accept"), ("q1", "o2"), ("round", "review")) == "ALIGN"
        assert run.step() == "A" and card(run)["turn"]["stage"] == "lock"
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
