"""C6/C8/C29. Exercise the real decision, pin and ordered plan with a noisy planner."""

import asyncio
import json
from contextlib import closing

import pytest

from shared.align_fixture import project_records
from seldon.lead2.pages.status_read import status
from seldon.lead2.store import SpecStore
from seldon.shared import frontdoor
from test_journey import (
    Run, _align3_idea, _align3_question, _align3_reply, _card_browser, expanding, expansion, understanding,
)
from test_journey_planfix1 import CORE, move


@pytest.mark.fast
def test_owner_keeps_control_from_long_review_to_ordered_plan(tmp_path, monkeypatch):
    """Short reviews miss replayed answers, shifting numbers and a last-minute ballot masking Lock.
    Follow the same owner's priority through actual dependency sorting, which a single wave cannot test.
    """
    product = tmp_path / "desk"
    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    app = frontdoor.server()
    dream = "Show history first. Can I print?"
    old = dict(id="print", source="brief", kind="question", quote="Can I print?", reason="Use the print view.", person="")
    step = dict(id="history", kind="step", quote="Show history first", reason="", person="")
    placement = dict(tile="tile-log", stories=["log"], feature="History", scope="in",
                     confidence="asked for", decision="", why="Requested first.")
    rounds = 0

    def call(name, **values):
        result = asyncio.run(app.call_tool(name, {"run": str(product), **values}))
        assert not result.is_error, result
        return result.structured_content

    def align(q):
        nonlocal rounds
        rounds += 1
        n = rounds
        assert "inspectProject" not in q["execution"]
        if n == 1:
            answer = understanding(dict(reason="Keep history", product_name="Shift desk", size="big",
                size_reason="Multiple roles", person=[dict(ref="lead", role="Shift lead")],
                story=[dict(ref="old", story="Temporary"), dict(ref="log", title="History", story="Read history")],
                named=[old, step], turn=[move("reflect", "Show history.", "history", "tile-log")],
                placements=[placement], questions=[_align3_question(1)]))
            answer["map"]["tiles"][0].update(id="tile-log", label="Read entries")
            return answer
        stale = [move("answer", "Old answer repeated.", "d1"), move("reflect", "Old tour.", "history", "s1")]
        if not expanding(q):
            return understanding(dict(reason="New details", product_name="Shift desk", size="big",
                size_reason="Several roles", retire=["s1"] if n == 2 else [],
                story=[dict(ref="desk", story="Open desk")] if n == 2 else [],
                named=[old, step], turn=stale, placements=[dict(placement, stories=["s1"])],
                questions=[_align3_question(n)]))
        ideas = project_records(q)["Alignment"].get("ideas", [])
        key = ideas[0]["id"] if ideas else "tile-log"
        names = [old, step, dict(old, id=f"stale-{n}")]
        if n == 7:
            names.append(dict(old, id="restore", quote="Can I restore?", reason="Restore a copy.",
                              source=project_records(q)["Handles"][project_records(q)["Alignment"]["replySource"]]))
        return dict(expansion(), reason=f"Check {key} with `tile-log` / s2.", topics=[CORE],
                    turn=[*stale, move("challenge", f"Risk {n}", "tile-log")], named=names,
                    lock_intent="stated" if n == 6 else "unchanged", ideas=[_align3_idea(f"change{n}")],
                    questions=[_align3_question(n)], concerns=[dict(question=f"q{n}", disposition="material",
                                                                  why="Protect the handoff.")])

    def planner(q):
        kind = q["kind"]
        if kind == "LEAD2-ALIGN":
            answer = align(q)
        elif kind == "LEAD2-STACK":
            assert all(row["material"] for row in project_records(q)["Alignment"]["openAtLock"])
            choice = _align3_question(1)
            choice.pop("id")
            answer = dict(reason="Keep s2 with tile-log", questions=[dict(choice, alternative="Save")])
        elif kind == "LEAD2-SPEC":
            assert len(project_records(q)["Alignment"]["openAtLock"]) == 4
            answer = dict(reason="Ordered prerequisites", owner_staged=True,
                build_order=[dict(outcome="Read history", stories=["s2"], after=["s4"]),
                             dict(outcome="Open desk", stories=["s3"]),
                             dict(outcome="Check entries", stories=["s4"], after=["s3"])],
                story_effort=[dict(story=k, low=i, high=i+1) for i, k in enumerate(["s2", "s3", "s4"], 1)],
                owner_first=[dict(story="s2", why="Entries must be checked.", start_now="Read a sample.")])
        elif kind == "REVIEW":
            answer = dict(reason="Review the result", findings="Ready.")
        else:
            return json.dumps(dict(required=[]))
        return json.dumps(dict(answer=answer))

    with closing(Run(product, tmp_path / "workers", dream, {"ownerCards": True}, planner, None)) as run:
        assert run.step() == "A"
        assert call("state", full_spec=True)["card"]["passage"][0] == ("Answer", old["reason"])
        for i, note in enumerate(["Keep it.", "Go on.", "Review now."], 1):
            picks = [(f"q{i}", "o1")]
            if i == 3:
                picks.append(("round", "confirm-note"))
            assert _align3_reply(run, *picks, words=note) == "ALIGN" and run.step() == "A"
            card = call("state", full_spec=True)["card"]
            assert all(label != "Answer" for label, _ in card["passage"])
            assert "Old tour" not in str(card["passage"])
        for note in ("Let's review.", "Then I'll lock.", "Can I restore?"):
            assert _align3_reply(run, ("round", "review"), words=note) == "ALIGN" and run.step() == "A"
            state = call("state", full_spec=True)
            card = state["card"]
            assert card["turn"]["stage"] == "lock" and not SpecStore(run.store).pins()
            assert any(o["id"] == "approve" for g in card["groups"] for o in g["options"])
            assert old["reason"] not in str(card["passage"])
            assert ("Instead", "Keep a copy.") in map(tuple, card["passage"])
            assert ("Cost", "One extra entry.") in map(tuple, card["passage"])
        assert card["passage"][0] == ("Answer", "Restore a copy.")
        assert [g["question"] for g in card["groups"] if g["id"].startswith("idea:")] == [
            "Shift desk · Review change4", "Shift desk · Review change5"]
        assert all(f"Review change{i}" in str(card["turn"]["later"]) for i in (6, 7))
        assert "Review change4 with Read entries / History" in str(card["passage"])
        _card_browser(tmp_path, state, call, r"""
  await card.locator(".exchange > .reply-actions .reply-actions button").waitFor();
  const exchange = card.locator(".exchange");
  assert.doesNotMatch(await exchange.innerText(), /Vision · Round|Your size ·/);
  assert.doesNotMatch(await exchange.innerText(), /Old tour|Old answer|print view|idea:r|tile-log|\bs2\b/);
  await card.locator(".full-plan > summary").press("Enter");
  await text("More").click();
  assert.match(await exchange.innerText(), /Round 7 · 4 open · 3 settled/);
  assert.match(await exchange.innerText(), /shift 1 close.*Save/);
  await text("Full history").click();
  assert.match(await exchange.innerText(), /Use the print view/);
  await text("Full history").click();
  await text("More").click();
  await text("Shift desk · Review change4").click();
  await button(/Add this idea/).first().click();
  await exchange.locator(":scope > .reply-actions .reply-actions button").waitFor();
  await button(/Add this idea/).first().click();
  await exchange.locator("#reply button").filter({hasText:/change4/}).click();
  await card.getByText(/Submitted · waiting/).waitFor();
""")
        run.user = lambda item: frontdoor.delivery(product, item)
        assert run.step() == "L2-STACK"
        spec = SpecStore(run.store)
        pinned = spec.snapshot(spec.pins()["A"]).graph
        assert {r["story"] for r in pinned.nodes.values() if r["kind"] == "story"} == {
            "Read history", "Open desk", "Let a lead review change4 in the queue."}
        assert not any(r["kind"] == "design" for r in pinned.nodes.values())
        assert run.step() == "L2-STACK"
        stack = call("state", full_spec=True)
        for group in stack["card"]["groups"]:
            for option in group["options"]:
                option["recommended"] = True  # A noisy host marks every label, including Other.
        _card_browser(tmp_path, stack, call, """
  await button("Send answers").waitFor();
  for (const field of await card.locator("fieldset").all()) {
    assert.equal((await field.textContent()).split("Recommended").length, 2);
    assert.doesNotMatch(await field.locator("label.choice").last().textContent(), /Recommended/);
  }
""")
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        state = call("state", full_spec=True)
        timeline = status(run.store)["views"][card["request"]]
        assert "Review change4 with Read entries / History" in str(timeline["passage"])
        view = state["living"]["planMap"]
        [ref] = view["tiles"][0]["stories"]
        assert view["stories"][ref]["label"] == "History" and view["stories"][ref]["wave"] == 3
        _card_browser(tmp_path, state, call, """
  await card.locator(".actions button").first().waitFor();
  await card.locator(".full-plan > summary").press("Enter");
  await text("Estimated total effort · 6–9 person-hours").waitFor();
  await text("First · Open desk").waitFor();
  await text("Wave 2 · Check entries · 3–4 person-hours").waitFor();
  await text("You asked for History first · Wave 3 because Entries must be checked. Start now · Read a sample.").waitFor();
""")
