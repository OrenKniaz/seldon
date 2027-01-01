"""Planning recovery through the real controller, owner replies and saved offers."""

import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from shared.align_fixture import project_records
from seldon.lead2.pages.status_read import status
from seldon.lead2.planning import planner_check
from seldon.lead2.store import SpecStore
from seldon.shared import card_run, cli, desktop, frontdoor, gitwork, owner_card_views, owner_cards
from seldon.shared.providers import Provider
from test_journey import (
    Run, _align3_enter_expand, _align3_idea, _align3_offer, _align3_reply, expanding, expansion, understanding,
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


def test_planner_can_check_a_draft_from_the_call_directory(tmp_path):
    """Run the command the agent actually gets, outside the Seldon source tree."""
    transport = Provider(tmp_path / "provider calls", {
        "copilotCommand": [sys.executable],
        "providers": {"planner": dict(provider="copilot", model="fusion", timeout=30)},
    })
    shell = ([shutil.which("pwsh") or shutil.which("powershell"), "-NoProfile", "-Command"]
             if os.name == "nt" else ["/bin/sh", "-c"])
    env = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"}

    def planner(question):
        folder, invocation = transport.prepare(question)
        prompt = (folder / "prompt.txt").read_text(encoding="utf-8")
        command = re.search(r"run (.+?) DRAFT_FILE", prompt)[1]

        def check(answer):
            (folder / "draft.json").write_text(json.dumps(dict(answer=answer)), encoding="utf-8")
            return subprocess.run([*shell, command + " draft.json"], cwd=invocation["cwd"], env=env,
                                  capture_output=True, text=True, timeout=20)

        valid = check(draft())
        assert valid.returncode == 0, f"The planner cannot check a valid draft: {valid.stderr}"
        invalid = check(dict(draft(), merge_people=[dict(source="unknown-a", target="unknown-b")]))
        assert invalid.returncode != 0 and "people" in invalid.stdout
        return json.dumps(dict(answer=draft()))

    with closing(Run(tmp_path / "product", tmp_path / "workers", "Save a choice", {}, planner, None)) as run:
        assert run.step() == "A"


def test_resume_from_rejected_answers(tmp_path):
    """Broken JSON must not consume any of the subsequent review's real decision attempts."""
    project = tmp_path / "product"
    valid = json.dumps({"answer": draft()})
    # The malformed replies span two pauses before the final correction succeeds.
    raw = iter([valid + valid] * 7 + ["```json\n" + valid + "}]\n```"])
    checks = []

    def planner(question):
        reply = next(raw)
        path = tmp_path / "draft.json"
        path.write_text(reply, encoding="utf-8")
        question_path = tmp_path / "question.json"
        question_path.write_text(json.dumps(question), encoding="utf-8")
        checks.append(planner_check.main(path, question_path))
        return reply

    setup = {"providers": {"planner": {"provider": "copilot"}}}
    with closing(Run(project, tmp_path / "scratch", "Save a choice", setup, planner, None)) as run:
        run.run()
        assert frontdoor.state(project)["status"] == "PAUSED" and len(checks) == 3
    with closing(Run.reopen(project, planner, None)) as run:
        run.run()
        assert frontdoor.state(project)["status"] == "PAUSED" and len(checks) == 6
    with closing(Run.reopen(project, planner, None)) as run:
        run.run()
        current = frontdoor.state(project)
        assert checks == [1] * 7 + [0]
        assert current["status"] == "WAITING" and current["waitingFor"]["gate"] == "A"
        assert not current["reason"] and status(run.store)["frames"][-1]["activity"] != "Paused"
        assert "paused" not in card_run.glance(run.store, str(project), _align3_offer(run), [])["now"].lower()

    def review(q):
        if q["kind"] == "LEAD2-ALIGN":
            # Reopen a run with a saved offer and no reusable session receipt.
            history = [entry for _, entry in q["facts"]["Saved conversation in order"]]
            assert history[0]["owner"] == "Save a choice"
            assert history[-3]["planner"]["product_name"] == "Choices"
            assert history[-2]["card"] == "A" and history[-1]["choices"][0]["optionId"] == "confirm"
            assert "Save a choice" in q["facts"]["Current plan"]["Current proposal"]
            return json.dumps(expansion())
        if q["kind"] == "LEAD2-SPEC":
            return json.dumps(plan())
        return json.dumps(dict(reason="Review saving", findings="Conflict",
                               finding_id="overwrite", unresolved_issue="Two people can overwrite each other."))

    with closing(Run.reopen(project, review, None)) as run:
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN" and run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        for _ in range(3):
            assert not run.store.cursor().decision
            run.step()
        assert run.step() == "B"
        assert "overwrite each other" in _align3_offer(run)["ask"]["proposal"]
        assert not run.store.cursor().B


def test_planner_repairs_only_the_unresolved_link(tmp_path):
    """A bad patch address must retain the draft and its precise error across reopen."""
    project = tmp_path / "product"

    def planner(question):
        if "Draft links" in question["facts"]:
            return json.dumps(dict(changes=[dict(field="link", id="wrong", value=None)], correction_note=""))
        answer = draft()
        answer["link"].insert(0, dict(source="brief", targets=["missing"]))
        return json.dumps(answer)

    with closing(Run(project, tmp_path / "scratch", "Save a choice", {}, planner, None)) as run:
        paused = run.run()
        assert paused.state == "ALIGN" and paused.failure and not paused.decision
        assert not any(n["kind"] == "story" for n in SpecStore(run.store).snapshot().graph.nodes.values())

    def resume(question):
        assert "wrong" in question["prompt"] and "missing" in question["prompt"]
        links = question["facts"]["Draft links"]
        bad, = [key for key, row in links.items() if "missing" in row["targets"]]
        return json.dumps(dict(changes=[dict(field="link", id=bad, value=None)], correction_note=""))

    with closing(Run.reopen(project, resume, None)) as run:
        assert run.step() == "A" and _align3_offer(run)["gate"] == "A"
        graph = SpecStore(run.store).snapshot().graph
        assert len(graph.links) == 1
        assert [node["story"] for node in graph.nodes.values() if node["kind"] == "story"] == ["Save a choice"]


def test_unresolved_review_survives_renaming_and_reopen(tmp_path):
    """A stable-ID repeat fixture misses a blank first ID and churn during focus."""
    project = tmp_path / "product"
    blocker = "The saved choice could disappear"
    names = iter(["", "second", "third"])
    wish = "Make the type bigger."
    condition = "Only if the type fits."
    preview = "Show me navy larger before I decide."
    story = "See the saved choice on a small map."
    direction = "Keep the rest of the experience simple."
    open_condition = "Sharing is fine for me if it costs nothing extra."

    def planner(question):
        kind, facts = question["kind"], project_records(question)
        if kind == "LEAD2-PLAN-DIRECTION":
            note = facts["Owner's words"]
            return json.dumps(dict(option="clarify" if note == condition else "redraw",
                                   reason="What type size should fit?" if note == condition else "Show the requested change."))
        if kind == "LEAD2-ALIGN":
            if not expanding(question):
                return json.dumps(draft())
            ideas = facts["Alignment"].get("ideas", [])
            if ideas:
                key, rejected, passed, _ = (row["id"] for row in ideas)
                return json.dumps(dict(expansion(), ideas=[_align3_idea("map", revises=key, story=story),
                                       _align3_idea("reminders", revises=passed)],
                                       selections=[dict(group=ref, option="accept", text="")
                                                   for ref in (key, rejected, passed)]))
            return json.dumps(dict(expansion(), ideas=[_align3_idea(key)
                                                       for key in ("map", "printing", "reminders", "sharing")]))
        if kind == "LEAD2-SPEC":
            assert open_condition in facts["Current proposal"]
            shown = {row["id"] for row in facts.get("Mockups shown, to redraw with the owner's reply", [])}
            choose = facts.get("She asked you to choose the look")
            if choose and "green" not in shown:
                return json.dumps(dict(reason="Pick"))  # No usable selection.
            note = facts.get("Owner's look reply")
            size = {wish: "24px", preview: "20px"}.get(note, "14px")
            answer = dict(plan(), build_order=[dict(outcome="Save", stories=["s1", "s2", "s3"])],
                          screens=[dict(id="main", stories=["s1", "s2", "s3"],
                html="<main><h1>Save your choice</h1><button>Save</button></main>")],
                mockups=[dict(id=key, label=key, means="Clear choice", css=f"body{{font-size:{size}}}")
                         for key in ("navy", "black")])
            if note:
                answer["pick"] = dict(id="navy" if note == wish else "", reason="Larger type" if note == wish else "")
                answer["reason"] = "Check that the type fits" if note == condition else "Larger type"
            if facts.get("Selected option") == "redraw":
                answer["mockups"] = [dict(row, id=key, label=key)
                                     for row, key in zip(answer["mockups"], ("green", "cream"))]
                answer["pick"] = dict(id="green", reason="Clear choice")
            if choose:
                answer["pick"] = dict(id="navy", reason="Clear choice")
            return json.dumps(answer)
        if kind == "LEAD2-REQUIRED-PROOF":
            return json.dumps(dict(required=[]))
        assert kind == "REVIEW"
        name = next(names)
        return json.dumps(dict(reason="Check again", findings="Unresolved", finding_id=name,
                               unresolved_issue=blocker,
                               same_as_previous=False))

    with closing(Run(project, tmp_path / "scratch", "Save a choice", {}, planner, None)) as run:
        _align3_enter_expand(run)
        request = run.store.cursor().decision
        card = owner_card_views.offer(run.store, "product", request, _align3_offer(run))
        idea, rejected, passed, conditional = (g["id"] for g in card["groups"] if g["id"].startswith("idea:"))
        _, submitted = owner_cards.submit(run.store, request, direction, "idea-choices", [
            dict(groupId=idea, optionId="accept", text="Yes, plus a map"),
            dict(groupId=rejected, optionId="reject"), dict(groupId=passed, optionId="pass"),
            dict(groupId=conditional, optionId="accept", text=open_condition)], None, ValueError)
        assert submitted
        run.user = lambda item: frontdoor.delivery(project, item)
        assert run.step() == "ALIGN"
        run.step()
        assert _align3_offer(run)["subject"]["alignStage"] == "lock"
        ideas = {row["id"]: row["status"] for row in status(run.store)["understanding"]["ideas"]}
        assert ideas == {idea: "accepted", rejected: "rejected", passed: "passed", conditional: "editing"}
        assert not {idea, rejected, passed} & {g["id"] for g in _align3_offer(run)["ask"]["groups"]}
        assert not SpecStore(run.store).pins()
        [accept] = [o for g in _align3_offer(run)["ask"]["groups"] if g["id"] == conditional
                    for o in g["options"] if o["id"] == "accept"]
        assert open_condition in accept["means"]
        _align3_reply(run, (conditional, "accept"), ("round", "approve"))
        spec = SpecStore(run.store)
        agreed = [n for n in spec.snapshot(spec.pins()["A"]).graph.nodes.values() if n["kind"] == "story"]
        assert story in {n["story"] for n in agreed}
        assert any("Let a lead review sharing in the queue." in n["story"] and open_condition in n["story"]
                   for n in agreed)
        run.step()
        _align3_reply(run, ("mockup", "choose"))
        run.step()
        assert run.store.cursor().decision and _align3_offer(run)["gate"] == "Mockups"
        assert not run.store.records("lead2_approved_mock")
        _align3_reply(run, ("mockup", "redraw"))
        run.step()
        assert _align3_offer(run)["gate"] == "Mockups" and not run.store.records("lead2_approved_mock")
        assert set(_align3_offer(run)["subject"]["mock_files"]) == {"green", "cream"}
        _align3_reply(run, ("mockup", "choose"))
        run.step()
        assert _align3_offer(run)["gate"] == "Mockups" and not run.store.records("lead2_approved_mock")
        request = run.store.cursor().decision
        cli.cli_answer(str(project), "1A + " + condition, request)
        run.user = lambda item: frontdoor.delivery(project, item)
        before = _align3_offer(run)["subject"]["mock_files"]
        run.step()
        assert run.store.cursor().decision == request and run.store.cursor().failure
        assert _align3_offer(run)["subject"]["mock_files"] == before
        assert not run.store.records("lead2_approved_mock")
        frontdoor.relay_answer(str(project), run.store.cursor().decision, preview, "preview")
        run.step()
        run.step()
        assert _align3_offer(run)["gate"] == "Mockups" and not run.store.records("lead2_approved_mock")
        assert "font-size:20px" in owner_cards.mock(run.store, _align3_offer(run), "navy")
        stale, _ = owner_cards.submit(run.store, request, None, "stale", [
            dict(groupId="mockup", optionId="green")], None, ValueError)
        assert stale["status"] == "stale"
        request = run.store.cursor().decision
        card = owner_card_views.offer(run.store, "product", request, _align3_offer(run))
        [group] = card["groups"]
        selected = next(option["id"] for option in group["options"] if option["id"] == "navy")
        _, submitted = owner_cards.submit(run.store, card["request"], None, "wish", [
            dict(groupId=group["id"], optionId=selected, text=wish)], None, ValueError)
        assert submitted
        run.step()
        assert not run.store.records("lead2_approved_mock")
        saved = cli.cli_answer(str(project), "Keep the choice accessible.", None)
        assert saved["saved"]
    with closing(Run.reopen(project, planner, None)) as run:
        assert run.step() == "L2-REVIEW"
        assert b"font-size:24px" in (tmp_path / "scratch" / desktop.MOCK).read_bytes()
        approved = [n for n in SpecStore(run.store).snapshot().graph.nodes.values() if n["kind"] == "design"]
        assert any(wish in n["words"] for n in approved)
        assert len(run.store.records("lead2_approved_mock")) == 1
        assert run.store.read(saved["note"])["words"] == "Keep the choice accessible."
        for _ in range(2):
            assert not run.store.cursor().decision
            assert run.step() == "L2-REVIEW"
        assert run.step() == "B"
        assert not SpecStore(run.store).pins().get("B")
    with closing(Run.reopen(project, planner, None)) as run:
        run.run()
        offer = _align3_offer(run)
        assert offer["gate"] == "B" and not run.store.cursor().B
        assert offer["ask"]["proposal"].count(blocker) == 1


@pytest.mark.parametrize("look_words, selected", [
    ("Your recommendation is fine.", "navy"),
    ("I'd prefer the black design.", "black"),
])
def test_spoken_recommendations_choose_the_displayed_plan_and_look(tmp_path, look_words, selected):
    project = tmp_path / "choice"
    stack_words, plan_words = "The proposed stack sounds good.", "I'm happy with the plan as presented."
    review_words = "Let us use your recommended answers."

    def provider(q):
        kind, facts = q["kind"], project_records(q)
        if kind == "LEAD2-ALIGN":
            return json.dumps(expansion() if expanding(q) else dict(draft(), size="medium"))
        if kind == "LEAD2-STACK":
            return json.dumps(dict(reason="Local tools", stack=[
                dict(ref="storage", decision="Local files", reason="Offline", words="Keep records locally")]))
        if kind == "LEAD2-SPEC":
            assert "Mockups shown, to redraw with the owner's reply" not in facts
            return json.dumps(dict(plan(), screens=[dict(id="main", stories=["s1"],
                html="<main><h1>Save a choice</h1><button>Save</button></main>")],
                mockups=[dict(id=key, label=key, means="One clear action", css=f"body{{color:{key}}}")
                         for key in ("navy", "black")]))
        if kind == "LEAD2-PLAN-DIRECTION":
            assert facts["Owner's words"] == {"Stack": stack_words, "Mockups": look_words, "B": plan_words,
                                               "Review choices": review_words}[facts["Gate"]]
            if facts["Gate"] == "Mockups":
                assert facts["Recommendation"] == "navy"
            return json.dumps(dict(option={"Mockups": selected, "Review choices": "recommend"}.get(facts["Gate"], "approve"),
                                   reason="Present assent to the offered choice."))
        if kind == "LEAD2-REQUIRED-PROOF":
            return json.dumps(dict(required=[]))
        assert kind == "REVIEW"
        return json.dumps(dict(reason="Plan reviewed", findings="Choose how the result is kept.",
            questions=[dict(id="save", question="Where should it be saved?", recommended_id="local",
                            recommended="Local", recommended_means="Save on this device",
                            alternative_id="remote", alternative="Remote", alternative_means="Save online")],
            option_promise=[dict(question_id="save", option_id="local", ref="result", action="Reopen",
                                 result="The saved result is local", not_met_if="The result requires a network")]))

    def speak(run, words, next_state):
        request = run.store.cursor().decision
        reply_id = f"spoken-{request}"
        receipt, submitted = owner_cards.submit(run.store, request, words, reply_id, None, None, ValueError)
        assert submitted
        run.user = lambda item: owner_cards.deliver(run.store, item)
        assert run.step() == next_state
        receipt, repeated = owner_cards.submit(run.store, request, words, reply_id, None, None, ValueError)
        assert not repeated and receipt["status"] == "recorded"
        raw = run.store.read(receipt["userWords"])
        assert raw["verbatim"] == words and raw["replyId"] == reply_id
        assert run.store.read(raw["directionAnswer"])["binding"]["request"] == request

    with closing(Run(project, tmp_path / "workers", "Save a choice", {}, provider, None)) as run:
        _align3_enter_expand(run)
        assert _align3_reply(run, ("round", "review")) == "A"
        assert _align3_reply(run, ("round", "approve")) == "L2-STACK"
        assert run.step() == "L2-STACK"
        speak(run, stack_words, "L2-SPEC")
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "Mockups"
        original = owner_cards.mock(run.store, offer, selected)
        speak(run, look_words, "L2-REVIEW")
        assert (tmp_path / "workers" / desktop.MOCK).read_text(encoding="utf-8").strip() == original
        [approved] = [row for _, _, row in run.store.records("lead2_approved_mock")]
        assert approved["label"] == selected
        assert run.step() == "L2-REVIEW"
        assert _align3_offer(run)["gate"] == "Review choices"
        speak(run, review_words, "B")
        assert any(node.get("result") == "The saved result is local"
                   for node in SpecStore(run.store).snapshot().graph.nodes.values())
        assert run.step() == "B"
        speak(run, plan_words, "L2-READY")
        assert SpecStore(run.store).pins()["B"]


def existing_journey(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    base = gitwork.init(project)
    source = "Preserve each saved choice.\n" * 6000
    # Build the tree directly so the excluded entries never need working files.
    files = {"PLAN.md": source.encode(), "src/view.js": b"show(saved)", "data/raw.bin": b"\xff\0" * 600000,
             "src/.env.local": b"excluded", "sealed/input": b"excluded"}
    base, = gitwork.import_commits(project, base, [[
        (name, "100644", gitwork.git(project, "hash-object", "-w", "--stdin", data=data))
        for name, data in files.items()]])
    gitwork.git(project, "update-ref", "HEAD", base)
    direction = "Keep both views and show the saved choice history."
    questions = []

    def planner(question):
        questions.append((question, project_records(question)))
        if question["kind"] == "LEAD2-EXISTING-PROJECT":
            return json.dumps(dict(macro_paths=["PLAN.md"], working=["Choices are stored."],
                                   in_progress=[], decisions=[]))
        if expanding(question):
            return json.dumps(expansion())
        if len(questions) == 2:
            return json.dumps(draft())
        update = dict(draft(), story=[], link=[],
                      story_edits=[dict(ref="log", story="Show choice history")],
                      placements=[dict(tile="history", stories=["log"], feature="History", scope="in",
                                       confidence="asked for", decision="", why=direction)])
        update["map"]["tiles"] = [dict(id="history", role="reader", moment="normal",
                                       label="Review choices", surface="main")]
        update["map"]["roles"] = [dict(id="reader", label="Reader")]
        update["person"] = [dict(ref="reader", role="Reader")]
        return json.dumps(update)

    with closing(Run(project, tmp_path / "scratch", "Save choices", {}, planner, None,
                     existing_candidate=base)) as run:
        run.step()
        assert run.step() == "A"
        # A correct candidate directory alone does not prove its cached index is current.
        index = Path(questions[-1][0]["execution"]["inspectProject"]) / f"tracked-{base}.json"
        index.chmod(0o600)
        index.write_text('{"obsolete.js": 0}', encoding="utf-8")
        (project / "PLAN.md").write_text("Newer unpinned content", encoding="utf-8")
        (project / "src").mkdir()
        (project / "src/view.js").write_text("show(newer)", encoding="utf-8")
        assert _align3_reply(run, words=direction) == "ALIGN"
        assert run.step() == "A"
        page = status(run.store)
        stories = page["stories"][page["frames"][-1]["revision"]]
        history, = [row for row in stories if row["label"] == "Show choice history"]
        assert history.get("surface") == "main", "The owner's new feature has no place in the app"
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
        assert run.step() == "A"
        assert _align3_offer(run)["gate"] == "A"
    return questions, source, direction, gitwork.git(project, "rev-parse", f"{base}:PLAN.md")


def test_ordinary_turns_keep_pinned_source_access(tmp_path):
    """The small fixture misses drift, excluded inputs and large files repeated for a short reply."""
    questions, source, direction, blob = existing_journey(tmp_path)
    assert direction in str(questions[-1][1]["conversation"])
    for question, records in questions[1:]:
        prompt = json.dumps(records)
        assert blob in prompt and "Choices are stored." in prompt
        assert source.strip().splitlines()[0] not in prompt
        directory = Path(question["execution"]["inspectProject"])
        plan = directory / "PLAN.md"
        assert json.dumps(str(plan)) in prompt and plan.read_bytes() == source.encode()
        assert (directory / "src/view.js").read_bytes() == b"show(saved)"
        assert "show(saved)" not in prompt
        for path in ("src/.env.local", "sealed/input"):
            assert path in prompt and not (directory / path).exists()
        index, = (file for file in directory.glob("*.json") if file.name in prompt)
        sizes = json.loads(index.read_text(encoding="utf-8"))
        assert set(sizes) == set(records["Project inspection"]["Current tracked paths"])
        assert "obsolete.js" not in sizes
        assert sizes["data/raw.bin"] == (directory / "data/raw.bin").stat().st_size == 1200000
