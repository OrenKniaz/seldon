"""Planning recovery through the real controller, owner replies and saved offers."""

import json
from contextlib import closing
from pathlib import Path

import pytest

from seldon.lead2.pages.status_read import status
from seldon.lead2.planning import planner_check
from seldon.lead2.store import SpecStore
from seldon.shared import card_run, desktop, frontdoor, gitwork
from seldon.shared.providers import render_question
from test_journey import (
    Run, _align3_enter_expand, _align3_offer, _align3_reply, expanding, expansion, understanding,
)

pytestmark = pytest.mark.fast


def draft():
    return understanding(dict(reason="Make a choice", product_name="Choices", size="small",
                              size_reason="One view", story=[dict(ref="item", story="Save a choice")],
                              link=[dict(source="brief", targets=["item"])]))


def plan():
    return dict(reason="Deliver the choice", build_order=[dict(outcome="Save", stories=["s1"])])


def enter_spec(run):
    _align3_enter_expand(run)
    assert _align3_reply(run, ("round", "review")) == "A"
    assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"


@pytest.mark.parametrize("provider,failures", [("codex", 1), ("copilot", 3)])
def test_resume_from_rejected_answers(tmp_path, provider, failures):
    """A second answer is ambiguous. Resuming must clear its fault even before the first usable plan."""
    project = tmp_path / "product"
    valid = json.dumps({"answer": draft()})
    raw = iter([valid + valid] * failures + ["```json\n" + valid + "}]\n```"])
    checks = []

    def planner(question):
        reply = next(raw)
        path = tmp_path / "draft.json"
        path.write_text(reply, encoding="utf-8")
        question_path = tmp_path / "question.json"
        question_path.write_text(json.dumps(question), encoding="utf-8")
        checks.append(planner_check.main(path, question_path))
        return reply

    setup = {"providers": {"planner": {"provider": provider}}}
    with closing(Run(project, tmp_path / "scratch", "Save a choice", setup, planner, None)) as run:
        run.run()
        assert checks == [1] and frontdoor.state(project)["status"] == "PAUSED"
    for _ in range(1, failures):
        with closing(Run.reopen(project, planner, None)) as run:
            run.run()
    if failures > 1:
        with closing(Run.reopen(project, planner, None)) as run:
            assert _align3_offer(run)["gate"] == "Repeated work"
            request = run.store.cursor().decision
            run.user = lambda _: dict(request=request, replyId=request,
                                      selections=[dict(groupId="round", optionId="report")])
            run.run()
            assert not run.store.cursor().B
    with closing(Run.reopen(project, planner, None)) as run:
        run.run()
        current = frontdoor.state(project)
        assert checks == [1] * failures + [0]
        assert current["status"] == "WAITING" and current["waitingFor"]["gate"] == "A"
        assert not current["reason"] and status(run.store)["frames"][-1]["activity"] != "Paused"
        assert "paused" not in card_run.glance(run.store, str(project), _align3_offer(run), [])["now"].lower()


@pytest.mark.parametrize("session", [None, "planner"])
def test_no_op_repair_preserves_the_draft(tmp_path, session):
    """The successful patch fixture misses an empty patch or a planner without thread support."""
    corrections = iter([[], [dict(field="link", id="link:2", value=None)]])

    class Planner:
        def invoke(self, question, started):
            if "changes" in question["schema"]["properties"]["answer"]["properties"]:
                assert "missing" in question["prompt"]
                answer = dict(changes=next(corrections), correction_note="")
            else:
                assert not run.store.records("consumption_failure"), "Regenerated the draft"
                answer = draft()
                answer["link"].append(dict(source="brief", targets=["missing"]))
            return json.dumps(dict(answer=answer)), session

    with closing(Run(tmp_path / "product", tmp_path / "scratch", "Save a choice", {}, Planner(), None)) as run:
        assert run.step() == "A" and _align3_offer(run)["gate"] == "A"
        graph = SpecStore(run.store).snapshot().graph
        assert [row["story"] for row in graph.nodes.values() if row["kind"] == "story"] == ["Save a choice"]
        assert len(graph.links) == 1
        checked = run.store.records("lead2_correction")
        assert checked and not checked[-1][2]["remaining"]


def test_owner_resumes_only_the_unresolved_link(tmp_path):
    """A cold repair needs the binding of a bad row, even when adjacent rows have the same source."""
    project = tmp_path / "product"

    def planner(question):
        if "changes" in question["schema"]["properties"]["answer"]["properties"]:
            return json.dumps(dict(changes=[], correction_note=""))
        answer = draft()
        answer["link"].insert(0, dict(source="brief", targets=["missing"]))
        return json.dumps(answer)

    with closing(Run(project, tmp_path / "scratch", "Save a choice", {}, planner, None)) as run:
        run.run()
        assert _align3_offer(run)["gate"] == "Repeated work"
        assert not any(n["kind"] == "story" for n in SpecStore(run.store).snapshot().graph.nodes.values())

    def resume(question):
        assert "changes" in question["schema"]["properties"]["answer"]["properties"]
        facts = question["facts"]
        assert "Drop the missing link" in render_question(question)[0]
        links = facts["Draft links"]
        bad, = [key for key, row in links.items() if "missing" in row["targets"]]
        return json.dumps(dict(changes=[dict(field="link", id=bad, value=None)], correction_note=""))

    with closing(Run.reopen(project, resume, None)) as run:
        _align3_reply(run, words="Drop the missing link")
        assert run.step() == "A" and _align3_offer(run)["gate"] == "A"
        assert len(SpecStore(run.store).snapshot().graph.links) == 1


