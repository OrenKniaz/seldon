"""C8/C10. Follow owner corrections from the displayed plan to a reopened build."""

import asyncio
import json
from contextlib import closing

import pytest

from seldon.lead2.store import SpecStore
from seldon.shared import frontdoor, owner_card_views
from test_journey import Run, _align3_enter_expand, _align3_offer, _align3_reply, expanding, expansion, understanding, met


@pytest.mark.fast
@pytest.mark.parametrize("route", ["note", "B", "explanation", "empty"])
def test_same_saved_priority_and_card_across_consent(tmp_path, monkeypatch, route):
    """B picks alone miss notes, false receipts on prose-only edits, and stale assignments after approval."""
    product = tmp_path / "desk"
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    request = "Make Preview a must."
    second = "Move Preview to the first wave."
    stale = "Require a remote account for every draft."
    builds = []

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Edit a draft", product_name="Desk", size="small", size_reason="One editor",
                settled=[stale]))
        elif kind == "REVIEW":
            answer = dict(reason="Reviewed", findings="Ready")
        elif kind == "WORK":
            builds.append(facts)
            answer = dict(outcome="done", outcomes=met(facts, "Opened a draft"))
        elif "Proposed build order" not in facts:
            answer = dict(reason="Two milestones", owner_staged=True,
                          story=[dict(ref=s, story=s, core_job=False, nice=True,
                                      core_job_why="Optional", nice_why="Extra") for s in ("Draft", "Preview")],
                          design=[dict(ref="local", decision="Offline only", reason="No network", words="Local")],
                          build_order=[dict(outcome=s, stories=[s], demo=s) for s in ("Draft", "Preview")])
        else:
            preview, = facts["Proposed build order"][1]["stories"]
            notes = {text: ref for ref, text in facts.get("Owner notes", {}).items()}
            key = notes.get(request) or facts.get("Owner answer ID")
            answer = dict(reason="Applied everything", inbox_effects={key: "Applied everything"},
                          story_edits=[dict(request=key, ref=preview, priority="must")])
            if route == "empty":
                answer["story_edits"] = []
            if route == "explanation":
                answer.update(story_edits=[], story=[dict(ref=preview, story="Preview is essential", title="Preview")])
            if second in notes:
                answer["story_edits"].append(dict(request=notes[second], ref=preview, wave=1))
        return json.dumps(answer)

    def note(words):
        result = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(product), words=words, now=True)))
        assert result.structured_content["saved"]

    approve = ("round", "approve")
    with closing(Run(product, tmp_path / "work", "Write local drafts", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        ref = next(row["id"] for row in _align3_offer(run)["ask"]["priorities"] if row["story"] == "Preview")
        if route in {"B", "empty"}:
            _align3_reply(run, words=request)
            if route == "B":
                assert run.step() == "L2-REVIEW"
            assert run.step() == run.step() == "B"
        else:
            assert _align3_reply(run, ("delivery-1", "show"), approve) == "L2-READY"
            note(request)
            if route == "note":
                note(second)
            run.step()
            assert SpecStore(run.store).snapshot().graph.nodes[ref]["priority"] == "nice"
        card = owner_card_views.offer(run.store, "desk", run.store.cursor().decision, _align3_offer(run))
        text = owner_card_views.short_description(owner_card_views.compact(card))
        assert request in text and "Applied everything" not in text
        if route in {"empty", "explanation"}:
            assert "not applied:" in text.lower() and "nice → must" not in text
            return
        assert "nice → must" in text and ("Wave 2 → Wave 1" if route == "note" else "Wave 2") in text
        assert _align3_reply(run, approve) == "L2-READY"
    with closing(Run.reopen(product, provider, None)) as run:
        assert SpecStore(run.store).snapshot().graph.nodes[ref]["priority"] == "must"
        run.step()
        assert builds[0]["Approved spec"]["outcomes"][ref]["priority"] == "must"
        assert stale not in str(builds[0]) and "Offline only" in str(builds[0])
        assert stale in str(run.store.records("lead2_alignment"))


@pytest.mark.fast
def test_corrected_vision_survives_spec_rewording(tmp_path):
    """A bulk spec restatement could undo the owner's explicit priority before the first B offer."""
    def provider(q):
        if expanding(q):
            return json.dumps(expansion())
        if q["kind"] == "LEAD2-ALIGN":
            answer = understanding(dict(reason="Save drafts", product_name="Desk", size="small",
                                        size_reason="Single view", story=[dict(ref="save", story="Save a draft")]))
            if q["facts"].get("Earlier replies"):
                answer.update(story=[], story_edits=[dict(ref="s1", priority="Nice")])
        elif q["kind"] == "REVIEW":
            answer = dict(reason="Read the draft", findings="Ready")
        else:
            answer = dict(reason="Drafts", story=[dict(ref="s1", story="Save a draft", core_job=True,
                          core_job_why="Common", nice=False, nice_why="")])
        return json.dumps(answer)

    with closing(Run(tmp_path / "editor", tmp_path / "work", "Save drafts", {}, provider, None)) as run:
        assert run.step() == "A"
        _align3_reply(run, words="Saving can be nice to have.")
        assert run.step() == "A"
        assert "must → nice" in str(_align3_offer(run)["ask"]["changes"])
        _align3_reply(run, ("round", "confirm"))
        run.step()
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_offer(run)["ask"]["priorities"][0]["priority"] == "nice"
