"""C6/C8/C18. Follow one reply through an internal reopen, a failed draft and Lock."""

import json
from contextlib import closing

import pytest

from seldon.lead2.pages.status_read import status
from seldon.lead2.planning.prompts import render
from seldon.shared import frontdoor, owner_card_views
from test_journey import Run, _align3_question, _align3_reply, expansion, understanding
from test_journey_planfix1 import card, move


@pytest.mark.fast
def test_outcomefix2_carries_the_outcome_across_reopen_and_retry(tmp_path):
    """A short happy path misses sparse drafts, a reused question ID and an undelivered answer."""
    product = tmp_path / "desk"
    goal = "Keep a reliable shared record across shifts."
    revised = "Keep a shared record through handoff and restart."
    bars = ["Keyboard access", "Recover interrupted saves", "Show conflicting edits"]
    work = ["Check existing entries first", "Then bring in older records"]
    brief = "Handovers need a dependable log. What am I missing?"
    first = "Use the shared record."
    second = "Change the writer. What am I missing?"
    late = "Forget sharing for the preview. I found two signed copies."
    note = "Extend that goal to restarts too. Resume interrupted work instead of just recovering saves."
    reflection = "A solo preview can show conflicting copies while the shared handoff stays in scope."
    priority = "Show one writer first, then demonstrate handoff."
    pending = "Decide who resolves conflicting entries."
    reading = dict(outcome=goal, priorities=[priority], quality=bars, open_decisions=[pending])
    changed = dict(reading, outcome=revised, quality=[bars[0], "Resume after restart", bars[2]])
    later = _align3_question(8)
    risk = move("challenge", "Paper copies go stale.", "q1")
    question = dict(id="limits", kind="question", quote="What am I missing?", person="")
    calls = repairs = 0

    def planner(q):
        nonlocal calls, repairs
        facts = q["facts"]
        if q["kind"] == "LEAD2-SPEC":
            assert facts["Vision quality bar"] == [bars[0], "Resume after restart", bars[2]]
            assert facts["Development work"] == work
            assert {revised, priority} <= set(facts["Owner-settled choices"])
            assert pending in facts["Vision limits still to address"]
            assert later["question"] in str(facts["Vision limits still to address"])
            return json.dumps(dict(reason="Deliver the record", build_order=[dict(outcome=goal, stories=["s1"])]))
        if "Draft links" in facts:
            repairs += 1
            bad, = facts["Draft links"]
            return json.dumps(dict(changes=[dict(field="link", id=bad, value=None)] if retry else [],
                                   correction_note=""))
        calls += 1
        body = dict(reason="Review changes", product_name="Desk", size="small", size_reason="One view")
        if calls == 1:
            body.update(idea_headline=goal, quality_bar=bars, in_scope=["Share entries"], build_work=work,
                        person=[dict(ref=k, role=k) for k in ("reader", "writer")],
                        story=[dict(ref="log", story=goal)], link=[dict(source="brief", targets=["log"])],
                        questions=[_align3_question(1)], turn=[risk],
                        named=[dict(question, reason="Consider a handoff.", source="brief")])
        else:
            roles = {r["label"]: r["id"] for r in facts["Product understanding"]["walks"]["roles"]}
            handles.append(roles["writer"])
            body.update(synthesis=[], idea_headline="Review today’s edits", quality_bar=bars[:1])
            prompt, _ = render(q)
            messages = [brief, first, second, late, note, "Keep the order."][:calls - (calls >= 4)]
            assert all(prompt.count(message) == 1 for message in messages)
            assert [prompt.index(m) for m in messages] == sorted(prompt.index(m) for m in messages)
            if calls == 2:
                assert facts["Latest owner message ID"] in facts["Earlier replies"]
                body.update(retire=[roles["reader"]], questions=[later, _align3_question(2)],
                            concerns=[dict(question=later["id"], disposition="later", why="Wave 4 · migration")],
                            turn=[dict(risk, text="Printouts age quickly.")])
            elif calls == 3:
                return json.dumps(dict(expansion(), reopenUnderstanding="A different person enters changes.",
                    named=[dict(question, reason="Check who may overwrite a change.")]))
            elif calls == 4:
                body.update(turn=[move("reflect", "The writer makes corrections.", "writer")])
            elif calls == 5:
                concern, = facts["Concerns already raised"]
                assert facts["Product understanding"]["quality"] == bars
                body.update(synthesis=[reading], reason=reflection,
                            turn=[dict(risk, text="A second copy was changed.", evidence="Two signed copies.",
                                       focus=[concern])], new_evidence=[concern])
            elif calls == 6:
                assert prompt.count(reflection) == 1 and "Check who may overwrite a change." in prompt
                assert prompt.index(late) < prompt.index("Current synthesis written here.") < prompt.index(note)
                assert facts["Product understanding"]["priorities"] == [priority]
                assert facts["Product understanding"]["open decisions"] == [pending]
                body.update(synthesis=[changed], reason="Extend the handoff guarantee across restarts.")
            elif calls == 7:
                body.update(link=[dict(source="brief", targets=["missing"])])
            else:
                assert facts["Product understanding"]["ambition"] == revised
                return json.dumps(expansion())
        return json.dumps(understanding(body))

    handles, retry = [], False
    with closing(Run(product, tmp_path / "workers", brief, {}, planner, None)) as run:
        assert run.step() == "A"
        assert card(run)["passage"][0] == ("Answer", "Consider a handoff.")
        assert _align3_reply(run, ("q1", "o1"), words=first) == "ALIGN"
        assert run.step() == "A"
        shown = card(run)
        turn = shown["turn"]
        assert (turn["ambition"], turn["quality"], turn["inScope"]) == (goal, bars, ["Share entries"])
        assert status(run.store)["idea"]["line"] == goal
        assert "Printouts age quickly." not in str(shown["passage"])
        assert later["id"] not in {g["id"] for g in shown["groups"]}
        assert len(turn["agreed"]) == 1 and "Save" in turn["agreed"][0]
        assert later["question"] in str(turn["deferred"]) and "Wave 4" in str(turn["deferred"])
        assert _align3_question(2)["question"] in str(turn["open"])
        assert _align3_reply(run, ("round", "confirm-note"), words=second) == "ALIGN"
        assert run.step() == "ALIGN" and run.step() == "A"
        assert card(run)["passage"][0] == ("Answer", "Check who may overwrite a change.")
        assert len(set(handles)) == 1
        assert _align3_reply(run, words=late) == "ALIGN" and run.step() == "A"
        assert ("Evidence", "Two signed copies.") in card(run)["passage"]
        assert "Answer" not in dict(card(run)["passage"])
        shown = card(run)
        assert reflection in dict(shown["passage"]).values()
        assert shown["turn"]["ambition"] == goal and shown["turn"]["quality"] == bars
        assert priority in shown["turn"]["agreed"] and pending in shown["turn"]["open"]
        assert _align3_reply(run, words=note) == "ALIGN"
        assert run.step() == "A"
        assert status(run.store)["idea"]["line"] == revised
        assert _align3_reply(run, words="Keep the order.") == "ALIGN"
        run.user = None
        run.run()
        recovery = card(run)
        assert recovery["gate"] == "Repeated work"
        text = owner_card_views.describe(recovery)
        assert "Retry" in text and "Pause" in text
        assert all(token not in text for token in ("draft:", "missing", "brief", "Attempt", "link"))
        assert "draft:" not in str(frontdoor.state(product)["waitingFor"])
    with closing(Run.reopen(product, planner, None)) as run:
        retry = True
        assert _align3_reply(run, ("round", "retry")) == "ALIGN"
        assert run.step() == "A" and card(run)["turn"]["round"] >= 6
        assert calls == 7 and repairs == 3
        assert card(run)["turn"]["quality"] == changed["quality"]
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN" and run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