@pytest.mark.parametrize("omit", [False, True])
def test_delegated_pick_returns_to_saved_looks(tmp_path, omit):
    """Screen repair does not cover an unavailable ID after a usable gallery."""
    def planner(question):
        if question["kind"] == "LEAD2-ALIGN":
            return json.dumps(expansion() if expanding(question) else draft())
        if question["facts"].get("She asked you to choose the look"):
            pick = {} if omit else dict(pick=dict(id="missing", reason="Easy to read"))
            return json.dumps(dict(reason="Pick", **pick))
        return json.dumps(dict(**plan(), screens=[dict(id="main", stories=["s1"],
            html="<main><h1>Save your choice</h1><button>Save</button></main>")],
            mockups=[dict(id=key, label=key, means="Clear choice", css=f"--ink:{key};")
                     for key in ("navy", "black")]))

    with closing(Run(tmp_path / "product", tmp_path / "scratch", "Save a choice", {}, planner, None)) as run:
        enter_spec(run)
        run.step()
        shown = _align3_offer(run)
        _align3_reply(run, ("mockup", "choose"))
        run.step()
        assert run.store.cursor().decision and _align3_offer(run)["gate"] == "Mockups"
        assert not run.store.records("lead2_approved_mock")
        assert _align3_reply(run, ("mockup", "navy")) == "L2-REVIEW"
        design = tmp_path / "scratch" / "design" / shown["subject"]["mock_files"]["navy"]
        assert (tmp_path / "scratch" / desktop.MOCK).read_bytes() == design.read_bytes()


@pytest.mark.parametrize("handle", ["", "issue"])
def test_unresolved_review_survives_renaming_and_reopen(tmp_path, handle):
    """A stable-ID repeat fixture misses a blank first ID and churn during focus."""
    project = tmp_path / "product"
    direction = "Keep the existing choice"
    blocker = "The saved choice could disappear"
    names = iter([handle, "second", "third"] if not handle else [handle, "next", "second", "third"])

    def planner(question):
        kind, facts = question["kind"], question["facts"]
        if kind == "LEAD2-ALIGN":
            return json.dumps(expansion() if expanding(question) else draft())
        if kind == "LEAD2-SPEC":
            return json.dumps(plan())
        if kind == "LEAD2-REQUIRED-PROOF":
            return json.dumps(dict(required=[]))
        assert kind == "REVIEW"
        if facts.get("Owner direction") == direction:
            return json.dumps(dict(reason="Confirmed", findings="The choice remains",
                                   verified=[facts["Previous finding ID"]]))
        name = next(names)
        if name == "next":
            return json.dumps(dict(reason="A separate gap", findings="The earlier concern is settled",
                                   verified=[handle], finding_id=name, unresolved_issue=blocker))
        return json.dumps(dict(reason="Check again", findings="Unresolved", finding_id=name,
                               unresolved_issue="Display is missing" if name == "issue" else blocker,
                               same_as_previous=False))

    with closing(Run(project, tmp_path / "scratch", "Save a choice", {}, planner, None)) as run:
        enter_spec(run)
        assert run.step() == "L2-REVIEW"
        if handle:
            assert run.step() == "L2-REVIEW"
        for _ in range(3):
            assert not run.store.cursor().decision
            assert run.step() == "L2-REVIEW"
        assert run.store.cursor().decision
        offer = _align3_offer(run)
        assert offer["gate"] == "Repeated work" and blocker in offer["ask"]["proposal"]
        assert not SpecStore(run.store).pins().get("B")
    with closing(Run.reopen(project, planner, None)) as run:
        _align3_reply(run, words=direction)
        run.run()
        assert _align3_offer(run)["gate"] == "B" and not run.store.cursor().B


def existing_journey(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    base = gitwork.init(project)
    source = "Preserve each saved choice.\n" * 6000
    (project / "PLAN.md").write_bytes(source.encode())
    gitwork.git(project, "add", "PLAN.md")
    base = gitwork.commit(project, gitwork.git(project, "write-tree"), base)
    gitwork.git(project, "update-ref", "HEAD", base)
    direction = "Keep both views"
    questions = []

    def planner(question):
        questions.append(question)
        if question["kind"] == "LEAD2-EXISTING-PROJECT":
            return json.dumps(dict(macro_paths=["PLAN.md"], working=["Choices are stored."],
                                   in_progress=[], decisions=[]))
        if expanding(question):
            return json.dumps(expansion())
        return json.dumps(draft() if len(questions) == 2 else dict(draft(), story=[], link=[]))

    with closing(Run(project, tmp_path / "scratch", "Save choices", {}, planner, None,
                     existing_candidate=base)) as run:
        run.step()
        assert run.step() == "A"
        (project / "PLAN.md").write_text("Newer unpinned content", encoding="utf-8")
        assert _align3_reply(run, words=direction) == "ALIGN"
        _align3_enter_expand(run)
        assert _align3_offer(run)["gate"] == "A"
    return questions, source, direction, gitwork.git(project, "rev-parse", f"{base}:PLAN.md")


def test_ordinary_turns_keep_pinned_source_access(tmp_path):
    """The small-project fixture cannot expose a large unchanged source sent to interpret a short reply."""
    questions, source, direction, blob = existing_journey(tmp_path)
    assert source.strip().splitlines()[0] in render_question(questions[1])[0]
    for question in questions[2:]:
        prompt = render_question(question)[0]
        assert direction in prompt and blob in prompt and "Choices are stored." in prompt
        assert source.strip().splitlines()[0] not in prompt
        directory = Path(question["execution"]["inspectProject"])
        assert any(json.dumps(str(file)) in prompt and file.read_bytes() == source.encode()
                   for file in directory.iterdir())
