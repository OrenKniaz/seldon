"""A demo answer settles the next delivery and brings a wish into its real builder input."""

import json
from contextlib import closing
from pathlib import Path

import pytest

from seldon.lead2.store import SpecStore
from seldon.lead2.pages.status_read import status
from seldon.shared import frontdoor, gitwork, owner_card_views
from seldon.shared.run import Run
from shared.align_fixture import expanding, expansion, met, project_records, understanding
from shared.w3_fixture import Walker


@pytest.mark.fast
@pytest.mark.parametrize("case", ["now", "after-check", "loss", "repair", "repair-part", "repair-merge", "repair-loss", "build-note", "replan", "refine", "demo-keep", "after-move", "approve-stay"])
def test_continue_with_owner_direction(tmp_path, monkeypatch, case):
    product = tmp_path / "notes"
    frontdoor.side(product).mkdir()
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    pages = case in {"now", "build-note"}
    if pages:
        monkeypatch.setenv("SELDON_SPEC_DOCS", "1")
    wishes = {"now": "Yes, start sharing. Also show a confirmation when a note is saved.",
              "after-check": "Continue once a saved note shows a confirmation.",
              "after-move": "Continue once a saved note shows a confirmation.",
              "loss": "Continue, also show a confirmation when a note is saved.",
              "repair": "Continue, also show a confirmation when a note is saved.",
              "repair-part": "Continue, also show a confirmation when a note is saved.",
              "repair-loss": "Continue, also show a confirmation when a note is saved.",
              "repair-merge": "Continue, also show a confirmation when a note is saved.",
              "build-note": "Show a confirmation when a note is saved.",
              "replan": "Continue, also show a confirmation when a note is saved.",
              "refine": "Continue, also show a confirmation when a note is saved.",
              "approve-stay": "Continue, also show a confirmation when a note is saved.",
              "demo-keep": "Continue, also show a confirmation when a note is saved."}
    words = wishes[case]
    inputs = []
    save, share, confirm = "Saved note survives", "Share the note", "Saving shows confirmation"
    reviewed = []
    bots, machine = "Automatic bot participants", "Target lab machine"
    remove = "Remove automatic bot participants and the target lab machine. Human sharing only."
    corrected = []
    stay = "Actually, stay here until I have seen confirmation."
    keep = "Keep the current scope, also make the labels larger."
    approve_stay = "Approve this change, but let me see it before starting the next delivery."
    labels = "Larger labels"
    wishes_seen = []
    inconsistent = []

    def answer(q):
        kind, facts = q["kind"], project_records(q)
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(q) else understanding(dict(
                reason="Save, then share notes", product_name="Notes", size="medium", size_reason="Two stages",
                in_scope=[save, share, *([bots, machine] if case == "replan" else [])],
                build_work=[f"Prepare {machine} and {bots}"] if case == "replan" else [],
                uses=["Save a note and then share it"]))
        if kind == "LEAD2-STACK":
            return dict(reason="Local text files", stack=[dict(ref="runtime", decision="Python CLI",
                        reason="Portable", words="Local files")])
        if kind == "LEAD2-SPEC":
            if "Release change" in facts or "Build in progress" in facts:
                if case == "replan" and not corrected:
                    old = {json.loads(line.split("] ", 1)[1])["result"]: line[1:].split("]")[0]
                           for line in facts["Current proposal"].splitlines() if line.startswith("[v")}
                    return dict(reason="Human sharing only", build_action="build", retire=[old[bots], old[machine]],
                                build_order=[dict(number=number, outcome=name, demo=name, stories=[ref])
                                             for number, name, ref in ((1, save, "s1"), (3, share, "s2"))],
                                access=[], build_work=[],
                                scope_changes=[dict(sentence="Human sharing only", refs=[old[bots], old[machine]])])
                if case == "demo-keep" and reviewed:
                    assert facts["Owner answer ID"]
                    wishes_seen.append(facts["Owner answer ID"])
                    return dict(reason=labels, build_action="build",
                                promise=[dict(ref="labels", action="Read", result=labels, not_met_if="Small")],
                                walk=[dict(ref="label-check", scenario=labels, interruption="Reopen")],
                                story_edits=[dict(ref="s1", acceptance=["labels"])],
                                link=[dict(source="labels", targets=["label-check"])],
                                scope_changes=[dict(sentence=labels, refs=["labels"])])
                if case == "refine" and reviewed:
                    # The first draft already contains the confirmation. Preserve that draft while restoring saving.
                    return dict(reason="Keep saving and show the confirmation", build_action="build",
                                scope_changes=[])
                if case in {"repair-part", "repair-merge"} and reviewed:
                    # The planner sends only the touch-up. The rest of its draft must survive.
                    ref = next(line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                               if line.startswith("[v") and json.loads(line.split("] ", 1)[1])["result"] == confirm)
                    return dict(reason="Check after closing", build_action="build",
                                walk=[dict(ref="closed", scenario=confirm, interruption="Close")],
                                link=[dict(source=ref, targets=["closed"])], scope_changes=[])
                draft = dict(reason="Show the saved confirmation", build_action="build",
                             promise=[dict(ref="confirmation", action="Save", result=confirm,
                                           not_met_if="No confirmation")],
                             walk=[dict(ref="check-confirmation", scenario=confirm, interruption="Reopen")],
                             story_edits=[dict(ref="s1", acceptance=["confirmation"])],
                             link=[dict(source="confirmation", targets=["check-confirmation"])],
                             scope_changes=[dict(sentence=confirm, refs=["confirmation"])])
                if case in {"loss", "repair-loss"} or case == "repair" and not reviewed:
                    old = next(line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                               if line.startswith("[v") and json.loads(line.split("] ", 1)[1])["result"] == save)
                    draft["retire"] = [old]
                if case == "repair-merge":
                    # The same outcome under a new name. Merging must not cost the rest of the draft.
                    old = next(line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                               if line.startswith("[v") and json.loads(line.split("] ", 1)[1])["result"] == save)
                    draft["retire"] = [old]
                    draft["replaces"] = [dict(source=old, targets=["kept"])]
                    draft["promise"].append(dict(ref="kept", action="Save and reopen", result=save, not_met_if="Missing"))
                    draft["walk"].append(dict(ref="kept-check", scenario=save, interruption="Restart"))
                    draft["story_edits"][0]["acceptance"].append("kept")
                    draft["link"].append(dict(source="kept", targets=["kept-check"]))
                if case == "after-move":
                    draft.update(story=[dict(ref="confirm-story", title=confirm, story=confirm, core_job=True,
                                            core_job_why="Owner requested", nice=False, nice_why="")],
                                 story_edits=[], build_order=[
                                     dict(number=0, outcome=confirm, demo=confirm, stories=["confirm-story"]),
                                     dict(number=1, outcome=save, demo=save, stories=["s1"]),
                                     dict(number=2, outcome=share, demo=share, stories=["s2"])],
                                 access=[], build_work=[])
                    draft["link"].extend([dict(source="brief", targets=["confirm-story"]),
                                          dict(source="confirm-story", targets=["confirmation"])])
                if case == "replan":
                    draft.update(build_order=[dict(number=3, outcome=share, stories=["s2"], demo=share)],
                                 access=[], build_work=[])
                return draft
            names = [save, share]
            plan = dict(reason="Deliver saving first, sharing second",
                        story=[dict(ref=f"task{i}", title=name, story=name, core_job=True,
                                    core_job_why="Owner requested", nice=False, nice_why="")
                               for i, name in enumerate(names)],
                        promise=[dict(ref=f"p{i}", action=name, result=name, not_met_if="Missing")
                                 for i, name in enumerate(names)],
                        walk=[dict(ref=f"w{i}", scenario=name, interruption="Reopen")
                              for i, name in enumerate(names)],
                        link=[dict(source="brief", targets=["task0", "task1"]),
                              *[dict(source=f"task{i}", targets=[f"p{i}"]) for i in range(2)],
                              *[dict(source=f"p{i}", targets=[f"w{i}"]) for i in range(2)]],
                        build_order=[dict(outcome=name, stories=[f"task{i}"], demo=name)
                                     for i, name in enumerate(names)])
            if case == "replan":
                plan["promise"].extend(dict(ref=ref, action="Share", result=value, not_met_if="Missing")
                                       for ref, value in (("bots", bots), ("machine", machine)))
                plan["link"].extend([dict(source="task1", targets=["bots", "machine"]),
                                     dict(source="bots", targets=["w1"]), dict(source="machine", targets=["w1"])])
                plan["build_order"][1].update(outcome=f"Share with {bots}", demo=f"Share with {bots}")
                plan["build_order"].insert(1, dict(outcome=machine, demo=machine, stories=[], access=["lab"]))
                plan["access"] = [dict(id="lab", need=machine, owner_line=machine, supplier="Owner",
                                       deferred=False, stand_in="Local", promises=["machine"])]
            return plan
        if kind == "LEAD2-WALK-DIRECTION":
            if case == "replan" and not corrected:
                return dict(option="change", only=[], holdOnly=[], continuation="", condition="")
            return dict(option="continue" if case == "build-note" else "change", only=[], holdOnly=[],
                        continuation="after-check" if case in {"after-check", "after-move"} else "now",
                        condition=confirm if case in {"after-check", "after-move", "now"} else "")
        if kind == "LEAD2-SCOPE-DIRECTION":
            if facts["Owner's words"] in {stay, approve_stay}:
                assert facts["Earlier continuation"]["continuation"] == "now"
                return dict(option="revise" if facts["Owner's words"] == stay else "approve",
                            reason="See the change before continuing", continuation="", condition="")
            return dict(option="keep-with-wish" if facts["Owner's words"] == keep else "keep",
                        reason="The owner declined the proposal.", continuation="now", condition="")
        if kind == "REVIEW":
            if "Exact instructions" not in facts:
                return dict(reason="Both deliveries covered", findings="Ready.")
            correction = bool(q["facts"].get("Exact corrections"))
            if correction:
                inconsistent.append(q["facts"]["Exact corrections"])
            else:
                reviewed.append(facts["Current proposal"])
            if case == "replan":
                plan = facts["Proposed plan"]
                assert len(plan["build_order"]) == 2 and not plan["access"]
                assert set(plan["required_proof"]) == set(facts["Promise IDs"])
                assert bots not in str(plan) and machine not in str(plan)
                if not correction:
                    corrected.append(plan)
            ids = [key for key, result in facts["Promise IDs"].items() if result == confirm]
            if case in {"refine", "demo-keep", "approve-stay"} and len(reviewed) == 1:
                return dict(disposition="ask", reason="Choose whether to add the confirmation.",
                            findings=[], condition_promises=[])
            if case == "loss":
                return dict(disposition="ask", reason="Saving would no longer retain the note.",
                            findings=[], condition_promises=[])
            if case in {"repair-part", "repair-merge"} and len(reviewed) == 1:
                return dict(disposition="repair", reason="Check it after closing",
                            findings=["Check the confirmation after closing"], condition_promises=[])
            if case == "repair-loss" or case == "repair" and len(reviewed) == 1:
                return dict(disposition="directed", reason="Ready",
                            findings=["lost saved-note persistence check"], condition_promises=[])
            return dict(disposition="directed", reason="Saving shows confirmation",
                        findings=["All unrelated commitments survive."] if case == "replan" and not correction else [],
                        condition_promises=ids if case in {"after-check", "after-move"} else [])
        if kind == "WORK":
            folder = Path(q["execution"]["cwd"])
            if pages:
                docs = "\n".join(p.read_text(encoding="utf-8") for p in (folder / "docs/design").rglob("*.md"))
                assert save in docs
                assert (confirm in docs) == bool(inputs), "The builder did not receive the agreed documents"
            if case == "build-note" and not inputs:
                frontdoor.save_note(product, words)
            if case == "replan" and corrected:
                current = [facts["Mission"], facts["Approved spec"], facts.get("Development work"),
                           facts.get("Access and local substitutes")]
                assert bots not in str(current) and machine not in str(current)
            inputs.append((facts["Mission"], list(facts["Remaining outcomes"].values()),
                           facts.get("Owner's change"), (folder / "confirmation.txt").exists()))
            for value, file in ((save, "save.txt"), (confirm, "confirmation.txt"), (share, "share.txt"), (labels, "labels.txt")):
                if value in facts["Remaining outcomes"].values():
                    (folder / file).write_text(value, encoding="utf-8")
            (folder / "TRY.md").write_text("Read the saved note and confirmation.", encoding="utf-8")
            return dict(outcome="done", outcomes=met(facts, "Read the saved files"),
                        launch_recipe="Read save.txt", summary="Save and share notes")
        assert kind == "LEAD2-W3"
        walker = Walker(q)
        if case == "replan" and corrected:
            current = walker.context["Approved plan"]
            assert bots not in str(current) and machine not in str(current)
        for ref, node in walker.nodes.items():
            value = node["scenario"]
            file = {save: "save.txt", confirm: "confirmation.txt", share: "share.txt", labels: "labels.txt"}[value]
            for phase in ("ordinary", "recovery"):
                if walker.evidence([ref], phase):
                    walker.record(file + phase, [ref], phase=phase,
                                  observed=(walker.product / file).read_text(encoding="utf-8"), expected=value)
        return walker.save() | dict(tryIt=dict(mainStory="worked", steps=[
                    dict(action="Read the saved result", evidenceIds=walker.evidence(list(walker.nodes)))]))

    class Provider:
        def invoke(self, question, started):
            return json.dumps(answer(question)), None

    def owner(item):
        if item["gate"] in ("A", "Stack", "B"):
            return dict(request=item["request"], replyId=item["request"], selections=[
                dict(groupId=g["id"], optionId="show" if g["id"].startswith("delivery-") else g["default"])
                for g in item["ask"]["groups"] if item["gate"] != "A" or g["id"] == "round"])
        return frontdoor.delivery(product, item)

    with closing(Run(product, tmp_path / "work", "Save notes then share them. Show both.",
                     {"ownerCards": True}, Provider(), owner)) as run:
        if pages:
            gitwork.git(product, "config", "user.name", "Notes Team")
            gitwork.git(product, "config", "user.email", "notes@example.test")
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        demo = end.decision
        assert run.store.read(demo)["gate"] == "Walk decision"
        spec = SpecStore(run.store)
        base, initial = spec.snapshot().revision, spec.pins()["B"]
        assert confirm not in {row["feature"]["label"] for row in status(run.store)["trace"][initial]}
        assert inputs[-1][0]["through"] == 1
    if case == "replan":
        assert machine in str(inputs[0][0]["future"]) and bots in str(inputs[0][0]["future"])
        frontdoor.relay_answer(product, demo, replyId="remove-obsolete", words=remove,
                              selections=[dict(groupId="round", optionId="change")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert not end.failure and run.store.read(end.decision)["gate"] == "Walk decision"
            assert not [row for _, _, row in run.store.records("decision_request") if row["gate"] == "scope"]
            demo = end.decision
            base = SpecStore(run.store).snapshot().revision
    frontdoor.relay_answer(product, demo, replyId="yes-with-wish",
                          words="Yes, go on." if case == "build-note" else words,
                          selections=[dict(groupId="round", optionId="continue")])
    with closing(Run.reopen(product, Provider(), owner)) as run:
        end = run.run()
        assert not end.failure, run.store.records("lead2_fault")
        scope_cards = [ref for ref, _, row in run.store.records("decision_request") if row["gate"] == "scope"]
        if case in {"loss", "repair-loss", "refine", "demo-keep", "approve-stay"}:
            assert scope_cards == [end.decision]
            assert SpecStore(run.store).snapshot().revision == base and len(inputs) == 1
            frontdoor.relay_answer(product, demo, replyId="stale", selections=[dict(groupId="round", optionId="continue")])
            assert run.store.cursor().decision == end.decision
            proposed = SpecStore(run.store).snapshot(run.store.read(end.decision)["subject"]["lead2_revision"])
            if case in {"loss", "repair-loss"}:
                assert not any(node.get("result") == save for node in proposed.graph.nodes.values())
            card = owner_card_views.offer(run.store, str(product), end.decision, run.store.read(end.decision),
                                          detail=False)
            group = card["groups"][0]
            assert group["recommended"] is None and group["options"][0]["id"] == "approve"
            if case == "repair-loss":
                assert len(reviewed) == len(inconsistent) == 4, "Three own repairs, then the owner sees what is wrong"
                assert "lost saved-note persistence check" in card["overview"] and "Ready" not in card["overview"]
                assert save in card["proposal"] and confirm in card["proposal"]
            declined = end.decision
        else:
            declined = None
        if not declined:
            assert not scope_cards
            assert end.state == "C" and inputs[-1][0]["through"] == (3 if case == "after-move" else 2)
            assert share in inputs[-1][1]
            if case in {"after-check", "after-move", "build-note"}:
                assert inputs[1][0]["through"] == (2 if case == "after-move" else 1) and confirm in inputs[1][1]
                assert inputs[-1][3], "The next delivery started before the wish was built"
                if case in {"after-check", "after-move"}:
                    point = run.store.read(run.store.read(end.checkin)["point"])
                    proof = run.store.read(run.store.read(point["walk"])["leanQA"])
                    checked = next(row for row in proof["required"].values() if row["label"] == confirm)
                    assert checked["status"] == "proven" and checked["receipt"]
            elif case == "replan":
                assert len(corrected) == 2 and corrected[0]["build_order"][0] == corrected[1]["build_order"][0]
                assert [row["number"] for row in corrected[-1]["build_order"]] == [1, 3]
                assert confirm in inputs[-1][1] and inputs[-1][2] == words
                assert not [row for _, _, row in run.store.records("decision_request")
                            if row["gate"] == "Enable verification"]
            else:
                assert inputs[1][0]["through"] == 2 and confirm in inputs[1][1] and inputs[1][2] == words
            if case in {"repair-part", "repair-merge"}:
                checks = [row for row in SpecStore(run.store).snapshot().graph.nodes.values() if row["kind"] == "walk"]
                assert {"Reopen", "Close"} <= {row["interruption"] for row in checks if row["scenario"] == confirm}
            if case == "repair":
                assert len(reviewed) == 2 and len(inconsistent) == 1
                assert "lost saved-note persistence check" in str(inconsistent)
                repair, = [row for _, _, row in run.store.records("lead2_scope_repair")]
                rejected = run.store.read(repair["candidate"])["revision"]
                assert not SpecStore(run.store).snapshot(rejected).accepted
            if case == "replan":
                assert len(inconsistent) == 2
            assert any(row["result"] == save for row in SpecStore(run.store).snapshot().graph.nodes.values()
                       if row["kind"] == "promise")
            revision = SpecStore(run.store).snapshot().revision
            page = status(run.store)
            assert page["frames"][-1]["revision"] == revision > initial
            if case == "replan":
                active = page["planWork"][page["frames"][-1]["plan"]]
                assert len(active) == 2 and machine not in str(active) and bots not in str(active)
                assert not frontdoor.state(product)["approvedSpec"]["accessNeeds"]
            assert {save, confirm, share} <= {row["feature"]["label"] for row in page["trace"][revision]}
            if pages:
                published = [row for _, _, row in run.store.records("lead2_project_pages")]
                assert [row["revision"] for row in published] == [initial, revision]
                docs = "\n".join(gitwork.git(product, "show", f"{end.candidate}:{p}")
                                 for p in published[-1]["blobs"])
                assert confirm in docs and save in docs
    if case in {"refine", "demo-keep"}:
        frontdoor.relay_answer(product, declined, replyId="empty-refine",
                              selections=[dict(groupId="round", optionId="revise")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert end.decision == declined and "Describe" in end.failure
            assert not run.store.records("lead2_scope_declined")
        frontdoor.relay_answer(product, declined, replyId="with-text",
                              words=stay if case == "refine" else keep,
                              selections=[dict(groupId="round", optionId="revise" if case == "refine" else "keep")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert not end.failure and run.store.read(end.decision)["gate"] == "Walk decision"
            assert not run.store.records("lead2_delivery_handoff")
            assert all(row[0]["through"] == 1 for row in inputs)
            results = {node["result"] for node in SpecStore(run.store).snapshot().graph.nodes.values()
                       if node["kind"] == "promise"}
            assert save in results
            assert (confirm in results) == (case == "refine")
            if case == "demo-keep":
                assert labels in results and len(wishes_seen) == 1
            assert len(run.store.records("lead2_scope_declined")) == 1
        return
    if case == "approve-stay":
        frontdoor.relay_answer(product, declined, replyId="approve-with-preview", words=approve_stay,
                              selections=[dict(groupId="round", optionId="approve")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert not end.failure and run.store.read(end.decision)["gate"] == "Walk decision"
            assert SpecStore(run.store).snapshot().revision > base
            assert not run.store.records("lead2_delivery_handoff")
            assert all(row[0]["through"] == 1 for row in inputs) and confirm in inputs[-1][1]
        return
    if case == "repair-loss":
        frontdoor.relay_answer(product, declined, replyId="build-anyway",
                              selections=[dict(groupId="round", optionId="approve")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert not end.failure and end.state == "C" and inputs[-1][0]["through"] == 2
            results = {node["result"] for node in SpecStore(run.store).snapshot().graph.nodes.values()
                       if node["kind"] == "promise"}
            assert confirm in results and save not in results
        return
    if declined:
        frontdoor.relay_answer(product, declined, replyId="decline", words="No")
        with closing(Run.reopen(product, Provider(), owner)) as run:
            end = run.run()
            assert not end.failure and run.store.read(end.decision)["gate"] == "Walk decision"
            assert SpecStore(run.store).snapshot().revision == base and len(inputs) == 1
        frontdoor.relay_answer(product, declined, replyId="stale-approve",
                              selections=[dict(groupId="round", optionId="approve")])
        with closing(Run.reopen(product, Provider(), owner)) as run:
            assert SpecStore(run.store).snapshot().revision == base and run.store.cursor().decision == end.decision
