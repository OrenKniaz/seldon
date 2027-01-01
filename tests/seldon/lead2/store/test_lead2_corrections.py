"""C8/C10. Follow owner corrections from the displayed plan to a reopened build."""

import asyncio
import json
from contextlib import closing

import pytest

from shared.align_fixture import project_records
from seldon.lead2.store import SpecStore
from seldon.shared import frontdoor, owner_card_views
from test_journey import Run, _align3_enter_expand, _align3_offer, _align3_reply, expanding, expansion, understanding, met


@pytest.mark.fast
@pytest.mark.parametrize("route", ["note", "B", "explanation", "empty", "override", "keep"])
def test_same_saved_priority_and_card_across_consent(tmp_path, monkeypatch, route):
    """B picks alone miss notes, false receipts on prose-only edits, and stale assignments after approval."""
    product = tmp_path / "desk"
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    request = "Make Preview a must in Wave 1." if route == "override" else "Make Preview a must."
    second = "Move Preview to the first wave."
    stale = "Require a remote account for every draft."
    builds = []
    keep = "Keep the current scope, also make the labels larger."
    wishes = []

    def provider(q):
        kind, facts = q["kind"], project_records(q)
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Edit a draft", product_name="Desk", size="small", size_reason="One editor",
                settled=[stale]))
        elif kind == "REVIEW":
            if "Exact instructions" in facts:
                answer = dict(disposition="directed" if route == "note" or wishes else "ask", findings=[],
                              reason="Make Preview a must in Wave 1" if route == "note" else "The priority remains open.",
                              condition_promises=[])
            else:
                answer = dict(reason="Reviewed", findings="Ready")
            if route == "override" and "Owner notes" in facts:
                # The review can supersede a saved correction before the next card.
                move, remote = facts["Owner notes"]
                preview = facts["Proposed build order"][0]["stories"][-1]
                answer["story_edits"] = [dict(request=move, ref=preview, priority="should", wave=2),
                                          dict(request=remote, ref=preview, defer="No remote account available")]
        elif kind == "LEAD2-PLAN-DIRECTION":
            assert facts["Owner's words"] == request
            answer = dict(option="revise", reason="Change a priority.")
        elif kind == "LEAD2-SCOPE-DIRECTION":
            assert facts["Owner's words"] == keep
            answer = dict(option="keep-with-wish", reason="Keep the priority and improve legibility.")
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
            if keep in notes:
                wishes.append(notes[keep])
                return json.dumps(dict(reason="Larger labels", build_action="build", story=[
                    dict(ref="labels", title="Larger labels", story="Larger labels", core_job=True,
                         core_job_why="Requested", nice=False, nice_why="")],
                    link=[dict(source="brief", targets=["labels"])],
                    build_order=[dict(facts["Proposed build order"][0], number=1,
                                      stories=[*facts["Proposed build order"][0]["stories"], "labels"]),
                                 dict(facts["Proposed build order"][1], number=2)]))
            key = notes.get(request) or facts.get("Owner answer ID")
            answer = dict(reason="Applied everything", inbox_effects={key: "Applied everything"},
                          story_edits=[dict(request=key, ref=preview, priority="must")])
            if route == "empty":
                answer["story_edits"] = []
            if route == "override":
                answer["story_edits"][0]["wave"] = 1
            if route == "explanation":
                answer.update(story_edits=[], story=[dict(ref=preview, story="Preview is essential", title="Preview")])
            if second in notes:
                answer["story_edits"].append(dict(request=notes[second], ref=preview, wave=1))
                first, remaining = facts["Proposed build order"]
                answer["build_order"] = [dict(first, number=1, stories=[*first["stories"], preview]),
                                         dict(remaining, number=2, stories=[])]
        return json.dumps(answer)

    def note(words, now=True):
        result = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(product), words=words, now=now)))
        assert result.structured_content["saved"]

    approve = ("round", "approve")
    with closing(Run(product, tmp_path / "work", "Write local drafts", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        ref = next(row["id"] for row in _align3_offer(run)["ask"]["priorities"] if row["story"] == "Preview")
        if route in {"B", "empty", "override"}:
            _align3_reply(run, words=request)
            if route != "empty":
                assert run.step() == "L2-REVIEW"
            if route == "override":
                note("Move Preview back to Wave 2 as should.", now=False)
                note("Enable remote preview.", now=False)
            assert run.step() == run.step() == "B"
        else:
            assert _align3_reply(run, ("delivery-1", "show"), approve) == "L2-READY"
            note(request)
            if route == "note":
                note(second)
            run.step()
            assert SpecStore(run.store).snapshot().graph.nodes[ref]["priority"] == "nice"
        if route in {"note", "explanation", "keep"}:
            run.step()
        if route == "note":
            assert not run.store.cursor().decision
            assert SpecStore(run.store).snapshot().graph.nodes[ref]["priority"] == "must"
            assert ref in run.store.read(run.store.cursor().leadPlan)["build_order"][0]["stories"]
        else:
            card = owner_card_views.offer(run.store, "desk", run.store.cursor().decision, _align3_offer(run))
            text = owner_card_views.short_description(owner_card_views.compact(card))
            if route == "keep":
                scope = run.store.cursor().decision
                _align3_reply(run, ("round", "revise"))
                assert run.store.cursor().decision == scope and "Describe" in run.store.cursor().failure
                assert not run.store.records("lead2_scope_declined")
                run.user = lambda item: dict(request=scope, replyId="keep-with-wish", words=keep,
                                            selections=[dict(groupId="round", optionId="keep")])
                run.step()
                assert len(run.store.records("lead2_scope_declined")) == 1
                run.step()
                run.step()
                graph = SpecStore(run.store).snapshot().graph
                assert graph.nodes[ref]["priority"] == "nice"
                assert any(row.get("story") == "Larger labels" for row in graph.nodes.values())
                assert len(wishes) == 1
                return
            if route == "explanation":
                details = card["changes"]["Your notes since the last card"]
                assert any(row["title"] == request and "Note recorded. No scope change shown" in row["summary"]
                           for row in details)
                return
            assert request in text and "Applied everything" not in text
            if route == "empty":
                assert "Note recorded. No scope change shown" in text and "nice → must" not in text
                return
            if route == "override":
                original = next(r["summary"] for r in card["changes"]["Your notes since the last card"]
                                if r["title"] == request)
                assert original.count("Superseded") == 2 and "must → should" in original and "Wave 1 → Wave 2" in original
                assert "Declined · No remote account available" in text
                return
            assert "In the plan. Preview is now a must and comes in part 2." in text
            detail = card["changes"]["Your notes since the last card"][0]["text"]
            assert "Applied" in detail and "nice → must" in detail and "Wave 2" in detail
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
            if project_records(q).get("Earlier replies"):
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
