"""C9/C14/C15: thin acceptance through actual worker processes, Git and final reviews."""

import json
from unittest import mock
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from seldon.shared import gitwork
from seldon.shared.providers import ProviderFailure
from seldon.shared.run import Run


from shared.align_fixture import approve_alignment, expanding, expansion, understanding, met

def card_map(desk, shift):
    return {
        "roles": [{"id": desk, "label": "Volunteer"}, {"id": shift, "label": "Incoming shift"}],
        "moments": [{"id": "normal", "label": "A normal shift"}],
        "tiles": [{"id": "check", "role": desk, "moment": "normal", "label": "Check the live count"},
                  {"id": "handoff", "role": shift, "moment": "normal", "label": "Hand over the count"}],
        "links": [{"id": "shared", "source": "check", "target": "handoff", "label": "Both see the same count"}],
        "gaps": [{"id": "offline", "role": desk, "moment": "failure", "label": "What if Wi-Fi drops?",
                  "options": [{"id": "keep", "label": "Keep the last count",
                               "price": {"text": "Adds a replay check", "estimated": True}}]}],
        "outOfScope": [{"id": "pay", "label": "Payments"}],
    }


@pytest.mark.fast
def test_fresh_lead_project_pages_keep_the_approved_handoff_link(tmp_path, monkeypatch, capsys):
    """A pending rename must not replace approved pages or hide a missing shared check."""
    from lead2.store.test_lead2_spec_journey import add, amend, edit, grow, link, reply

    from seldon.lead2.planning.prompts import question
    from seldon.lead2.store.contracts import normalise_edits, typed_reply
    from seldon.lead2.store.handbook import audit, render
    from seldon.shared import cli
    from seldon.shared.schema import validate
    from seldon.shared.store import Store

    project = tmp_path / "door"
    project.mkdir()
    (project / "notes.md").write_text("Unrelated local changes")
    monkeypatch.setattr(sys, "argv", ["seldon", "spec-preview", str(project)])

    def pages():
        cli.main()
        return json.loads(capsys.readouterr().out)

    with closing(Store(project, external=True)) as store:
        spec, ids, revision, _, _ = grow(store)
        first = pages()["pages"]
        path, before = next((k, v) for k, v in first.items() if "Volunteer admits a guest" in v)
        assert "Yesterday" in before and "flowchart LR" in before
        assert "Restart before reading the archive" in "".join(first.values())
        closing_page = next(page for page in first.values() if "Restart before reading the archive" in page)
        assert "Close the night and reopen as door lead" in closing_page.split("~~~")[1]
        check = "Both roles see the live count increase exactly once"
        assert before.count(check) == 1
        assert "Keep yesterday out of it" not in before
        graph = spec.snapshot().graph
        homes = {}
        damaged = render(graph, homes)["pages"]
        target = next(line for line in before.splitlines() if line.startswith("- Check ·"))
        assert before.count(target) == 2
        damaged[path] = before.replace(target, "", 1)
        assert len(audit(graph, homes, damaged)) == 1
        promise = ids["$enter"]
        story = ids["$shift"]
        monkeypatch.setenv("SELDON_SPEC_DOCS", "1")
        proposal = question("LEAD2-SPEC", "Add a check", {}, nodes=graph.nodes,
                            references={"entry": promise}, **{"Build in progress": True})
        answer = typed_reply(dict(reason="Check after reopening", build_action="build",
                                  check=[dict(ref="reopen", action="Recover last night", expected="No new guests",
                                              evidence="", title="Reopen overnight")],
                                  design=[dict(ref="save", decision="Store totals by day",
                                               reason="Keep the last shift", words="Keep the count")]),
                             proposal["schema"])
        validate(answer, proposal["schema"], "draft")
        edits, errors = normalise_edits(graph, answer["answer"], {"entry": promise})
        assert not errors
        draft = edit(spec, revision, "Rename the event and its first rule",
                     *edits, link(promise, "$save"), link("$save", "$reopen"),
                     add("loose", "check", action="Inspect D:/Archive/totals.csv", expected="One entry"),
                     amend(story, **dict(graph.nodes[story], title="Evening shift")),
                     amend(promise, **dict(graph.nodes[promise], title="Admission", result="Add one tonight")),
                     mode="scope-proposal")
        assert pages()["pages"] == first
        approval = reply(store, "scope", draft.revision, "Keep the new names.")
        spec.bind_decision("scope", draft.revision, approval)
    result = pages()
    after = result["pages"]
    assert result["coverageComplete"] and result["hasPrivateReferences"]
    warning = next(w for w in result["privateReferences"] if "Archive" in
                   after[w["page"]].splitlines()[w["line"] - 1])
    assert "One entry" in after[warning["page"]]
    assert set(first) < set(after)
    assert "Evening shift" in after[path] and "Add one tonight" in after[path]
    assert "Reopen overnight" in after[path] and "Store totals by day" in after[path]
    anchors = re.findall('<a id="([^"]+)"', before)
    assert anchors and set(anchors) <= set(re.findall('<a id="([^"]+)"', after[path]))
    assert not any(ref in str(after) for ref in ids.values())
    assert [f.name for f in project.iterdir()] == ["notes.md"]
    assert (project / "notes.md").read_text() == "Unrelated local changes"


@pytest.mark.fast
def test_fresh_lead_replay_process_journey(tmp_path, monkeypatch):
    """Saved commands return their observed exit or a durable reason why proof stopped."""
    from shared.walk_stall_journey import replay_journey

    replay_journey(tmp_path, monkeypatch)


@pytest.mark.fast
def test_chat_handoff_keeps_owner_choices_when_an_example_disagrees(tmp_path, monkeypatch):
    """An old form must not replace the owner's answers or be reread from a changing folder."""
    import asyncio
    from shared.brownfield_journey import fixture
    from seldon.shared import frontdoor
    from seldon.shared.providers import render_question

    project = tmp_path / "board"
    fixture(project)
    for name in ("src/auth/login.py", "tokens.css"):
        file = project / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(name)
    gitwork.git(project, "add", ".")
    gitwork.git(project, "-c", "user.name=Fixture", "-c", "user.email=user@example.org", "commit", "-m", "UI")
    example = tmp_path / "login-page"
    (example / "props").mkdir(parents=True)
    form = example / "props/keys-and-props.md"
    form.write_text(json.dumps(dict(count=14, format="PDF", destination=None)))
    for name in (".env.local", "id_ed25519", "logins.csv"):
        (example / name).write_text("private")
    (example / "node_modules").mkdir()
    (example / "node_modules/cache.js").write_text("generated")
    secret = tmp_path / "credentials.json"
    secret.write_text("private")
    missing = tmp_path / "absent.md"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "other.txt").write_text("unselected")
    for name, target in [("inside", form.parent), ("escape", outside)]:
        link = example / name
        if os.name == "nt":
            subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "New-Item -ItemType Junction -Path $env:LINK_PATH -Target $env:LINK_TARGET"],
                           env=dict(os.environ, LINK_PATH=str(link), LINK_TARGET=str(target)),
                           capture_output=True, check=True)
        else:
            link.symlink_to(target, target_is_directory=True)
    media = example / "session.wav"
    with media.open("wb") as stream:
        stream.truncate(65 * 1024**2)
    guide = tmp_path / "Design tokens.md"
    guide.write_text("Clipboard\nDownload")
    quotes = ["count = 15", "format = CSV"]
    address = "https://example.org/help?edition=2#download"
    (project / ".gitignore").write_text("*.cache\n")
    (project / "draft.cache").write_text("ignored")
    (project / "draft.md").write_text("selected")
    handoff = dict(dream="Keep the shift board count and export it at closing.", quotes=quotes,
                   sources=[dict(path=str(missing)), dict(path=str(secret)),
                            dict(path=str(example), why="Previous form"),
                            dict(path=str(guide), why="Two\ndestinations", url=address),
                            dict(url=address.replace("://", "://guest:sample@")), dict(path=str(project))])
    server = frontdoor.server(lambda: {})
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    args = dict(folder=str(project), existing=True, handoff=handoff)
    started = asyncio.run(server.call_tool("start", args))
    assert not started.is_error, started
    notices = (started.structured_content or json.loads(started.content[0].text))["sourceNotices"]
    for file in (missing, secret, media):
        assert any(file.name in line for line in notices) and file.name in started.content[0].text
    assert "sample@" not in str(started)
    form.unlink()
    guide.write_text("New destinations")

    def planner(question):
        facts = question["facts"]
        prompt = render_question(question)[0]
        assert facts["Macro dream"] == handoff["dream"] and handoff["dream"] in prompt
        assert all(quote in prompt for quote in quotes)
        root = Path(question["execution"]["inspectProject"])
        for name in ("src/auth/login.py", "tokens.css"):
            assert (root / name).read_text() == name
        old, choices, code = [row for row in facts["Sources"] if "path" in row]
        address_only, = [row for row in facts["Sources"] if "url" in row and "path" not in row]
        assert address_only["url"] == address and address_only["status"] and not address_only["why"]
        assert "sample@" not in prompt and address in prompt
        large, = [row for row in facts["Sources"] if row.get("originalPath") == str(media)]
        assert large["bytes"] == media.stat().st_size and large["status"] and "path" not in large
        folder = Path(old["path"])
        assert folder.is_relative_to(root)
        path = folder / "props/keys-and-props.md"
        assert (folder / "inside" / path.name).read_bytes() == path.read_bytes()
        assert {f.name for f in folder.rglob("*") if f.is_file()} == {path.name}
        repo = Path(code["path"])
        assert (repo / "board.cjs").is_file() and (repo / "draft.md").is_file()
        assert not (repo / "draft.cache").exists() and not (repo / ".git").exists()
        assert choices["why"].splitlines() == [" ".join(handoff["sources"][3]["why"].splitlines())]
        assert all(item["why"] in prompt and Path(item["path"]).is_relative_to(root)
                   for item in (old, choices, code))
        assert path.read_text() not in prompt
        fields = json.loads(path.read_text())
        options = Path(choices["path"]).read_text().splitlines()
        assert choices["url"] == address and options[0] not in prompt
        if question["kind"] == "LEAD2-EXISTING-PROJECT":
            return json.dumps(dict(macro_paths=["PLAN.md"], working=["Board"], in_progress=[], decisions=[]))
        for line in facts["Owner's words"].splitlines():
            if line:
                field, value = line.split(" = ")
                fields[field] = value
        questions = [dict(id=key, question=key, recommended=options[0], recommended_means="Copy",
                          alternative=options[1], alternative_means="Save")
                     for key in fields if not fields[key]]
        answer = understanding(dict(reason=fields["format"], product_name="Board", size="small",
            size_reason="One export", questions=questions, person=[dict(ref="staff", role="Staff")],
            story=[dict(ref="save", title="Export", story="Export current count")],
            named=[dict(kind="step", id=key, person="staff", quote=line, reason="")
                   for key, line in zip(("export", "count"), reversed(quotes), strict=True)],
            placements=[dict(tile="export", stories=["save"], feature="Export", scope="open",
                             confidence="asked for", decision="", why="Use the chosen format")]))
        answer["map"]["tiles"][0]["id"] = "export"
        return json.dumps(answer)

    with closing(Run.reopen(project, planner, None)) as run:
        run.step()
        run.step()
        assert not run.store.cursor().A
    ask = frontdoor.state(project, full_spec=True)["waitingFor"]["ask"]
    assert [issue["id"] for issue in ask["turn"]["issues"]] == ["q-destination"]
    response = asyncio.run(server.call_tool("state", dict(run=str(project))))
    card = response.structured_content["waitingFor"]["ask"]
    assert quotes[1].split(" = ")[1] in card["notices"]
    assert set(notices) <= set(card["notices"])
    assert ask["turn"]["owner"]["words"].splitlines() == quotes
    assert ask["turn"]["unlinked"] == 1 and "unlinked" not in card
    assert all(line not in card["outline"] for line in quotes)

    bare = tmp_path / "bare"
    asyncio.run(server.call_tool("start", dict(folder=str(bare), dream=quotes[0])))

    def single(question):
        assert question["facts"]["Owner's words"] == quotes[0]
        assert not {"Sources", "Macro dream"}.intersection(question["facts"])
        return json.dumps(understanding(dict(reason=quotes[0], product_name="Board",
                                             size="small", size_reason="One count")))
    with closing(Run.reopen(bare, single, None)) as run:
        run.step()
    assert frontdoor.state(bare)["waitingFor"]


@pytest.mark.fast
@pytest.mark.parametrize("pages", [False, True, "edited", "private"])
def test_fresh_lead_brownfield_keeps_project_sources_and_reaches_c(tmp_path, monkeypatch, pages):
    """A repository's original docs drive planning, and its working behavior survives a delivery."""
    from shared.brownfield_journey import journey

    journey(tmp_path, monkeypatch, pages=pages)


@pytest.mark.fast
def test_fresh_lead_cited_revision_reaches_the_requested_wave(tmp_path, monkeypatch):
    """Base-only planning loses a consumed source note and can assign its regression to today's build."""
    from shared.brownfield_journey import cited_revision

    cited_revision(tmp_path, monkeypatch)


@pytest.mark.fast
@pytest.mark.parametrize("choice", ["scope", "rule", "growing"])
def test_fresh_lead_approved_output_conflict(tmp_path, monkeypatch, choice):
    """Ordinary stalls miss a reported rule conflict and can silently omit an approved file."""
    from shared.brownfield_journey import approved_output

    approved_output(tmp_path, monkeypatch, choice)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["one-read", "go-on", "repeat", "tool-limit", "planned-limit",
                                  "environment-across-ids", "environment-ready",
                                  "environment-partial"])
def test_fresh_lead_w3_reaches_c_with_candidate_evidence(tmp_path, monkeypatch, case):
    """A local walk alone misses duplicated access asks and debts cleared by consent without a real check."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["note-export", "note-replace", "note-retire"])
def test_fresh_lead_owner_note_during_a_failed_walk(tmp_path, monkeypatch, case):
    """An inbox turn can run before QA gets a second step to route its finding."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["qa-reach", "qa-operator"])
def test_fresh_lead_walks_ready_work_while_export_advances(tmp_path, monkeypatch, case):
    """An improving export must not starve board QA. Idle and access journeys never keep advancing."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["runtime-reuse", "runtime-missing", "runtime-upgrade"])
def test_fresh_lead_runtime_checkpoint(tmp_path, monkeypatch, case):
    """One-shot staging misses stale dependencies, a deleted environment and destructive round cleanup."""
    from shared.lean_journey import lean_journey

    monkeypatch.delenv("PORT", raising=False)  # Only the preview should start the board's HTTP server.
    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
def test_fresh_lead_silent_stop(tmp_path, monkeypatch, capsys):
    """Unlike an explicit pause, a killed builder leaves no final commit to wake an existing wait."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, "design-id-loss", capsys)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["design-id-repeat", "design-id-grant", "design-id-stop", "design-id-steer"])
def test_fresh_lead_builder_resumes_around_a_blocked_design(tmp_path, monkeypatch, case):
    """Only repeated idle work needs direction. A queued note must preempt that loop,
    even if a subsequent venue grant would interrupt the first independent check."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["walker-stream", "walker-ledger", "walker-progress",
                                  "walker-resume", "walker-edited",
                                  "walker-silent", "walker-ceiling", "kit-skip", "kit-install", "kit-ready"])
def test_fresh_lead_foreground_stall_journey(tmp_path, monkeypatch, case):
    """Ordinary QA misses a live stream killed as idle, lost retries and stale or bypassed access asks."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
def test_fresh_lead_reopens_legacy_q_journey(tmp_path, monkeypatch):
    """A reopened Q checkpoint is superseded by current W3 evidence and decisions."""
    from shared.lean_journey import lean_journey

    lean_journey(tmp_path, monkeypatch, "legacy-qa")


@pytest.mark.fast
@pytest.mark.parametrize(("with_access", "pages"), [
    (False, False), (True, False), ("shared", False), (False, True), (False, "identity")])
def test_fresh_lead_day_two_keeps_prior_behavior_on_the_changed_build(tmp_path, monkeypatch, with_access, pages):
    """Reopen after an edit. Same-revision checks miss repeated asks and stale access grants."""
    _count_board(tmp_path, monkeypatch, with_access, pages)


@pytest.mark.fast
@pytest.mark.parametrize("origin", ["ACCEPTED", "SCRIPTED_C"])
def test_fresh_lead_revises_the_walked_board_without_replacing_acceptance(tmp_path, monkeypatch, origin):
    _count_board(tmp_path, monkeypatch, False, False, origin)


@pytest.mark.fast
@pytest.mark.parametrize("fix", ["button", "words", "checkbox", "rounds", "carry"])
def test_fresh_lead_repairs_only_the_chosen_board_faults_and_rechecks_them(tmp_path, monkeypatch, fix):
    _count_board(tmp_path, monkeypatch, False, False, fix=fix)


def _count_board(tmp_path, monkeypatch, with_access, pages, origin=None, fix=None):
    import asyncio
    import os
    import subprocess
    from contextlib import closing

    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.decisions import Waiting
    from seldon.shared.providers import ResumeUnavailable
    from seldon.lead2.pages.status_read import status
    from seldon.shared.store import Store

    faults = {"label": ("Count", "The number has no label."),
              "date": ("Today", "The date is missing.")}
    carry = fix == "carry"
    direction = "Just explain the number. Put Count above it and leave the date alone."
    selected = {"words": {"label"}, "checkbox": {"date"}}.get(fix, set(faults))
    change = "Center the count and show an export button beside it."
    refine = not (pages or with_access or origin or fix)
    extra = "Keep both and add a Count label."
    rule = "Approved. Test Export offline with a sample file only."
    offline = "Verify the export with a local fixture."
    withdraw = "Drop Export. Keep the count centered."
    layout, label_result = "The count is centered", "Count appears above the number"
    amend = "Put Export next to the count and center them. Fix what the tester found too."
    later = "I'll decide once I have seen it at the desk."
    remark = "Accepted. I tried the count and will check the desk myself."
    labelled = "Count 15"
    mixed = "Center the heading and add export beside the existing count."
    centered = "Always shows a centered count of 15 beside Export"
    polish = {"Make the count larger": "h1 { font-size: 48px }", "Center it too": "h1 { text-align: center }"}
    differences = ["The number is larger.", "The larger number is centered."]
    clarification = "The count already appears on the board."
    walked = []
    retained_result = "Always shows a count of 15"
    changed_result = "An export button is visible"
    failure = "Missing export button" if with_access else "The board shows 14 in place of 15."
    replacement = "The replacement reader needs a different driver."
    inputs = {"reader": "Check the physical reader"}
    if with_access == "shared":
        inputs["sample"] = "Supply a reference sample"
    comparisons = []
    product = tmp_path / "product"
    side = frontdoor.side(product)
    side.mkdir()
    if fix:
        monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    else:
        monkeypatch.delenv("SELDON_ON", raising=False)
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    server = frontdoor.server()
    builds = []

    def public(name, **args):
        result = asyncio.run(server.call_tool(name, {"run": str(product), **args}))
        assert not result.is_error, result
        return result.structured_content or json.loads(result.content[0].text)

    def send(request, reply_id, option=None, words=None):
        return public("answer", request=request, replyId=reply_id, words=words, selections=[
            {"groupId": "round", "optionId": option}
        ] if option else None)

    def answer(question):
        kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
        if kind == "LEAD2-ALIGN":
            if expanding(question):
                return expansion()
            return understanding(dict(reason="Keep one count visible", product_name="Count board", size="small",
                        size_reason="One board",
                        person=[dict(ref="staff", role="Staff"), dict(ref="manager", role="Manager")],
                        story=[dict(ref="board", story="See the current count", title="Current board")],
                        link=[dict(source=ref, targets=["board"]) for ref in ("brief", "staff", "manager")]))
        if kind == "LEAD2-WALK-DIRECTION":
            option = {later: "clarify", remark: "approve"}[facts["Owner's words"]]
            assert {"approve", "rewalk"} <= {row["id"] for row in facts["Displayed actions"]}
            return dict(option=option, only=[], holdOnly=[])
        if kind == "LEAD2-SCOPE-DIRECTION":
            assert facts["Owner's words"] == rule
            return dict(option="approve", reason="Approved with test instructions.")
        if kind == "LEAD2-SPEC":
            if "Build in progress" in facts:
                assert list(facts["Owner notes"].values()) == [rule]
                export, = [ref for ref, body in re.findall(r"^\[(v[^\]]+)\] (.+)$", facts["Current proposal"], re.M)
                           if json.loads(body)["result"] == changed_result]
                return dict(reason=offline, build_action="build",
                            check=[dict(ref="sample", action=offline, expected="The file contains 15")],
                            link=[dict(source=export, targets=["sample"])])
            if "Release change" in facts:
                request = facts["Release change"]
                if request == direction:
                    return dict(reason=direction, build_action="build")
                if request in polish:
                    return dict(reason=polish[request], build_action="build")
                if request == "Is the count visible?":
                    return dict(reason=clarification, build_action="answer")
                if request == amend:
                    count, = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
                    finding, = facts["Open walk findings"].values()
                    assert finding["symptom"] == faults["label"][1] and not finding["mustFix"]
                    assert finding["features"] == ["s1"]
                    return dict(reason=mixed, build_action="build",
                                check=[dict(ref="label", action="Read the heading", expected=finding["expected"])],
                                link=[dict(source=count, targets=["label"])],
                                story_edits=[dict(ref=count, result=centered,
                                                  not_met_if="Count is missing or off center")],
                                scope_changes=[dict(sentence=mixed, refs=[count])])
                if request == withdraw:
                    export, = [ref for ref, body in re.findall(r"^\[(v[^\]]+)\] (.+)$", facts["Current proposal"], re.M)
                               if json.loads(body)["result"] == changed_result]
                    return dict(reason=withdraw, retire=[export], build_action="build")
                if request == extra:
                    assert layout in facts["Current proposal"] and changed_result in facts["Current proposal"]
                    additions = {"label": label_result}
                else:
                    assert request == change
                    additions = {"export": changed_result}
                    if refine:
                        additions["center"] = layout
                return dict(reason=label_result if request == extra else mixed, build_action="build",
                            promise=[dict(ref=k, action="Open the board", result=v, not_met_if=f"Missing {k}")
                                     for k, v in additions.items()],
                            walk=[dict(ref="view-" + k, scenario=v, interruption="Reopen the board")
                                  for k, v in additions.items()],
                            story_edits=[dict(ref="s1", acceptance=list(additions))],
                            link=[dict(source=k, targets=["view-" + k]) for k in additions],
                            scope_changes=[dict(sentence=mixed, refs=list(additions))]
                            if refine and request == change else [])
            return dict(reason="Make the count visible",
                        promise=[dict(ref="count", action="Open the board", result=retained_result,
                                      not_met_if="The display changes from 15")],
                        walk=[dict(ref="see-count", scenario="Read the populated board",
                                   interruption="Reopen the board")],
                        link=[dict(source="s1", targets=["count"]), dict(source="count", targets=["see-count"])],
                        access=[dict(id=key, need=text, promises=["$count"], supplier="Owner", stand_in="Local board",
                                     deferred=False) for key, text in inputs.items()] if with_access else [],
                        build_order=[dict(outcome="Show the board", stories=["s1"],
                                          access=list(inputs) if with_access else [])])
        if kind == "LEAD2-ACCESS-CHANGE":
            if "previous" not in facts["Owner decisions"]:
                return dict(decision="new", remaining="", reason="Reader access still needed.")
            comparisons.append(facts)
            assert "Check the physical reader" in facts["Owner decisions"]["previous"]
            changed = facts["Proposed need"] == replacement
            return dict(decision="new" if changed else "previous", remaining="", reason="New hardware" if changed else "Same reader")
        if kind == "REVIEW":
            return dict(reason="Count board review", findings="One visible board.")
        if kind == "LEAD2-REPAIR-DIRECTION":
            assert facts["Owner's words"] == direction
            assert set(facts["Findings"].values()) == {symptom for _, symptom in faults.values()}
            return dict(option="revise", work_ids=["w3:label"], reason="Only the heading was requested.")
        if kind == "LEAD2-W3":
            from shared.w3_fixture import Walker

            walker = Walker(question)
            board = (walker.product / "board.html").read_text(encoding="utf-8")
            walked.append(board)
            ledger = walker.target / "findings/findings.json"
            if fix == "rounds" and ledger.is_file():
                # A failed count or an unavailable back row cannot yield a new reading here.
                assert board == walked[-2]
                return {}
            continuing = origin and ledger.is_file()
            if continuing:
                # Only the viewing distance remains. Keep the original reopening proof.
                walker.ledger = json.loads(ledger.read_bytes())
                gap = walker.ledger["notTried"].pop()
                assert set(gap["evidenceIds"]) == walker.steps.keys()
            for ref, row in walker.checklist["nodes"].items():
                if continuing or row["kind"] != "promise":
                    continue
                expected = {retained_result: "<h1>15</h1>", changed_result: "<button>Export</button>",
                            layout: "text-align: center", label_result: "Count<h1>"}[row["result"]]
                walker.record(ref, walker.scenarios(ref), observed=expected if expected in board else board,
                              expected=expected, failure=failure)
                if expected in board:
                    reopened = (walker.product / "board.html").read_text(encoding="utf-8")
                    walker.record(ref + "-again", walker.scenarios(ref), phase="recovery",
                                  observed=expected if expected in reopened else reopened, expected=expected)
                if carry:
                    # A larger font proves nothing about the missing label.
                    if "font-size" in board:
                        assert "w3:label" in walker.checklist["Repairs"]
                        if "Count" not in board:
                            continue
                    # The last automatic attempt has a report but no surviving replay.
                    walker.record("label", walker.scenarios(ref), observed="Count" in board,
                                  expected=True, failure=faults["label"][1],
                                  replay="findings/missing.txt" if len(builds) == 4 else None)
                    continue
                if fix:
                    for key, (value, symptom) in faults.items():
                        wrong_phase = fix == "rounds" and key == "date" and len(builds) == 4
                        walker.record(key, walker.scenarios(ref), observed=value in board,
                                      expected=True, failure=symptom,
                                      phase="recovery" if wrong_phase else "ordinary",
                                      rechecked=[] if fix == "button" and key == "date" else ["w3:" + key])
                        if value in board:
                            assert "w3:" + key in walker.checklist["Repairs"]
                        elif fix != "rounds" or len(builds) == 1:
                            walker.ledger["findings"][-1].update(severity="Minor", mustFix=False)
                    if fix == "rounds" and len(builds) >= 3:
                        walker.ledger["notTried"].append(dict(
                            evidenceIds=walker.evidence(walker.scenarios(ref)),
                            reason="Check the board from the back row."))
                elif not origin and not pages and not with_access and len(builds) == 1:
                    walker.record("label", walker.scenarios(ref), observed=board, expected=labelled,
                                  failure=faults["label"][1])
                    walker.ledger["findings"][-1].update(severity="Minor", mustFix=False)
            if carry:
                action = dict(action="Read the number.", evidenceIds=walker.evidence(list(walker.nodes)))
                return walker.save() | dict(tryIt=dict(mainStory="worked", steps=[action]))
            if fix:
                return walker.save()
            if origin or (not pages and not with_access and len(builds) == 1):
                action = dict(action="Open the board and check the count.",
                              evidenceIds=walker.evidence(list(walker.nodes)))
                change_seen = differences[len(builds) - 2] if len(builds) > 1 else ""
                if change_seen:
                    assert walker.context["Requested change"] == list(polish)[len(builds) - 2]
                    # The count was witnessed even though the same scenario still owes a field check.
                    action["action"] += " " + change_seen
                    action["witness"] = walker.ledger["positiveProofClaims"][0]["witness"]
                    walker.ledger["notTried"].append(dict(evidenceIds=action["evidenceIds"],
                                                          reason="Viewing distance at the desk"))
                return walker.save() | dict(tryIt=dict(mainStory="worked", steps=[action],
                    change=change_seen, obstacle="The label is small.", owner="Check the size at your desk."))
            return walker.save()
        if kind == "WORK":
            workspace = Path(execution["cwd"])
            builds.append(gitwork.git(workspace, "rev-parse", "HEAD"))
            if carry and len(builds) > 1:
                path = workspace / "board.html"
                if not (request := facts.get("Owner's change")):
                    assert "w3:label" in execution["repairIds"]
                    path.write_text(f"<h1>15</h1><!-- layout {len(builds)} -->")
                elif request == direction:
                    path.write_text("Count " + path.read_text())
                else:
                    assert "Repair records" not in facts
                    path.write_text(path.read_text() + f"<style>{polish[request]}</style>")
                return dict(outcome="done")
            if fix and len(builds) > 1:
                batch, = facts["Repair records"].values()
                if fix == "rounds" and len(builds) > 2:
                    # Fixing the count drops the previously verified label. Only that regression reopens.
                    count, = [k for k, v in facts["Plan references"].items() if v == retained_result]
                    expected = {3: "w3:" + count, 4: "w3:label"}
                    assert list(batch["findings"]) == [expected[len(builds)]]
                    label = "Count " if len(builds) == 4 else ""
                    (workspace / "board.html").write_text(label + "Today <h1>15</h1>")
                    return dict(outcome="done", outcomes=met(facts, "Read board.html"))
                assert set(batch["findings"]) == {"w3:" + key for key in selected}
                if fix == "words":
                    assert batch["direction"] == direction
                path = workspace / "board.html"
                board = "<h1>14</h1>" if fix == "rounds" else path.read_text()
                path.write_text(" ".join(faults[key][0] for key in sorted(selected)) + board)
                return dict(outcome="done", outcomes=met(facts, "Read board.html"))
            if origin and len(builds) > 1 or refine and len(builds) == 4:
                request = facts["Owner's change"]
                if refine:
                    assert request == next(iter(polish))
                assert facts["Planner direction"] == polish[request]
                path = workspace / "board.html"
                path.write_text(path.read_text() + f"<style>{polish[request]}</style>")
                return dict(outcome="done", outcomes=met(facts, "Read board.html"))
            if with_access:
                from seldon.lead2.common.work_marks import launcher

                assert "Granted checks" not in facts
                if len(builds) == 1:
                    count = next(k for k, v in facts["Plan references"].items() if v == retained_result)
                    command = launcher(tmp_path, execution["markTool"])
                    subprocess.run([*command, count, "env", "--missing", "Reader driver unavailable",
                                    "--check", "pkg list reader"], cwd=workspace, check=True)
                    assert not frontdoor.state(product)["pendingRequests"]
                else:
                    holds = facts["Verification on hold"]
                    assert all(holds[key]["earlier_answer"] == "Skip for now" for key in inputs)
                    assert not frontdoor.state(product)["pendingRequests"]
            from seldon.shared.providers import render_question

            if refine and len(builds) > 1:
                assert facts["Owner's change"].splitlines() == [change, extra, rule]
                assert facts["Planner direction"].splitlines() == [label_result, offline]
                prompt = render_question(question)[0]
                assert facts["Owner's change"] in prompt and facts["Planner direction"] in prompt
            if len(builds) == 2:
                assert (workspace / "board.html").read_text() == "<h1>15</h1>"
                if refine:
                    assert {layout, changed_result, label_result} <= set(facts["Remaining outcomes"].values())
                else:
                    assert facts["Owner's change"] == change
                    assert facts["Planner direction"] == mixed
                assert execution["session"] is None and retained_result in render_question(question)[0]
            if len(builds) == 3:
                batch, = facts["Repair records"].values()
                finding, = batch["findings"].values()
                assert finding["reproduction"]["observed"].startswith(failure)
                assert finding["candidate"] == builds[-1] and finding["promises"]
            (workspace / "TRY.md").write_text("Open board.html and check the count.")
            board = "<h1>14</h1>" if len(builds) == 2 and not with_access else "<h1>15</h1>"
            if len(builds) > 1:
                if refine:
                    board = "Count" + board
                board += "<style>h1 { text-align: center }</style>"
            if len(builds) == 3 or (len(builds) == 2 and not with_access):
                board += "<button>Export</button>"
            (workspace / "board.html").write_text(board, encoding="utf-8")
            if with_access and len(builds) == 1:
                # The mark only names the promise. Its input links were assigned before WORK.
                return dict(outcome="done")
            if with_access:
                reports = met(facts, "Read board.html")
                for row in reports:
                    if facts["Remaining outcomes"][row["id"]] == retained_result:
                        row.update(status="blocked", owner_need="Test the device")
                proposed = "Test the device" if len(builds) == 2 else replacement
                if with_access == "shared":
                    proposed = inputs["reader"]
                return dict(outcome="done", outcomes=reports, summary="Add export to the count board",
                            dependencies=[dict(access="reader", promises=[], access_change=proposed)])
            return dict(outcome="done", summary="Show the count and export control", acknowledged=True)
        raise AssertionError(kind)

    class Provider:
        def invoke(self, question, _started):
            if question["kind"] == "WORK":
                if len(builds) == 1 and question["execution"]["session"]:
                    raise ResumeUnavailable("The previous writer's session expired", False, True)
                result = answer(question)
                result.setdefault("outcomes", met(question["facts"], "Read board.html"))
                return json.dumps(result), f"writer-{len(builds)}"
            return json.dumps(answer(question)), None

    provider = Provider()

    def initial(item):
        if item["gate"] == "C":
            raise Waiting()
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in item["ask"]["groups"]
            if item["gate"] != "A" or group["id"] == "round"
        ])

    def queued(item):
        if fix:
            return frontdoor.delivery(product, item)
        answer = frontdoor.read_answer(side / "answer.json")
        if answer and answer["request"] == item["request"]:
            return answer
        raise Waiting()

    def drive():
        with closing(Run.reopen(product, provider, queued)) as run:
            row = run.run()
            assert not row.failure, run.store.records("lead2_fault")
            return row

    setup = {"ownerCards": True, "scriptedUser": origin == "SCRIPTED_C"}
    with closing(Run(product, tmp_path / "workers", "Keep a count visible.", setup, provider, initial)) as run:
        if pages:
            monkeypatch.setenv("SELDON_SPEC_DOCS", "1")
            gitwork.git(product, "config", "user.name", "Board Team")
            gitwork.git(product, "config", "user.email", "board@example.test")
        if with_access:
            run.run()
            access, = frontdoor.state(product)["pendingRequests"]
            assert "pkg list reader" in access["ask"]["proposal"]
            groups = access["ask"]["groups"]
            assert len(groups) == len(inputs)
            for need in inputs.values():
                assert sum(need in g["question"] for g in groups) == 1
            public("answer", request=access["request"], replyId="skip-reader", selections=[
                dict(groupId=g["id"], optionId="field") for g in groups])
        if pages == "identity":
            for _ in range(30):
                if run.step() == "L2-READY":
                    break
            assert run.store.cursor().B and not builds
            gitwork.git(product, "config", "user.email", "")
        else:
            assert run.run().state == "C", run.store.records("lead2_fault")
        initial_pins = SpecStore(run.store).pins()
    if pages == "identity":
        assert drive().state == "C"
        gitwork.git(product, "config", "user.email", "board@example.test")
    state = frontdoor.state(str(product), full_spec=True)
    first = state["waitingFor"]
    if pages == "identity":
        assert any("Git user name and email" in n for n in first["ask"]["notices"])
        assert not gitwork.git(product, "ls-tree", first["subject"]["candidate"], "docs/design")
    initial_status = "unexercised" if with_access else "passed"
    assert [row["status"] for row in state["releaseNotes"]["requiredPromises"].values()] == [initial_status]
    address = first["request"]
    if carry:
        key = "w3:label"
        symptom = state["releaseNotes"]["repairs"][key]["text"]
        assert any(symptom in line for line in first["ask"]["notices"])

        def revise(ref, words):
            send(ref, "edit-" + ref, option="change", words=words)
            assert drive().state == "C"
            return frontdoor.state(product)

        updated = revise(address, next(iter(polish)))
        notes = updated["releaseNotes"]
        assert notes["candidate"] != first["subject"]["candidate"] and notes["mainStoryProven"]
        assert not notes["recommendAccept"]
        card = public("state")["card"]
        assert any(symptom in line for line in card["notices"]), (card["notices"], notes["recommendTry"])
        assert not notes["recommendTry"] and notes["repairs"][key]["status"] == "unverified"
        assert not any(row.get("mustFix") for row in notes["items"] if row["id"] == key)
        confirmed = revise(updated["waitingFor"]["request"], direction)
        assert confirmed["releaseNotes"]["recommendAccept"]
        assert key not in confirmed["releaseNotes"]["repairs"]
        assert all(symptom not in line for line in public("state")["card"]["notices"])
        return
    if fix:
        initial_card = public("state", full_spec=True)
        card = initial_card["card"]
        assert all(symptom in " ".join(card["notices"]) for _, symptom in faults.values())
        option = next(o for o in card["groups"][0]["options"] if o["id"] == "revise")
        if fix == "checkbox":
            _card_browser(tmp_path, initial_card, public, """
  await card.locator("details:has(input[type=checkbox]) > summary").click();
  await card.getByRole("checkbox", {name:"The date is missing."}).check();
  const fix = card.getByRole("button", {name:/^Fix/});
  await fix.click();
  await fix.waitFor({state:"hidden"});
""")
        elif fix == "words":
            public("answer", request=address, replyId="note", selections=[
                dict(groupId="round", optionId=option["id"], text=direction)])
        else:
            public("answer", request=address, replyId="all", words=option["code"])
        end = drive()
        assert end.state == "C" and end.decision != address
        updated = frontdoor.state(product)
        assert updated["waitingFor"]["subject"]["candidate"] != first["subject"]["candidate"]
        results = updated["releaseNotes"]["repairs"]
        expected = {"w3:" + key: "verified" for key in selected}
        if fix == "rounds":
            count, = updated["releaseNotes"]["requiredPromises"]
            expected["w3:" + count] = "verified"
            expected["w3:date"] = "unverified"
            assert results["w3:date"]["earlierCandidate"] != updated["waitingFor"]["subject"]["candidate"]
            assert not results["w3:date"]["receipt"] and not updated["releaseNotes"]["recommendAccept"]
            notices = " ".join(public("state")["card"]["notices"])
            assert "passed an earlier check" in notices and "unconfirmed in this version" in notices
            assert results["w3:date"]["earlierCandidate"][:8] not in notices
            with closing(Store(product, readonly=True)) as store:
                proof = status(store)["proof"]
                assert proof["notes"]["repairs"] == results
                for result in results.values():
                    assert sum(result["text"] in line for line in proof["card"]["notes"]) == 1
        if fix == "button":
            # A witness for the same board step alone does not prove this particular repair.
            expected["w3:date"] = "unverified"
        assert {key: row["status"] for key, row in results.items()} == expected
        assert all(faults[key][0] in walked[-1] for key in selected)
        card = public("state")["card"]
        assert all(symptom in " ".join(card["notices"]) for _, symptom in faults.values())
        assert set(card.get("fixable", [])) == {"w3:" + key for key in faults.keys() - selected}
        can_revise = any(o["id"] == "revise" for o in card["groups"][0]["options"])
        assert can_revise == (fix in {"words", "checkbox"})
        return
    if origin:
        send(address, "accept", option="approve")
        assert drive().state == origin
        address = frontdoor.state(product)["releaseApproval"]
        send(address, "question", words="Is the count visible?")
        assert drive().state == origin
        assert clarification in frontdoor.state(product)["reason"]
        previous = first["subject"]
        for index, request in enumerate(polish):
            send(address, f"edit-{index}", option="change" if index else None, words=request)
            assert drive().state == "C"
            rebuilt = frontdoor.state(product)
            current = rebuilt["waitingFor"]
            assert current["gate"] == "C" and current["subject"]["walk"] != previous["walk"]
            assert builds[-1] == previous["candidate"] != current["subject"]["candidate"]
            assert current["subject"]["lead2_revision"] == previous["lead2_revision"]
            assert gitwork.git(product, "rev-parse", "seldon/wave-1") == first["subject"]["candidate"]
            # The desk check stays open on the second pass over the same revision.
            assert walked[-1] == walked[-2] == walked[-3] + f"<style>{polish[request]}</style>"
            notes = current["ask"]["changes"]["Your notes since the last card"]
            note, = [row for row in notes if row["title"] == request]
            assert differences[index] in note["summary"]
            assert polish[request] not in str(note)
            assert rebuilt["releaseNotes"]["mainStoryProven"]
            check, = rebuilt["releaseNotes"]["requiredPromises"].values()
            assert check["status"] == "partly evidenced"
            with closing(Store(product, readonly=True)) as store:
                story, = status(store)["proof"]["stories"].values()
            assert story["status"] == check["status"]
            # The owner can see the change on first use. Reopening still has independent proof.
            path = rebuilt["releaseNotes"]["tryIt"]["steps"]
            scenarios = check["scenarios"]
            assert [scenarios[key]["phase"] for step in path for key in step["evidenceIds"]] == ["ordinary"]
            recovery, = [step for step in scenarios.values() if step["phase"] == "recovery"]
            assert recovery["status"] == "proven" and recovery["receipt"]
            address, previous = current["request"], current["subject"]
        assert len(builds) == 3 and len(walked) == 5
        send(address, "accept-revision", option="approve")
        assert drive().state == origin
        assert frontdoor.state(product)["outcome"]["acceptedByPerson"] == (origin == "ACCEPTED")
        return
    if not pages and not with_access:
        with closing(Store(product, readonly=True)) as store:
            proof = status(store)["proof"]
        short = frontdoor.state(product)["waitingFor"]["ask"]
        assert proof["choice"] == short["groups"][0]
        assert "\n".join(line for part in proof["card"].values() for line in part) == short["proposal"]
        story, = proof["stories"].values()
        assert story["status"] == "passed"
        assert state["releaseNotes"]["mainStoryProven"] and not state["releaseNotes"]["recommendAccept"]
        assert first["ask"]["groups"][0]["default"] is None and state["outcome"] is None
        assert any(row["id"] == "w3:label" and row["fixable"] and not row["repair"]
                   for row in state["releaseNotes"]["items"])
    if not with_access:
        public("answer", request=address, replyId="change-note", selections=[
            dict(groupId="round", optionId="change", text=change if pages else amend)])
        assert drive().state == "L2-SPEC"
        proposed = frontdoor.state(product)["waitingFor"]
        if not pages:
            ask = proposed["ask"]
            note, = ask["changes"]["Your notes since the last card"]
            assert note["title"] == amend and mixed in ask["notices"]
            for result in (retained_result, centered):
                assert result in ask["proposal"] and result not in note["summary"]
            assert labelled in ask["proposal"]
            assert labelled in frontdoor.state(product, full_spec=True)["waitingFor"]["ask"]["proposal"]
        send(proposed["request"], "keep-card", option="keep")
        assert drive().state == "C"
        address = frontdoor.state(product)["waitingFor"]["request"]
    if refine:
        # Postponing keeps the card open. Accepting with a remark is neither a change nor another walk.
        tested = len(walked)
        send(address, "decide-later", words=later)
        with closing(Run.reopen(product, provider, queued)) as run:
            assert run.run().state == "C"
        open_card = frontdoor.state(product)
        assert open_card["waitingFor"]["gate"] == "C"
        address = open_card["waitingFor"]["request"]
        send(address, "accepted-v1", words=remark)
    else:
        send(address, "accepted-v1", option="approve", words=remark if pages else None)
    assert drive().state == "ACCEPTED"
    assert not refine or len(walked) == tested
    fresh = subprocess.check_output([sys.executable, "-c", """
from contextlib import closing
import json
from pathlib import Path
import sys
from seldon.shared.frontdoor import state
from seldon.shared.run import Run
with closing(Run.reopen(Path(sys.argv[1]), None, None)) as run:
    assert run.run().state == "ACCEPTED"
print(json.dumps(state(sys.argv[1])))
""", str(product)], env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    address = json.loads(fresh)["releaseApproval"]
    assert drive().state == "ACCEPTED"
    send(address, "keep-trial", words=change)
    assert drive().state == "L2-SPEC"
    discarded = frontdoor.state(str(product))["waitingFor"]["request"]
    if refine:
        send(discarded, "drop-export", option="revise", words=withdraw)
        assert drive().state == "L2-SPEC"
        reduced = frontdoor.state(product)["waitingFor"]
        assert any(changed_result in line for line in reduced["ask"]["notices"])
        assert mixed not in reduced["ask"]["notices"]
        send(reduced["request"], "style-only", option="revise", words=next(iter(polish)))
        assert drive().state == "L2-SPEC"
        reduced = frontdoor.state(product)["waitingFor"]
        assert layout in reduced["ask"]["proposal"] and changed_result not in reduced["ask"]["proposal"]
        discarded = reduced["request"]
    send(discarded, "keep-v1", option="keep")
    assert drive().state == "ACCEPTED"
    assert frontdoor.state(str(product))["releaseApproval"] == address

    send(address, "same-owner-reply", words=change)
    assert drive().state == "L2-SPEC"
    offer = frontdoor.state(str(product))["waitingFor"]
    full_offer = frontdoor.state(product, full_spec=True)["waitingFor"]
    assert offer["request"] == full_offer["request"] and offer["subject"] == full_offer["subject"]
    assert "projectPages" not in offer["ask"]
    assert send(address, "same-owner-reply", words=change)["replyReceipt"]
    assert send(discarded, "stale-choice", option="approve")["waitingFor"] == offer
    assert drive().state == "L2-SPEC"
    assert len(builds) == 1 and retained_result in offer["ask"]["proposal"]
    assert changed_result in offer["ask"]["proposal"]
    assert f"New link to {changed_result} · Wave 1" in str(offer["ask"]["changes"])
    with closing(Run.reopen(product, None, None)) as run:
        spec = SpecStore(run.store)
        assert spec.snapshot().revision == first["subject"]["lead2_revision"]
        assert run.store.cursor().candidate == first["subject"]["candidate"]
        assert len(spec.proposals()) == (5 if refine else 2 if with_access else 3)
    if refine:
        send(offer["request"], "add-label", option="revise", words=extra)
        assert drive().state == "L2-SPEC"
        offer = frontdoor.state(product)["waitingFor"]
        assert mixed in offer["ask"]["notices"]
        for result in (layout, changed_result, label_result):
            assert result in offer["ask"]["proposal"]
    if with_access:
        gitwork.git(product, "switch", "seldon/wave-1")
    send(offer["request"], "approve-change", option="approve", words=rule if refine else None)
    if refine:
        assert drive().state == "L2-READY"
        checks = frontdoor.state(product, full_spec=True)["waitingFor"]
        assert checks["gate"] == "scope" and offline in checks["ask"]["proposal"]
        note, = checks["ask"]["changes"]["Your notes since the last card"]
        assert note["title"] == rule and offline in note["summary"]
        send(checks["request"], "approve-checks", option="approve")
    if with_access is True:
        with closing(Run.reopen(product, provider, queued)) as run:
            assert run.run().state == "C" and not run.store.records("lead2_fault")
        changed, = frontdoor.state(product)["pendingRequests"]
        assert replacement in changed["ask"]["proposal"] and len(builds) == 3
        send(changed["request"], "skip-replacement", option="field")
    assert drive().state == "C"
    final = frontdoor.state(str(product), full_spec=True)
    assert final["waitingFor"]["subject"]["candidate"] != first["subject"]["candidate"]
    assert len(builds) == 3
    previous = first["subject"]["candidate"]
    if pages:
        assert gitwork.git(product, "rev-parse", f"{builds[1]}^") == previous
        paths = gitwork.git(product, "diff", "--name-only", previous, builds[1]).splitlines()
        assert set(paths) == full_offer["ask"]["projectPages"].keys()
        if pages == "identity":
            paths.remove("docs/design/README.md")
            assert not any("Git user name" in n for n in final["waitingFor"]["ask"]["notices"])
        path, = paths
        assert path.startswith("docs/design/features/")
        text = gitwork.git(product, "show", f"{builds[1]}:{path}", binary=True).decode()
        assert retained_result in text and changed_result in text
        assert full_offer["ask"]["projectPages"][path] == text
        if pages != "identity":
            assert changed_result not in gitwork.git(product, "show", f"{previous}:{path}")
    else:
        assert builds[1] == previous
    with closing(Run.reopen(product, None, None)) as run:
        assert not run.store.records("lead2_replay")
        assert SpecStore(run.store).pins() == initial_pins
        if refine:
            nodes = SpecStore(run.store).snapshot().graph.nodes.values()
            assert {layout, changed_result, label_result} <= {n["result"] for n in nodes if n["kind"] == "promise"}
            assert {change, extra} <= {n["words"] for n in nodes if n["kind"] == "dream"}
    if with_access:
        assert gitwork.git(product, "rev-parse", "HEAD") == builds[1]
        assert (product / "board.html").read_text() == "<h1>15</h1>"
        assert gitwork.git(product, "rev-parse", "seldon/wave-1-2") == final["waitingFor"]["subject"]["candidate"]
        assert "seldon/wave-1-2" in final["waitingFor"]["ask"]["proposal"]
        assert set(final["releaseNotes"]["ownerFieldChecks"]) == set(inputs)
        assert not final["pendingRequests"]
        assert first["subject"]["lead2_revision"] != final["waitingFor"]["subject"]["lead2_revision"]
        assert [c["Proposed need"] for c in comparisons] == (
            ["Test the device", replacement] if with_access is True else [])
        assert not final["releaseNotes"]["recommendAccept"]
        with closing(Run.reopen(product, None, None)) as run:
            assert [ref for ref, _, item in run.store.records("decision_request")
                    if item["gate"] == access["gate"]] == (
                        [access["request"], changed["request"]] if with_access is True else [access["request"]])
    else:
        assert final["releaseNotes"]["recommendAccept"]
    expected = {retained_result: initial_status, changed_result: "passed"}
    if refine:
        expected.update({layout: "passed", label_result: "passed"})
    assert {row["label"]: row["status"] for row in final["releaseNotes"]["requiredPromises"].values()} == expected
    if refine:
        send(final["waitingFor"]["request"], "new-release", option="change", words=next(iter(polish)))
        assert drive().state == "C" and len(builds) == 4


@pytest.mark.fast
def test_provider_works_without_disturbing_desktop(tmp_path, monkeypatch):
    """A scripted builder commits through the real provider launch without opening an editor.

    An inherited failing editor catches a missing override; prompt and browser checks protect
    desktop use, which the existing scripted provider journeys do not exercise.
    """
    from seldon.shared import providers

    product = tmp_path / "product"
    product.mkdir()
    gitwork.git(product, "init", "--quiet")
    hook = product / ".git/hooks/prepare-commit-msg"
    hook.write_text('#!/bin/sh\nprintf "Scripted work\\n" > "$1"\n', encoding="utf-8")
    hook.chmod(0o755)
    monkeypatch.setenv("GIT_EDITOR", "nonexistent-desktop-editor")
    monkeypatch.setenv("BROWSER", "nonexistent-desktop-browser %s")
    for provider_name in ("codex", "claude"):
        (product / "item.txt").write_text(provider_name, encoding="utf-8")
        gitwork.git(product, "add", "item.txt")
        native = tmp_path / "native.py"
        native.write_text(
            "import json, subprocess, sys, webbrowser\n"
            "prompt = sys.stdin.read()\n"
            "assert 'The person is using this computer' in prompt\n"
            "assert 'never open files or pages in desktop apps' in prompt\n"
            "assert 'checks/kit/browser.cjs' in prompt and 'save screenshots as evidence' in prompt\n"
            "assert webbrowser.open('https://example.invalid/')\n"
            "subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@local', "
            "'commit'], check=True, timeout=15, capture_output=True)\n"
            + ("print(json.dumps({'type':'result','subtype':'success','result':'done'}))\n"
               if provider_name == "claude" else
               "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'done'}}))\n"
               "print(json.dumps({'type':'turn.completed'}))\n"), encoding="utf-8")
        setup = {"providers": providers.roles(provider_name), provider_name + "Command": [sys.executable, str(native)]}
        calls = tmp_path / "calls"
        question = {"kind": "WORK", "prompt": "Build", "facts": {"Milestone brief": "Build"},
                    "schema": {"type": "object"}, "examples": [{"answer": {}}],
                    "execution": {"cwd": str(product)}}
        answer, _ = providers.Provider(calls, setup, timeout=30).invoke(question, lambda _: None)
        assert answer == "done"
    assert gitwork.git(product, "rev-list", "--count", "HEAD") == "2"
    assert gitwork.git(product, "log", "-1", "--format=%s") == "Scripted work"


@pytest.mark.fast
@pytest.mark.parametrize("name,events,expected", [
    ("claude", [dict(type="result", subtype="success", structured_output={"outcome": "done"},
                     usage=dict(input_tokens=4, cache_creation_input_tokens=21,
                                cache_read_input_tokens=70, output_tokens=9))], (25, 70, 9, False)),
    ("copilot", [dict(type="assistant.message", data=dict(outputTokens=7, toolRequests=[{}])),
                 dict(type="tool.execution_complete", data=dict(toolTelemetry=dict(metrics=dict(context_current_tokens=81)))),
                 dict(type="assistant.message", data=dict(outputTokens=11, content='{"outcome":"done"}')),
                 dict(type="session.usage_checkpoint", data=dict(promptCacheBreakState=[
                     dict(lastActiveModel="selected", models={"selected": dict(prompt_tokens=98, cache_read=72)})]))],
     (26, 72, 18, True)),
    ("copilot", [dict(type="tool.execution_complete", data=dict(toolTelemetry=dict(metrics=dict(context_current_tokens=81.2))))] * 2
                + [dict(type="assistant.message", data=dict(outputTokens=11, content='{"outcome":"done"}'))],
     (81, 0, 11, True)),
])
def test_fresh_lead_provider_usage_reaches_status(tmp_path, name, events, expected):
    """Codex totals miss Claude cache writes and Copilot streams with only partial counters."""
    from contextlib import closing
    from seldon.lead2.build import build_brief
    from seldon.lead2.pages.status_read import status
    from seldon.shared import inference, providers
    from seldon.shared.schema import obj

    native = tmp_path / "native.py"
    native.write_text("print(" + repr("\n".join(map(json.dumps, events))) + ")", encoding="utf-8")
    setup = {"providers": providers.roles(name), name + "Command": [sys.executable, str(native)]}
    provider = providers.Provider(tmp_path / "calls", setup)
    with closing(Run(tmp_path / "product", tmp_path / "workers", "Build the tool.", setup, provider, None)) as run:
        question = build_brief.question("WORK", obj(outcome={"type": "string"}), "Build the tool.")
        question["execution"]["cwd"] = str(run.project)
        inference.call(run.store, provider, question)
        phase = status(run.store)["timeCost"]["phases"]["build"]
        assert phase["usageMissing"] == 0
        assert (phase["fresh_input_tokens"], phase["cached_input_tokens"], phase["output_tokens"],
                phase.get("approximate", False)) == expected


@pytest.mark.fast
def test_fresh_lead_publishes_codex_usage_once_per_call(tmp_path, monkeypatch):
    """Two native resumes report thread lifetime usage through chat and status exactly once."""
    from run_report import call_observations

    from seldon.lead2.build import build_brief
    from seldon.lead2.common import chat
    from seldon.lead2.pages.status_read import status
    from seldon.shared import inference, providers

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    script = tmp_path / "codex.py"
    script.write_text("""\
import json, os, sys, uuid
from pathlib import Path

resuming = sys.argv[2] == 'resume'
thread = sys.argv[3] if resuming else str(uuid.uuid4())
log = Path(os.environ['CODEX_HOME']) / 'sessions' / f'rollout-{thread}.jsonl'
log.parent.mkdir(exist_ok=True)
turn = len(log.read_bytes().splitlines()) if resuming else 0
input_tokens, cached, output = [(120, 80, 9), (220, 150, 15), (280, 195, 22)][turn]
usage = dict(input_tokens=input_tokens, cached_input_tokens=cached, output_tokens=output)
with log.open('a', encoding='utf-8') as file:
    event = dict(payload=dict(type='token_count', info=dict(total_token_usage=usage)))
    file.write(json.dumps(event, separators=(',', ':')) + '\\n')
print(json.dumps(dict(type='thread.started', thread_id=thread)))
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text='{"outcome":"done"}'))))
print(json.dumps(dict(type='turn.completed', usage=usage)))
""", encoding="utf-8")
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(script)]}
    provider = providers.Provider(tmp_path / "calls", setup)
    run = Run(tmp_path / "product", tmp_path / "workers", "Build a small tool.", setup, provider, None)
    try:
        session = None
        threads = []
        for resume in (False, True, True, False):
            from seldon.lead2.build.plain import WORK
            question = build_brief.question("WORK", WORK, "Build the tool.")
            question["execution"].update(cwd=str(run.project), session=session if resume else None)
            _, answer = inference.call(run.store, provider, question, normalise=build_brief.normalise)
            assert answer["outcome"] == "done"
            session = run.store.records("call_session")[-1][2]["session"]
            threads.append(session)
        assert threads[0] == threads[1] == threads[2] != threads[3]

        fields = ("fresh_input_tokens", "cached_input_tokens", "output_tokens")
        calls = chat.state(run.store, run.store.cursor(), run.project, False)["calls"]
        phase = status(run.store)["timeCost"]["phases"]["build"]
        assert (phase["rounds"], phase["usageMissing"]) == (4, 0)
        assert ([tuple(call["usage"][key] for key in fields) for call in calls],
                tuple(phase[key] for key in fields)) == ([(40, 80, 9), (30, 70, 6), (15, 45, 7), (40, 80, 9)],
                                                         (125, 275, 31))

        records = run.store.records()
        waves, _ = call_observations(records)
        assert waves[1]["freshTokens"] == 156
        resumed = Path(run.store.records("call_started")[1][2]["folder"])
        (resumed / "result.json").unlink()
        waves, _ = call_observations(records, slot=tmp_path)
        assert waves[1]["freshTokens"] is None and waves[1]["usageUnknownCalls"] == 1
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_native_liveness_journey(tmp_path, monkeypatch):
    """A stalled writer resumes once. Quiet planning can recover repeatedly without owner intervention."""
    from contextlib import ExitStack
    from types import SimpleNamespace
    from seldon.shared import inference, processes, providers
    from seldon.lead2.build import build_brief
    from seldon.lead2.common import chat

    home = tmp_path / "native"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    provider_script = home / "provider.py"
    provider_script.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "if 'model_reasoning_summary=\"detailed\"' in sys.argv:\n"
        " print('Unknown field: model_reasoning_summary', file=sys.stderr)\n"
        " raise SystemExit(2)\n"
        "thread = 'cee7ba47-baef-4134-85b4-cd2358eb1de0'\n"
        "def send(**event): print(json.dumps(event), flush=True)\n"
        "send(type='thread.started', thread_id=thread)\n"
        "log = Path(os.environ['CODEX_HOME']) / 'sessions' / ('rollout-' + thread + '.jsonl')\n"
        "log.parent.mkdir(exist_ok=True)\n"
        "def usage(fresh):\n"
        " total = {'input_tokens': fresh + 18, 'cached_input_tokens': 20, 'output_tokens': 2}\n"
        " log.write_text(json.dumps({'payload': {'type':'token_count', "
        "'info':{'total_token_usage':total}}}, separators=(',', ':')) + '\\n')\n"
        "if 'resume' not in sys.argv:\n"
        " usage(12)\n"
        " for _ in range(12):\n"
        "  print('plain output', file=sys.stderr, flush=True)\n"
        "  time.sleep(.22)\n"
        "else:\n"
        " assert sys.argv[sys.argv.index('resume') + 1] == thread\n"
        " assert 'Continue.' in sys.stdin.read()\n"
        " for _ in range(7):\n"
        "  send(type='item.completed', item={'type':'reasoning'})\n"
        "  time.sleep(.22)\n"
        " usage(19)\n"
        " send(type='item.completed', item={'type':'agent_message','text':json.dumps(dict(outcome='done'))})\n"
        " send(type='turn.completed')\n", encoding="utf-8")
    setup = {"providers": providers.roles(), "codexCommand": [sys.executable, str(provider_script)],
             "lead2SilenceSeconds": {"build": .9}}
    provider = providers.Provider(tmp_path / "calls", setup, timeout=.1)
    run = Run(tmp_path / "product", tmp_path / "workers", "Build a small tool.", setup, provider, None)
    try:
        from seldon.lead2.build.plain import WORK
        question = build_brief.question("WORK", WORK, "Build the tool.")
        question["execution"]["cwd"] = str(run.project)
        _, answer = inference.call(run.store, provider, question, normalise=build_brief.normalise)
        assert answer["outcome"] == "done"
        first, second = chat.state(run.store, run.store.cursor(), run.project, False)["calls"]
        assert first["frozen"] and not second["frozen"]
        assert [first["freshPlusOutputTokens"], second["freshPlusOutputTokens"]] == [12, 7]
        folders = [Path(row["folder"]) for _, _, row in run.store.records("call_started")]
        initial, resumed = [json.loads((folder / "result.json").read_bytes()) for folder in folders]
        assert initial["reasoningSummaryFallback"]["exitCode"] == 2
        assert b"model_reasoning_summary" in (folders[0] / "summary-rejected-stderr.bin").read_bytes()
        assert resumed["reasoningSummary"] == "unsupported" and "reasoningSummaryFallback" not in resumed
        assert b'"reasoning"' in (folders[1] / "stdout.bin").read_bytes()
        hits = [row for _, _, row in run.store.records("rule_hit")]
        assert {row["ruleId"]: (row["itemId"], row["next"]) for row in hits} == {
            "provider-summary-unsupported": (first["attempt"], "retry-without-summary-setting"),
            "provider-silence": (first["attempt"], "resume-provider-thread"),
        }
        assert len(hits) == 2

        # Replay quiet thinking against the native event monitor without sleeping.
        now = 0
        turns = iter([(240, _align3_understanding()), *[(1500, expansion())] * 3])

        def stream(args, cwd, timeout, env, stdin, output_dir, silence_window, watch, native_events):
            nonlocal now
            delay, answer = next(turns)
            control = dict(quiescenceVerified=True, payloadReleased=True)
            with ExitStack() as files:
                streams = [files.enter_context((output_dir / name).open("wb", buffering=0))
                           for name in ("stdout.bin", "stderr.bin")]
                poll = processes._quiet_watch(files, streams, timeout, silence_window, watch, native_events)
                now += delay
                if cause := poll():
                    error = subprocess.TimeoutExpired(args, timeout)
                    error.process_control = dict(control, timeoutReason=cause)
                    raise error
                message = dict(type="agent_message", text=json.dumps(dict(answer=answer)))
                data = (json.dumps(dict(type="item.completed", item=message)) + '\n{"type":"turn.completed"}\n')
                streams[0].write(data.encode())
                return SimpleNamespace(stdout=data.encode(), stderr=b"", returncode=0, process_control=control)

        monkeypatch.setattr(processes, "time", SimpleNamespace(monotonic=lambda: now))
        monkeypatch.setattr(processes, "_run_process", stream)
        _align3_enter_expand(run)
        assert _align3_offer(run)["subject"]["alignStage"] == "expand"
        calls = chat.state(run.store, run.store.cursor(), run.project, False)["calls"]
        assert [row["frozen"] for row in calls if row["kind"] == "LEAD2-ALIGN"] == [False, True, True, False]

        turns = iter([*[(2000, _align3_understanding())] * 3, (1, _align3_understanding())])
        with closing(Run(tmp_path / "quiet", tmp_path / "retry", "Build a tool.", setup, provider, None)) as quiet:
            pause = quiet.run()
            assert pause.state == "ALIGN" and pause.failure and not pause.decision
            assert quiet.store.records("rule_hit")[-1][2]["next"] == "pause"
        with closing(Run.reopen(tmp_path / "quiet", provider, None)) as resumed:
            assert resumed.run().state == "A"
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_copilot_recovers_on_the_same_session(tmp_path, monkeypatch):
    """A native-shaped Copilot process resumes the same question without losing the run.

    The Codex journeys miss Copilot's structured status and JSONL schema contract. A valid
    tool preamble must not be mistaken for a valid final answer.
    """
    from seldon.lead2.build import build_brief
    from seldon.shared import inference, providers

    native = tmp_path / "copilot.py"
    native.write_text(
        """
import json, sys
from pathlib import Path
def flag(name):
    return sys.argv[sys.argv.index(name) + 1]
def send(kind, **data):
    print(json.dumps({"type": kind, "data": data}), flush=True)
resuming = "--resume" in sys.argv
thread = flag("--resume" if resuming else "--session-id")
stdin = sys.stdin.read()
assert "x" * 35000 in stdin and "Required JSON schema" in stdin
assert Path(flag("-C")) == Path.cwd()
assert flag("--model") == "fusion" and "--reasoning-effort" not in sys.argv
assert flag("--auto-tier") == "intelligence"
record = Path("copilot-session")
if resuming:
    assert record.read_text() == thread
    send("session.resume", sessionId=thread)
else:
    assert not record.exists()
    record.write_text(thread)
    send("session.start", sessionId=thread)
turns = Path("attempts")
attempt = turns.stat().st_size if turns.exists() else 0
turns.write_bytes(b"x" * (attempt + 1))
failures = [(401, "Not logged in"), (429, "Account capacity exhausted"),
            (403, "Account policy denies access; no usage limit applies")]
if attempt < len(failures):
    code, message = failures[attempt]
    send("session.error", statusCode=code, message=message)
    print("Private path must not appear in chat", file=sys.stderr)
    sys.exit(1)
send("assistant.message", content='{"outcome": "done"}', toolRequests=[{"name": "read"}])
if attempt == len(failures):
    send("assistant.message", content='{"outcome": 23}')
    sys.exit(0)
assert "answer.outcome: expected string" in stdin
send("assistant.usage", model="gpt-6.1-terra", inputTokens=12, outputTokens=4, cacheReadTokens=3)
final = '{"outcome": "done"}'
final = chr(96) * 3 + "json\\n" + final + "\\n" + chr(96) * 3
send("assistant.message", content=final, outputTokens=4)
print(json.dumps({"type": "result", "sessionId": thread, "exitCode": 0, "usage": {"premiumRequests": 1}}))
""",
        encoding="utf-8",
    )
    monkeypatch.delenv("SELDON_COPILOT_MODEL", raising=False)
    monkeypatch.delenv("SELDON_PROVIDER_BUILDER", raising=False)
    monkeypatch.setenv("SELDON_COPILOT_BUILD_MODEL", "fusion:intelligence")
    monkeypatch.setattr(providers.copilot, "executable", lambda node: [sys.executable, str(native)])
    setup = {"providers": providers.roles("copilot")}
    project = tmp_path / "product"
    provider = providers.Provider(tmp_path / "calls", setup)
    from seldon.shared.schema import obj

    fields = {"outcome": {"type": "string"}}
    question = build_brief.question("WORK", obj(**fields), "Build the tool.", seed="x" * 35000)
    question["execution"]["cwd"] = str(project)
    run = Run(project, tmp_path / "workers", "Build the tool.", setup, provider, None)
    try:
        for fault in ("auth", "quota", "denied"):
            with pytest.raises(providers.ProviderFailure) as paused:
                inference.call(run.store, provider, question)
            assert not paused.value.transient and paused.value.cleanup_verified
            assert paused.value.quota == (fault == "quota")
            assert paused.value.pause_reason == {
                "auth": "Copilot sign-in required. Not logged in",
                "quota": "Copilot paused. Account capacity exhausted",
                "denied": "Copilot denied the request: Account policy denies access; no usage limit applies",
            }[fault]
            run.close()
            run = Run.reopen(project, provider, None)
        _, answer = inference.call(run.store, provider, question)
        assert answer == {"outcome": "done"}
        [success] = [row for _, _, row in run.store.records("lead2_call_metric") if row.get("usage")]
        assert success["usage"] == {"fresh_input_tokens": 9, "cached_input_tokens": 3, "output_tokens": 4}
        folder = Path(run.store.records("call_started")[-1][2]["folder"])
        receipt = json.loads((folder / "result.json").read_bytes())
        assert receipt["nativeUsage"] == {"premiumRequests": 1}
        assert receipt["autoTier"] == "intelligence"
        assert receipt["routedModel"] == "gpt-6.1-terra"
        replies = [row for _, _, row in run.store.records("provider_reply")]
        first_reply, corrected = replies
        assert first_reply["schemaErrors"] and corrected["schemaCorrection"]
        assert not corrected["schemaErrors"]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_cli_model_choice_applies_to_next_provider(tmp_path, monkeypatch, capsys):
    """A setup matching the planner default used to leave review on a different tier.

    A builder-only receipt misses the actual arguments on spec and review, and a route
    attributed to the wrong role when the owner changes settings mid-call.
    """
    from seldon.lead2.build import build_brief
    from seldon.lead2.pages import status_page
    from seldon.shared import frontdoor, inference, model_settings, provider_catalog, providers
    from seldon.shared.schema import TEXT, obj

    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "status"))
    native = tmp_path / "native.py"
    native.write_text(r"""
import json, os, sys
profile = sys.argv[1]
assert "--resume" not in sys.argv
def send(**value):
    print(json.dumps(value), flush=True)
if "--version" in sys.argv:
    print("Fake provider 1")
    sys.exit()
if probes := os.getenv("TEST_SIGN_IN"):
    import time
    from pathlib import Path
    here = Path(probes)
    (here / profile).touch()
    while not all((here / tool).exists() for tool in ("codex", "claude", "copilot")):
        time.sleep(0.02)
if "login" in sys.argv:
    sys.exit(int(bool(os.getenv("TEST_SIGNED_OUT"))))
if "--headless" in sys.argv:
    stream = sys.stdin.buffer
    while header := stream.readline():
        stream.readline()
        request = json.loads(stream.read(int(header.split(b":")[1])))
        if request["method"] == "auth.getStatus":
            result = dict(isAuthenticated=not os.getenv("TEST_SIGNED_OUT"))
        else:
            assert request["method"] == "models.list"
            result = dict(models=[dict(id="gpt-6.1-terra", supportedReasoningEfforts=["medium"])])
        data = json.dumps(dict(id=request["id"], result=result)).encode()
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        sys.stdout.buffer.flush()
    sys.exit()
if "auth" in sys.argv:
    send(loggedIn=False)
    sys.exit()
if "app-server" in sys.argv:
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        if request["method"] == "account/read":
            result = {"account": {"type": "chatgpt"}}
        elif request["method"] == "model/list":
            result = {"data": [{"model": "gpt-6.1-sol", "supportedReasoningEfforts":
                                [{"reasoningEffort": "medium"}]}]}
        else:
            result = {}
        send(jsonrpc="2.0", id=request["id"], result=result)
    sys.exit()
if os.getenv("TEST_SELDON_QUOTA") and profile == "copilot":
    send(type="session.error", data={"statusCode": 429, "message": "Account capacity exhausted"})
    sys.exit(1)
elif profile == "copilot":
    send(type="session.start", data={"sessionId": sys.argv[sys.argv.index("--session-id") + 1]})
    model = sys.argv[sys.argv.index("--model") + 1]
    if model == "fusion":
        assert "--reasoning-effort" not in sys.argv
        label = sys.argv[sys.argv.index("--auto-tier") + 1]
        model = "routed-planner"
    else:
        label = sys.argv[sys.argv.index("--reasoning-effort") + 1]
    send(type="model.call_start", data={"model": model})
    send(type="assistant.message", data={"content": json.dumps({"label": label})})
else:
    send(type="thread.started", thread_id="codex-thread")
    send(type="turn.started")
    send(type="item.completed", item={"type":"agent_message","text":'{"label":"codex"}'})
    send(type="turn.completed")
""", encoding="utf-8")
    setup = dict(providers=providers.roles(), claudeCommand=[sys.executable, str(native), "claude"],
                 codexCommand=[sys.executable, str(native), "codex"],
                 copilotCommand=[sys.executable, str(native), "copilot"])
    fusion = dict(provider="copilot", model="fusion:intelligence", effort="high")
    setup["providers"]["planner"].update(fusion)
    setup["providers"]["reviewer"].update(fusion, model="fusion:balance")
    observed = provider_catalog.discover({**setup, "copilotCommand": None,
                                          "claudeCommand": [sys.executable, str(native), "claude"]})
    assert observed["codex"]["models"] == {"gpt-6.1-sol": ["medium"]}
    assert not observed["copilot"]["installed"]
    assert observed["claude"]["installed"] and not observed["claude"]["signedIn"]
    assert observed["claude"]["hint"] and not observed["claude"]["models"]
    monkeypatch.setattr(providers, "setup_facts", lambda: setup.copy())
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    monkeypatch.setattr(status_page, "links", lambda _: {"statusPage": "http://127.0.0.1:12345/read-only/"})
    project = tmp_path / "product"

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["seldon", *args])
        frontdoor.main()
        return json.loads(capsys.readouterr().out)

    # Each sign-in command waits for the other two to start before reporting its status.
    probes = tmp_path / "sign-in"
    probes.mkdir()
    with monkeypatch.context() as start:
        start.setenv("TEST_SIGN_IN", str(probes))
        initial = cli("start", "Share a small local roster.", "--folder", str(project))
    assert initial["statusPage"].endswith("/read-only/")
    assert not initial["waitingFor"]
    available = cli("models", str(project))
    assert set(available["catalog"]) == {"codex", "copilot"}
    assert available["choices"]["planner"] == fusion
    with frontdoor.opened(project, readonly=True) as store:
        assert not store.records("user_words") and not store.records("decision_request")
        assert set(store.records("provider_setup")[0][2]["versions"]) == {"codex", "copilot"}
    picked = {"provider": "codex", "model": "gpt-6.1-sol", "effort": "medium"}
    copilot = {"provider": "copilot", "model": "gpt-6.1-terra", "effort": "medium"}
    cli("models", str(project), "--set", json.dumps(dict(planner=picked, builder=copilot, checker=copilot)))
    side = frontdoor.side(project)
    provider = providers.Provider(side / "calls", setup)
    run = Run.reopen(project, provider, lambda _: frontdoor.read_answer(side / "answer.json"))
    try:
        assert not run.store.records("attempt") and len(run.store.records("provider_setup")) == 2
        question = build_brief.question("WORK", obj(label=TEXT), "Return your provider label.")
        question["execution"]["cwd"] = str(project)
        planner = {**question, "kind": "LEAD2-STEER", "execution": {}}
        assert inference.call(run.store, provider, planner)[1]["label"] == "codex"
        # A next-call check alone missed the stale selection returned during WORK.
        class DuringBuild:
            def invoke(self, current, started):
                def change(folder):
                    started(folder)
                    saved = cli("models", str(project), "--set", json.dumps(dict(builder=picked)))
                    assert saved["selected"]["builder"] == saved["choices"]["builder"] == picked
                return provider.invoke(current, change)

        source, actual = inference.call(run.store, DuringBuild(), question)
        assert actual["label"] == "medium"
        attempt = run.store.read(source)["attempt"]
        question["execution"]["session"] = next(row["session"] for _, _, row in run.store.records("call_session")
                                                 if row["attempt"] == attempt)
        assert inference.call(run.store, provider, question)[1]["label"] == "codex"
        assert [row["provider"]["provider"] for _, _, row in run.store.records("attempt")] == [
            "codex", "copilot", "codex"]
        cli("models", str(project), "--set", json.dumps(dict(planner=fusion)))
        for kind in ("LEAD2-SPEC", "REVIEW"):
            assert inference.call(run.store, provider, {**planner, "kind": kind})[1]["label"] == "intelligence"
        from seldon.lead2.pages.status_read import status
        from seldon.shared.owner_card_views import offer, compact

        routes = status(run.store)["timeCost"]["routes"]
        assert "fusion:intelligence → routed-planner" in routes["planner"]
        assert "gpt-6.1-terra" in routes["builder"] and "checker" not in routes
        assert cli("models", str(project))["routes"] == routes
        cli("models", str(project), "--set", json.dumps(dict(planner=copilot)))
        monkeypatch.setenv("TEST_SELDON_QUOTA", "1")
        run.run()
        paused = frontdoor.state(project)["waitingFor"]
        assert paused["gate"] == model_settings.GATE
        request = paused["request"]
        card = offer(run.store, str(project), request, run.store.read(request))
        assert card["modelSetup"]["routes"] == routes
        assert all(o["id"] != "other" for o in compact(card)["groups"][0]["options"])
        assert routes["planner"] in compact(card)["overview"]
        assert "planner reached its usage limit" in paused["ask"]["delta"]
        assert [row["id"] for row in paused["ask"]["groups"][0]["options"]] == [
            "recommended", "wait", "other"]
    finally:
        run.close()
    from seldon.shared.decisions import Waiting
    with closing(Run.reopen(project, None, lambda item: dict(
            request=item["request"], replyId="effort", words="Use standard effort."))) as pending:
        with pytest.raises(Waiting):
            model_settings.accept(pending.store, pending.user)
        assert "medium" in frontdoor.state(project)["reason"]

    # Losing sign-in after a successful start must not reuse cached access or a saved preference.
    monkeypatch.setenv("TEST_SIGNED_OUT", "1")
    second = tmp_path / "next"
    next_run = cli("start", "Start a second roster.", "--folder", str(second))
    waiting = next_run["waitingFor"]
    assert waiting["gate"] == model_settings.GATE and not waiting["ask"]["modelSetup"]["catalog"]
    assert all(command in waiting["ask"]["delta"] for command in provider_catalog.LOGIN.values())
    with closing(Run.reopen(second, None, lambda item: dict(request=item["request"], replyId="retry",
            selections=[dict(groupId="round", optionId="retry")]))) as pending:
        assert not pending.store.records("attempt") and not pending.store.records("provider_setup")
        monkeypatch.delenv("TEST_SIGNED_OUT")
        assert pending.step() == "ALIGN" and not pending.store.cursor().decision
        assert cli("models", str(second))["choices"]["planner"] == fusion


@pytest.mark.fast
@pytest.mark.parametrize("loose_answer", [False, True], ids=["button", "repeat"])
def test_fresh_lead_reviewed_spec_journey(tmp_path, monkeypatch, loose_answer):
    """A stale reply cannot approve a new vision or undo a review repair before B.

    The graph-only journey bypasses kickoff, the provider, displayed options and bind-on-reopen.
    It cannot catch early approval, lost option context, or a trace gap stalling B.
    A review button applies its own edit before B, even when two labels match.
    Approving an amended acceptance rule must get a fresh review before B can offer it.
    The fault twin rephrases the same blocker with a fresh ID. The planner's equivalence verdict
    moves it to the B offer instead of sending another review call, even after reopening.
    """
    import asyncio

    from seldon.shared import decisions, frontdoor
    from seldon.lead2.store import SpecStore
    from seldon.lead2.common.views import render_person
    from seldon.shared.providers import render_question


    dream = "Let volunteers share the coat check. Keep receipts usable when the tablet restarts."
    other = ("A volunteer can also hand off to the next shift while a coat is still out. "
             "I'll check the physical label printer later.")
    calls = []
    delivery = "Check in and recover a coat"
    card_case = not loose_answer
    build_order = [delivery]
    demos = ["delivery-1"]
    draft = {"build_order": [dict(outcome="Check in and recover a coat", stories=[])]}
    access = [{"need": "Desk tablet", "supplier": "Volunteer lead", "deferred": False},
              {"id": "field-venue-printer", "need": "Check the label printer at the venue.",
               "supplier": "the venue printer", "stand_in": "Print to a local PDF.", "deferred": True}]
    qualification = "Approve, only if the CSV includes each correction reason."
    amendment = dict(result="An export lists each outstanding claim and correction reason",
                     not_met_if="The CSV omits any correction reason.")
    amended_review = "Reviewed the amended acceptance rule."
    review_question = "Where can people claim their coat?"

    def add(name, kind, **body):
        return {"op": "add", "name": name, "node": {"kind": kind, **body}}

    def link(source, target):
        return {"op": "link", "source": source, "target": target}

    def flat(edits):
        fields = {"person": [], "story": [], "promise": [], "design": [], "interface": [],
                  "check": [], "walk": [], "retire": [], "link": [], "unlink": []}
        links = {}
        for edit in edits:
            if edit["op"] in ("link", "unlink"):
                links.setdefault((edit["op"], edit["source"]), []).append(edit["target"])
            elif edit["op"] == "retire":
                fields["retire"].append(edit["id"])
            else:
                node = edit["node"].copy()
                fields[node.pop("kind")].append({"ref": edit.get("name") or edit["id"], **node})
        for (op, source), targets in links.items():
            fields[op].append(dict(source=source, targets=targets))
        return fields

    def material_question(question, label):
        return dict(question=question, recommended=label, recommended_means="Show the same record",
                    alternative="Use a separate list", alternative_means="Keep a local log")

    def fill(story):
        return [
            add("receipt", "promise", action="Claim a coat after restart",
                result="The receipt still finds it", not_met_if="A restart loses the receipt"),
            add("storage", "design",
                decision="Claim storage module: save the claim before showing the receipt",
                reason="Durability", words=other),
            add("claims", "interface", contract="Claim identity persists across shifts and restarts."),
            add("restart", "check", action="Claim restart test: restart after allocating a claim",
                expected="Claim is retrievable"),
            add("handoff", "walk", scenario="Two volunteers see an outstanding claim",
                interruption="The first shift signs out before return"),
            link(story, "$receipt"), link("$receipt", "$storage"), link("$storage", "$claims"),
            link("$claims", "$restart"),
        ]

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        calls.append(kind)
        pending = [q["schema"]]
        while pending:
            field = pending.pop()
            assert not {"anyOf", "oneOf", "allOf", "$ref"} & field.keys()
            pending.extend(field.get("properties", {}).values())
            if "items" in field:
                pending.append(field["items"])
        proposal = facts["Current proposal"]
        prompt, _ = render_question(q)
        assert facts["Owner's words"] == dream and prompt.startswith(dream)
        words = SpecStore(run.store).snapshot().graph.nodes
        assert all(ref not in prompt for ref in words)
        story = next((line.split("]")[0][1:] for line in proposal.splitlines()
                      if '"kind":"story"' in line and "Two shifts share" in line), None)
        if kind == "LEAD2-ALIGN":
            if expanding(q):
                return json.dumps({"answer": expansion()})
            count = calls.count(kind)
            edits, role_refs, sources = [], ["desk"], ["brief"]
            if count == 1:
                edits = [add("desk", "person", role="Volunteer"),
                         add("shift", "person", role="Incoming shift")]
                edits.append(add("handoff", "story", story="Two shifts share and recover outstanding claims"))
                story = "handoff"
                if loose_answer:
                    role_refs.append(story)  # A redundant self-link is discarded before the batch is applied.
            else:
                owner_reply = "Share a live list" if count == 2 else other
                assert facts["Owner's chosen size"] == ("medium" if loose_answer else "small")
                assert facts["Earlier replies"].count(owner_reply) == 1
                if card_case and count == 2:
                    assert any("Keep the last count while Wi-Fi is down." in row
                               for row in facts["Recorded product answers"].values())
                assert any("Share a live list" in row for row in facts["Recorded product answers"].values())
                sources += [block.splitlines()[0] for block in facts["Earlier replies"].split("\n\n")]
                role_refs = []
            questions = [
                material_question("Which list do volunteers use?", "Share a live list"),
                material_question("What if the first shift leaves early?", "Keep the claim open"),
                material_question("How should an interrupted claim look?", "Show the outstanding claim"),
            ]
            edits.extend(link(ref, story) for ref in role_refs + sources)
            rows = flat(edits)
            answer = dict(reason="A volunteer checks in a coat, hands off the claim, then retrieves it.",
                          **{kind: rows[kind] for kind in ("person", "story", "retire", "link", "unlink")},
                          questions=[] if count == 3 else [questions[count - 1]],
                          concerns=[dict(question="q1", disposition="assume", why="Keep claims until pickup.")]
                          if count == 2 else [],
                          product_name="Coat desk", size="micro", size_reason="One coat desk")
            if count == 1 and loose_answer:
                return json.dumps({**understanding(answer), "build_order": draft["build_order"]})
        elif kind == "LEAD2-STACK":
            revising = calls.count(kind) == 2
            if revising:
                assert "Use PostgreSQL" in facts["Earlier replies"]
                assert "Keep claims in a local database" in str(facts["Previous stack"])
            choice = "Use PostgreSQL for claims" if revising else "Keep claims in a local database"
            answer = dict(reason="Keep claims available offline",
                          revisions=[dict(before="Local database", after="PostgreSQL",
                                          why="Use the shop server", needs_choice=False)] if revising else [],
                          stack=[dict(ref="database", decision=choice,
                                      reason="Reopen claims without internet", words=dream)],
                          questions=[dict(question="Which database should we use?", recommended="SQLite",
                                          recommended_means="Store on the desk tablet", alternative="Use PostgreSQL",
                                          alternative_means="Use the existing shop server")]
                          if loose_answer and not revising else [])
        elif kind == "LEAD2-SPEC":
            assert "Use a separate list" not in proposal
            if condition := facts.get("B condition"):
                assert condition == qualification
                export = next(line.split("]")[0][1:] for line in proposal.splitlines()
                              if "An export lists each outstanding claim" in line)
                patch = [dict(ref=export, **amendment)]
                return json.dumps({"answer": dict(reason="Preserve the correction reason",
                                                   story_edits=patch, retire=[story], build_order=[])})
            assert any("Share a live list" in row for row in facts["Owner-settled choices"])
            if loose_answer:
                assert "Use PostgreSQL for claims" in proposal
            edits = fill(story) + [link("$receipt", "$handoff")]
            role = next(line.split("]")[0][1:] for line in proposal.splitlines() if "Volunteer" in line)
            if loose_answer:
                edits.extend([add("setup", "story", story="A replacement tablet can recover an open claim"),
                          link("brief", "setup"), link(role, "setup"), link("setup", "$receipt"),
                          add("queue", "story", story="An incoming volunteer sees the pickup queue"),
                          link("brief", "queue"), link(role, "queue"),
                          add("handover", "story",
                              story="An incoming volunteer can find the handover note"),
                          link("brief", "handover"), link(role, "handover"),
                          add("lost", "story", story="A volunteer can look for a lost claim"),
                          link("brief", "lost"), link(role, "lost")])
            order = [{**draft["build_order"][0], "stories": [story, *(
                row["ref"] for row in flat(edits)["story"] if row["ref"] != story)]}]
            if loose_answer:
                order[0]["stories"].append("unknown-story")
            answer = dict(reason="Specify the complete handoff", **flat(edits), build_order=order,
                          screens=[dict(id="main", stories=[story],
                                        html="<main><h1>Pickup queue</h1><p>3 coats waiting</p></main>")],
                          screen_css="h1{color:var(--ink)}",
                          mockups=[dict(id="queue", label="Queue first", means="Show handoffs at the top",
                                        css="--ink:black;"),
                                   dict(id="lookup", label="Lookup first", means="Lead with receipt lookup",
                                        css="--ink:navy;"),
                                   dict(id="board", label="Board", means="Use a board",
                                        css="--ink:maroon;")],
                          access=access if calls.count(kind) == 1 else [])
            for line in proposal.splitlines():
                if '"owner_choice":false' in line and line.startswith("["):
                    ref, body = line[1:].split("] ", 1)
                    locked = json.loads(body)
                    answer["design"].append({"ref": ref, **{key: locked[key]
                        for key in ("decision", "reason", "words")}})
                    break
            for row in answer["story"]:
                row.update(core_job=True, core_job_why="An open claim would be lost.",
                           nice=False, nice_why="A volunteer needs this during the shift.")
            if "She asked you to choose the look" in facts:
                answer = {key: [] for key, value in answer.items() if isinstance(value, list)}
                answer.update(reason="Pick the look", pick=dict(id="lookup", reason="Lookup is the desk's busiest job."))
        else:
            assert kind == "REVIEW"
            assert [row["outcome"] for row in facts["Proposed build order"]] == build_order
            assert facts["Proposed access needs"] == access
            assert other in facts["Earlier replies"] and "A restart loses the receipt" in proposal
            if amendment["not_met_if"] in proposal:
                assert amendment["result"] in proposal
                assert "Focus on this unresolved issue" not in facts
                return json.dumps(dict(reason="Check the new acceptance rule", findings=amended_review,
                    finding_id="undo", unresolved_issue="Undo can erase the correction reason.",
                    retry=[dict(id="undo", different=False, reason="No further example.", owner_need="",
                                environment_bound=False)],
                    cannot_complete=[dict(id="trace", reason="Review storage is unavailable.", owner_need="",
                                          environment_bound=False)]))
            if calls.count(kind) > 1:
                gaps = facts["Missing proof links"]
                earlier_finding = ("Link the pickup queue to the export." if calls.count(kind) == 2
                                   else "The export still needs a pickup queue reference.")
                assert facts["Focus on this unresolved issue"] == earlier_finding
                assert any("pickup queue" in gap for gap in gaps)
                assert "An export lists each outstanding claim" in proposal
                return json.dumps({"answer": dict(reason="Link the queue", findings="One story gap remains.",
                    unresolved_issue="The export still needs a pickup queue reference.",
                    finding_id="handover-link", same_as_previous=True,
                    cannot_complete=[dict(id="pickup-export", reason=earlier_finding, owner_need="",
                                          environment_bound=False)])})
            walk = next(line.split("]")[0][1:] for line in proposal.splitlines() if '"kind":"walk"' in line)
            edits = [{"op": "amend", "id": walk, "node": {
                "kind": "walk", "scenario": "Two volunteers recover a claim and return the coat",
                "interruption": "Restart the tablet before the second shift scans the receipt",
            }}]
            promise = next(line for line in proposal.splitlines() if '"kind":"promise"' in line)
            ref, body = promise.split("] ", 1)
            node = json.loads(body)
            design = next(line.split("]")[0][1:] for line in proposal.splitlines()
                          if "Claim storage module" in line)
            if loose_answer:
                node["result"] = "The next shift finds the same outstanding coat after restart"
                edits.append({"op": "amend", "id": ref[1:], "node": node})
                edits.extend([add("export", "promise", action="Export outstanding claims",
                                  result="An export lists each outstanding claim",
                                  not_met_if="A claim is absent"),
                              link(story, "export"), link(design, walk)])
            else:
                node["result"] = "The receipt still finds it after a restart"
                edits.append({"op": "amend", "id": ref[1:], "node": node})
                for format_, label in (("print", "export"), ("screen", "screen"), ("CSV", "csv")):
                    edits.extend([add(label, "promise", action=f"Open the claims {format_} output",
                                      result=f"Claims {format_} — pickup time and claim ID, {format_} rows",
                                      not_met_if="An outstanding claim is omitted"), link(story, label)])
                edits.append({**link(ref[1:], design), "op": "unlink"})
            edits.append(link(ref[1:], walk))
            role = next(line.split("]")[0][1:] for line in proposal.splitlines() if "Incoming shift" in line)
            edits.append(link(role, story))
            answer = dict(reason="Exercise the original restart constraint", build_order=[], questions=[],
                          findings="The walk misses a tablet restart while the claim is still out.",
                          unresolved_issue="Link the pickup queue to the export." if loose_answer else "",
                          finding_id="pickup-export" if loose_answer else "",
                          replaces=[{"source": ref[1:], "targets": ["export"] if loose_answer
                                     else ["export", "screen", "csv"]}],
                          **flat(edits))
            if card_case:
                answer["questions"] = [dict(id="claim-desk", question=review_question,
                                            recommended_id="original", alternative_id="either", recommended="Local",
                                            recommended_means="Keep claims at their original desk.",
                                            alternative="Local",
                                            alternative_means="Let both desks claim coats."),
                                       dict(id="format", question="Keep the receipt format?",
                                            recommended_id="keep", recommended="Keep it",
                                            recommended_means="Use the existing receipt.",
                                            alternative_id="large", alternative="Large print",
                                            alternative_means="Add a large print receipt.")]
                options = (("original", "at the original desk"), ("either", "at either desk"))
                answer["option_promise"] = [
                    dict(option_id=option, ref=ref[1:], title="", action=node["action"],
                         result=f"The receipt still finds it {place} after a restart", not_met_if=node["not_met_if"])
                    for option, place in options
                ] + [dict(option_id="large", ref="large", title="", action="Print the receipt",
                          result="Receipt uses large print", not_met_if="Only small print is available")]
        fields = q["schema"]["properties"]["answer"]["properties"]
        if "map" in fields:
            mapped = None
            if card_case:
                prior = facts.get("Product understanding", {}).get("walks", {}).get("roles", [])
                roles = {row["label"]: row["id"] for row in prior}
                mapped = card_map(roles.get("Volunteer", "desk"), roles.get("Incoming shift", "shift"))
                mapped["outOfScope"].append({"id": "private", "label": "C:/private/venue.txt"})
                answer.update(in_scope=["Volunteers share a live list"], uses=["Plan desk shifts using the live list"])
            answer = understanding(answer, mapped=mapped)
        if "delivery_prices" in fields:
            answer["delivery_prices"] = [
                {"story": story, "price": {"text": "One local restart check", "estimated": True}}]
        return json.dumps({"answer": answer})

    class Planner:
        previous = None

        def invoke(self, question, _):
            if question["execution"]["session"]:
                assert question["execution"]["session"] == "coat-planner"
                # A link from a non-plan source is provenance and is normalised away; only the owner is asked about.
                assert "owner_person" in question["prompt"] and "unknown-claim" not in question["prompt"]
                return json.dumps({"answer": {
                    "changes": [{"field": "owner_person", "id": "owner_person", "value": None}],
                    "correction_note": "Left the owner empty: they are not a named person.",
                }}), "coat-planner"
            raw = provider(question)
            if loose_answer and calls == ["LEAD2-ALIGN"]:
                self.previous = json.loads(raw)
                self.previous["owner_person"] = "nobody-named"
                self.previous["link"].append({"source": "unknown-claim", "targets": ["desk"]})
                return json.dumps(self.previous), "coat-planner"
            return raw, "coat-planner"

    product = tmp_path / "product"
    with monkeypatch.context() as scoped:
        from seldon.lead2.pages import status_page

        scoped.setattr(frontdoor, "spawn", frontdoor.state)
        scoped.setattr(status_page, "links", lambda _: {})
        if card_case:
            scoped.setenv("SELDON_ON", "cards,card-buttons")
        started = asyncio.run(frontdoor.server(lambda: {
            "scriptedUser": True, "userOrigin": "scripted journey",
        }).call_tool("start", {"dream": dream, "folder": str(product)}))
        assert not started.is_error, started
    run = Run.reopen(product, Planner(), None)
    run.user = lambda _: (_ for _ in ()).throw(decisions.Waiting())
    initial_commit = run.store.cursor().candidate
    try:
        def reply(name, *selected, words=None):
            displayed = frontdoor.state(product)["waitingFor"]
            envelope = {"request": displayed["request"], "replyId": name,
                        "selections": [dict(groupId=key, optionId=option, **extra)
                                       for key, option, extra in selected]}
            if words is not None:
                # Use the chat tool to prove that grouped ingress preserves both selection and exact words.
                side = frontdoor.side(product)
                side.mkdir(exist_ok=True)
                if card_case and name == "list":
                    sent = card_tool("answer", run=str(product), **envelope, words=words)
                    assert sent["status"] == "submitted"
                    run.user = lambda request: owner_cards.deliver(run.store, request)
                    return displayed
                result = asyncio.run(frontdoor.server().call_tool(
                    "answer", {"run": str(product), **envelope, "words": words},
                ))
                assert not result.is_error, result
                if name == "list":
                    returned = result.structured_content or json.loads(result.content[0].text)
                    assert returned["waitingFor"] is None and "The planner is working on round" in returned["reason"]
                run.user = lambda request: frontdoor.delivery(product, request)
            else:
                run.user = lambda _: envelope
            return displayed

        assert run.step() == "A"
        spec = SpecStore(run.store)
        assert not spec.pins()  # Planner recommended alignment in the first round.
        initial_picks = (("q1", "o1", {}), ("size", "medium" if loose_answer else "small", {}))
        if card_case:
            from seldon.lead2.pages.status_read import status as read_pane
            from seldon.shared import owner_cards

            with monkeypatch.context() as scoped:
                scoped.setenv("SELDON_ON", "cards,card-buttons")
                scoped.setenv("SELDON_HOME", str(tmp_path / "settings"))
                app = frontdoor.server()

                def card_tool(name, **kwargs):
                    result = asyncio.run(app.call_tool(name, kwargs))
                    assert not result.is_error
                    return result.structured_content

                before = card_tool("state", run=str(product), full_spec=True)
                offer = before["card"]
                assert offer["kind"] == "map" and offer["mapView"]["gaps"][0]["id"] == "offline"
                pane_map = read_pane(run.store)["understanding"]
                assert pane_map["outOfScope"] == [row["label"] for row in offer["mapView"]["outOfScope"]]
                assert pane_map["outOfScope"] == ["Payments", "[local reference]"]
                before_layout = run.store.records()
                assert card_tool("card_layout", run=offer["run"], layout="four") == {"layout": "four"}
                assert card_tool("state", run=offer["run"])["living"]["layout"] == "four"
                assert run.store.records() == before_layout
                assert not any(g["id"].startswith("tile:") for g in offer["groups"])
                assert card_tool("state", run=offer["run"])["card"]["request"] == offer["request"]
                assert run.store.records() == before_layout
            first = reply("list", *initial_picks,
                          ("gap:offline", "other", {"text": "Keep the last count while Wi-Fi is down."}),
                          ("round", "other", {"text": "Share a live list"}), words="Share a live list")
        else:
            first = reply("list", *initial_picks, words="Share a live list")
        assert first["ask"]["groups"][0]["options"][-1]["label"] == "Other"
        assert [o["label"] for o in first["ask"]["groups"][0]["options"]] == [
            "Share a live list", "Use a separate list", "Other"]
        assert first["ask"]["delta"].startswith("A volunteer checks in a coat")
        assert sum(g["id"] == "size" for g in first["ask"]["groups"]) == 1
        assert "build_order" not in run.store.read(run.store.cursor().vision)["answer"]
        if loose_answer:
            assert run.store.records("lead2_correction")[-1][2]["note"] == (
                "Left the owner empty: they are not a named person.")
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        second = reply("handoff", ("round", "other", {"text": other}))
        assert all(g["id"] != "size" for g in second["ask"]["groups"])
        stale_user = run.user
        assert run.step() == "ALIGN"  # The simultaneous request for a change must be folded first.
        assert other in render_person(spec)
        assert run.step() == "A"
        run.close()

        run = Run.reopen(product, provider, stale_user)
        spec = SpecStore(run.store)
        with pytest.raises(decisions.Waiting):
            run.step()
        assert not spec.pins()
        approve_alignment(run, lambda option: reply("vision " + option, ("round", option, {})))
        a = frontdoor.state(product)["waitingFor"]
        assert [g["id"] for g in a["ask"]["groups"]] == ["round"]
        assert a["subject"]["size"] == ("medium" if loose_answer else "small")
        assert run.step() == ("L2-STACK" if loose_answer else "L2-SPEC")
        run.close()
        run = Run.reopen(product, provider, stale_user)
        spec = SpecStore(run.store)
        if loose_answer:
            assert run.step() == "L2-STACK"
            with pytest.raises(decisions.Waiting):
                run.step()
            stack = reply("change stack", ("q1", "o2", {}), ("round", "approve", {}))
            stack_options = stack["ask"]["groups"][0]["options"]
            assert stack_options[0]["label"] == "SQLite"
            assert run.step() == "L2-STACK" and run.step() == "L2-STACK"
            stack = reply("stack", ("round", "approve", {}))
            assert stack["gate"] == "Stack" and "Reopen claims without internet" in stack["ask"]["proposal"]
            assert "PostgreSQL" in str(stack["ask"]["changes"])
            assert [g["id"] for g in stack["ask"]["groups"]] == ["round"]
            assert stack["ask"]["proposal"].startswith(stack["ask"]["delta"])
            assert run.step() == "L2-SPEC"
        assert run.step() == "L2-SPEC"
        mockup = reply("visual", ("mockup", "choose", {}))
        assert mockup["gate"] == "Mockups"
        assert run.step() == "L2-SPEC"  # She asked Seldon to choose: the planner picks and says why.
        assert run.step() == "L2-REVIEW"
        approved = run.store.records("lead2_approved_mock")[-1][2]
        assert approved["label"] == "Lookup first" and approved["reason"] == "Lookup is the desk's busiest job."
        assert "Lookup first" in render_person(spec, detailed=True)
        if loose_answer:
            current = frontdoor.state(product, full_spec=True)
            assert current["waitingFor"] is None
            assert "A replacement tablet can recover an open claim" in current["spec"]
        pinned = spec.snapshot(spec.pins()["A"])
        assert pinned.parent == a["subject"]["lead2_revision"]
        assert run.store.read(run.store.cursor().A)["request"] == a["request"]
        assert any(node.get("owner_choice") is False and "Keep the claim open" in node["decision"]
                   for node in pinned.graph.nodes.values())
        assert run.step() == "L2-REVIEW"
        if not loose_answer:
            # A saved keep (empty patch) must not turn the sibling edit into a new planning round.
            choice = reply("where", ("claim-desk", "either", {}), ("format", "keep", {}))
            assert [(o["id"], o["label"]) for o in choice["ask"]["groups"][0]["options"][:2]] == [
                ("original", "Local"), ("either", "Local")]
            assert "at either desk" in choice["ask"]["groups"][0]["options"][1]["means"]
            assert run.step() == "B"
            assert "The receipt still finds it at either desk" in render_person(spec)
            assert "at the original desk" not in render_person(spec)
        else:
            run.close()
            run = Run.reopen(product, provider, stale_user)
            spec = SpecStore(run.store)
            assert run.step() == "B"
        assert run.step() == "B"
        decision = frontdoor.state(product)["waitingFor"]
        details = frontdoor.state(product, full_spec=True)["waitingFor"]
        assert decision["subject"] == details["subject"] and decision["request"] == details["request"]
        assert "Claim restart test" not in str(decision) and delivery in decision["ask"]["overview"]
        offered = details["ask"]["proposal"]
        assert f"Wave 1 · {delivery}" in offered and "Wave 1 · 1." not in offered
        assert "### Demonstrations\nNone selected." in offered
        assert "Desk tablet — Needed for this check · Volunteer lead" in offered
        assert "field-venue-printer: Check the label printer at the venue. — Field check after delivery" in offered
        assert "the venue printer. Local only: Print to a local PDF." in offered
        if loose_answer:
            review = run.store.read(run.store.cursor().review)["answer"]
            note, = run.store.read(run.store.cursor().leadPlan)["open"]
            assert note == review["unresolved_issue"] and offered.count(note) == 1
            assert note in decision["ask"]["proposal"]
        assert "field-1: Desk tablet — Needed for this check · Volunteer lead" in offered
        defaults = offered.split("### Assumptions")[1].split("###")[0]
        assert "Keep the claim open" in defaults and "Wi-Fi" not in defaults
        if not loose_answer:
            for result in ("CSV rows", "print rows", "screen rows"):
                assert f"pickup time and claim ID, {result}" in offered
        assert "### Trace gaps" in offered
        issue = "Feature has no promise linked yet" if loose_answer else "Promise has no design yet"
        assert issue in offered
        if loose_answer:
            assert stack_options[1]["label"] in offered and stack_options[1]["means"] not in offered
            original_graph = spec.snapshot().graph
            original = reply("condition", ("round", "approve", {}), words=qualification)
            assert run.step() == "L2-SPEC" and "B" not in spec.pins()
            assert run.step() == "L2-REVIEW" and "B" not in spec.pins()
            assert run.step() == "B" and run.step() == "B"
            revised = frontdoor.state(product)["waitingFor"]
            assert revised["gate"] == "B" and revised["request"] != original["request"]
            assert revised["subject"]["lead2_revision"] == spec.snapshot().revision
            assert spec.snapshot().graph != original_graph
            assert revised["subject"]["review"] != original["subject"]["review"]
            review = run.store.read(revised["subject"]["review"])
            assert review["kind"] == "REVIEW" and review["answer"]["findings"] == amended_review
            assert "B" not in spec.pins()
            summary = frontdoor.state(product, full_spec=True)["waitingFor"]["ask"]["proposal"]
            checks = run.store.read(revised["subject"]["plan"])["open"]
            gap = review["answer"]["unresolved_issue"]
            limit, = review["answer"]["cannot_complete"]
            assert gap in checks and summary.count(gap) == 1
            assert limit["reason"] in checks and note not in summary
            assert all(point in revised["ask"]["proposal"] for point in checks)
            # Undo conflicts with the owner's correction rule. Both review limits must precede consent.
            with monkeypatch.context() as cards:
                cards.setenv("SELDON_ON", "cards")
                result = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
                shown = result.structured_content
                assert all(point in result.content[0].text for point in checks)
                _card_browser(tmp_path, shown, lambda *a, **kw: None, """
  const body = card.locator("#body");
  await body.locator("details").first().waitFor({state:"attached"});
  for (const point of """ + json.dumps(checks) + """) {
    const warning = body.getByText(point, {exact:false}).filter({visible:true});
    assert.ok(await warning.count());
    assert.equal(await warning.first().locator("xpath=ancestor::details").count(), 0);
  }
""", advertise_tools=False)
            assert "The CSV omits any correction reason" in str(run.store.read(revised["request"])["ask"]["changes"])
            assert any(node.get("words") == qualification for node in spec.snapshot().graph.nodes.values())
            assert "The CSV omits any correction reason" in summary
            assert "Desk tablet — Needed for this check · Volunteer lead" in summary
            assert "field-venue-printer: Check the label printer at the venue." in summary
            assert "Feature has no promise linked yet: A volunteer can look for a lost claim" in summary
            updated = spec.snapshot().graph
            changed = [ref for ref, node in original_graph.nodes.items() if node != updated.nodes[ref]]
            assert len(changed) == 1
            assert "An export lists each outstanding claim" in updated.nodes[changed[0]]["result"]
            assert set(original_graph.links) <= set(updated.links)
            (source, target), = set(updated.links) - set(original_graph.links)
            assert updated.nodes[source]["words"] == qualification and changed[0] in updated.follow(target)
        b = reply("demo", *((ref, "show", {}) for ref in demos))
        groups = {g["id"]: g for g in b["ask"]["groups"]}
        assert groups["delivery-1"]["default"] == "skip"
        assert "1. Check in" not in groups["delivery-1"]["question"]
        assert "Restart the tablet before the second shift scans the receipt" not in b["ask"]["proposal"]
        assert "Claim restart test" in offered and "Claim restart test" not in b["ask"]["proposal"]
        full = frontdoor.state(product, full_spec=True)
        assert "Restart the tablet before the second shift scans the receipt" in full["spec"]
        assert "Claim storage module" in full["spec"] and "Claim restart test" in full["spec"]
        assert [row["outcome"] for row in full["buildOrder"]] == build_order
        expected_result = "omits any correction reason" if loose_answer else "The receipt still finds it"
        assert expected_result in full["waitingFor"]["ask"]["proposal"]
        assert delivery in b["ask"]["overview"]
        assert run.step() == "B"
        assert "B" not in spec.pins()
        priority = b["ask"]["priorities"][0]
        story = priority["id"]
        override = json.dumps({story: "should"})
        assert priority["priority"] == "must" and groups["priorities"]["default"] == "accept"
        plan_offer = frontdoor.state(product, full_spec=True)["waitingFor"]
        assert expected_result in plan_offer["ask"]["proposal"]
        if card_case:
            from seldon.shared import owner_cards

            waiting = frontdoor.state(product)["waitingFor"]
            with monkeypatch.context() as scoped:
                scoped.delenv("SELDON_ON", raising=False)
                plain = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
                plain_state = json.loads(plain.content[0].text)
                assert plain_state["statusPage"].startswith(plain_state["statusHome"])
                assert plain_state == frontdoor.display(product)
            monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
            app = frontdoor.server()

            def call(name, **kwargs):
                result = asyncio.run(app.call_tool(name, kwargs))
                assert not result.is_error
                return result.structured_content

            # Scope boundaries and priority edits stay reachable from the same approval.
            response = asyncio.run(app.call_tool("state", {"run": str(product), "full_spec": True}))
            state, state_text = response.structured_content, response.content[0].text
            _card_browser(tmp_path, state, call, """
  await card.locator(".actions button").first().waitFor();
  await card.locator(".full-plan > summary").press("Enter");
  await text("Volunteers share a live list").first().waitFor();
  await text("What you'll do with it (outside this plan)").first().waitFor();
  await text("Plan desk shifts using the live list").first().waitFor();
  assert.ok(await card.locator(".priority-list table").isHidden());
  await card.locator(".priority-list > summary").press("Enter");
  const table = card.getByRole("table", {name:"Feature priorities"});
  await table.getByText("1M / 1S / 1N", {exact:true}).waitFor();
""")
            shown = state["card"]
            assert shown["request"] == waiting["request"] and shown["subject"]["plan"] == waiting["subject"]["plan"]
            assert shown["proposal"] == plan_offer["ask"]["proposal"]
            assert state_text.startswith(plain.content[1].text)
            assert all(row["story"] in state_text for row in shown["priorities"])
            assert waiting["ask"]["proposal"] in shown["overview"]
            assert shown["prices"][0]["estimated"] and shown["prices"][0]["text"] == "One local restart check"
            assert [[o["id"] for o in g["options"]] for g in shown["groups"]] == [
                [o["id"] for o in g["options"]] for g in waiting["ask"]["groups"]]
            args = dict(run=shown["run"], request=shown["request"], replyId="spec lock", selections=[
                {"groupId": "round", "optionId": "approve"}, {"groupId": "priorities", "optionId": "change", "text": override}])
            submitted = call("answer", **args)
            assert submitted["status"] == "submitted"
            assert call("answer", **args) == submitted
            competing = call("answer", run=str(product), request=shown["request"],
                             replyId="competing chat answer", words="Hold the plan.")
            assert competing["id"] == submitted["id"] and competing["status"] == "occupied"
            # A receipt ID alone cannot tell a competing chat whether to send again.
            assert "queued" in submitted["message"].lower() and "controller" in submitted["message"]
            assert "earlier reply" in competing["message"] and "not saved" in competing["message"]
            assert "state" in competing["message"]
            run.user = lambda request: owner_cards.deliver(run.store, request)
        else:
            waiting = reply("spec lock", ("round", "approve", {}), ("priorities", "change", {"text": override}))
        assert waiting["request"] == plan_offer["request"]
        assert waiting["ask"]["retained"][0]["label"] == "Show me this working"
        assert "### Demonstrations\n- Wave 1" in waiting["ask"]["proposal"]
        assert run.step() == "L2-READY"
        if card_case:
            recorded = call("answer", **args)
            assert recorded["id"] == submitted["id"] and recorded["disposition"] == "approve"
            assert "approved" in recorded["message"].lower()
            assert call("state", run=shown["run"], request=shown["request"])["receipt"] == recorded
            before_stale = run.store.records()
            assert call("answer", **{**args, "replyId": "late click"})["status"] == "stale"
            assert run.store.records() == before_stale
            assert len([row for _, _, row in run.store.records("user_words")
                        if row["request"] == shown["request"]]) == 1
        cursor = run.store.cursor()
        run.close()
        assert cursor.state == "L2-READY"
        receipt = run.store.read(cursor.B)
        assert receipt["subject"]["lead2_revision"] == plan_offer["subject"]["lead2_revision"]
        assert receipt["subject"]["plan"] == plan_offer["subject"]["plan"]
        assert receipt["demonstrations"] == demos
        assert receipt["scripted"] is True and receipt["request"] == waiting["request"]
        assert spec.pins()["B"] > b["subject"]["lead2_revision"] > spec.pins()["A"]
        assert spec.snapshot(spec.pins()["B"]).graph.nodes[story]["priority"] == "should"
        assert run.store.read(receipt["userWords"])["selections"] == [
            {"groupId": "round", "optionId": "approve"}, {"groupId": "priorities", "optionId": "change", "text": override}]
        status = frontdoor.state(product)
        assert status["status"] == "PAUSED"
        assert status["build"]["stage"] == "building"
        assert status["controller"] == "idle"
        assert status["approvedSpec"]["revision"] == spec.pins()["B"]
        assert status["approvedSpec"]["buildOrder"] == full["buildOrder"]
        assert status["approvedSpec"]["accessNeeds"] == access
        from seldon.lead2.pages.status_read import status as read_pane

        pane = read_pane(run.store)
        latest = pane["frames"][-1]
        assert pane["frames"][-2]["activity"] == "Plan approved at B"
        assert latest["activity"] == "Ready to build" and latest["chunk"] == f"Wave 1 · {delivery}"
        # The revised export still appears in the approved trace after the conditional B loop.
        assert any(expected_result in row["feature"]["text"] for row in pane["trace"][latest["revision"]])
        assert gitwork.git(product, "rev-parse", "HEAD") == initial_commit
        assert not any("editable design ID" in reason for _, _, row in run.store.records("lead2_correction")
                       for reason in row["remaining"])
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_b23_wave_and_priority_journey(tmp_path):
    """Only reordered waves with mixed picks expose defaults attached to positions instead of outcomes."""
    from seldon.lead2.pages.status_home import status_template
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor, owner_card_views

    count = 42
    intent = "End each working stage with a demonstration."
    refs = [f"task-{i}" for i in range(count)]
    titles = ["Draft handoff", "Shared review", "Confirmed delivery"]
    demos = ["Save a draft and reopen it.", "Review the submitted draft.", "Confirm the published entry."]
    boundaries = [
        dict(outcome=titles[2], stories=refs[2::3], after=[refs[1]], access=[], demo=demos[2],
             recommend_demo=True),
        dict(outcome=titles[0], stories=[*refs[::3], refs[0], "$unknown"], after=[],
             access=[], demo=demos[0], recommend_demo=True),
        dict(outcome=titles[1], stories=refs[1::3], after=[refs[0]], access=["field-review"], demo=demos[1]),
    ]

    def provider(question):
        kind = question["kind"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else understanding(dict(
                reason="Prepare and confirm submissions", product_name="Submission desk", settled=[intent],
                size="big", size_reason="Many submission workflows"))
        elif kind == "LEAD2-STACK":
            answer = dict(reason="Use a shared submission store")
        elif kind == "LEAD2-SPEC":
            fields = question["schema"]["properties"]["answer"]["properties"]
            splitting = question["facts"].get("Split into waves")
            answer = dict(reason="Plan the submission outcomes")
            if splitting:
                assert intent in question["facts"]["Owner-settled choices"]
                current = (line[1:].split("] ", 1) for line in question["facts"]["Current proposal"].splitlines()
                           if line.startswith("[s"))
                handles = {refs[int(json.loads(node)["title"].split()[-1]) - 1]: ref for ref, node in current}
                final, draft, review = boundaries
                draft_refs = refs[::3]
                order = [
                    dict(final, stories=[handles[ref] for ref in refs if ref not in draft_refs],
                         after=["field-review"]),
                    dict(draft, stories=[handles[ref] for ref in draft_refs]),
                    dict(review, stories=[], after=[handles[refs[0]]]),
                ]
            else:
                answer.update(story=[
                    dict(ref=ref, title=f"Submission task {i + 1}", story=f"Finish submission task {i + 1}.",
                         core_job=(i % 3 == 0), core_job_why="Needed to process submissions." if i % 3 == 0
                         else "Helps a reviewer find the right submission.",
                         nice=i % 3 == 2, nice_why="Adds a shortcut for repeat users." if i % 3 == 2 else "")
                    for i, ref in enumerate(refs)
                ], access=[dict(id="field-review", need="Review an entry with a colleague.",
                               supplier="A reviewer", stand_in="Use a disposable reviewer account.", deferred=True)])
                order = [dict(outcome="Manage submissions", stories=refs)]
            keys = fields["build_order"]["items"]["properties"]
            answer["build_order"] = [{key: row[key] for key in keys if key in row} for row in order]
        elif kind == "REVIEW":
            answer = dict(reason="Review the submission workflows", findings="Ready for your decision.")
        else:
            raise AssertionError(kind)
        return json.dumps(dict(answer=answer))

    product = tmp_path / "submission-desk"
    run = Run(product, tmp_path / "workers", "Prepare submissions and get them confirmed.", {}, provider, None)

    def reply(option, *extra):
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[
            dict(groupId="round", optionId=option), *extra])

    try:
        assert run.step() == "A"
        approve_alignment(run, reply)
        assert run.step() == "L2-STACK"
        assert run.step() == "L2-STACK"
        reply("approve")
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        waiting = frontdoor.state(product)["waitingFor"]
        groups = {row["id"]: row for row in waiting["ask"]["groups"]}
        assert len(groups) == 4
        assert "priorities" in groups
        wave_choice = groups["waves"]
        assert wave_choice["default"] == "split"
        assert [o["id"] for o in wave_choice["options"]] == ["split", "single", "other"]
        reply("approve", dict(groupId="waves", optionId="split"))
        assert run.step() == "L2-SPEC"
        assert run.store.cursor().B is None
        assert run.step() == run.step() == "B"
        revised = frontdoor.state(product)["waitingFor"]
        assert revised["request"] != waiting["request"]
        assert len(revised["ask"]["groups"]) == 5
        waiting = revised

        shown = owner_card_views.offer(run.store, "fixture", waiting["request"], run.store.read(waiting["request"]))
        picks = shown["priorities"]
        assert len(picks) == count
        assert {row["priority"] for row in picks} == {"must", "should", "nice"}
        assert all(row["reason"] for row in picks)
        proposal = shown["proposal"]
        assert [line for line in proposal.splitlines() if line.startswith("- Wave ")] == [
            f"- Wave {i} · {title}" for i, title in enumerate(titles, 1)]
        controls = [g for g in shown["groups"] if g["id"].startswith("delivery-")]
        assert [g["recommended"] for g in controls] == ["show", "skip", "show"]
        assert [next(o["means"] for o in g["options"] if o["id"] == "show") for g in controls] == demos
        before = {row["id"]: row["priority"] for row in picks}
        changed = next(row["id"] for row in picks if row["story"] == "Submission task 1")
        codes = next(row["codes"] for row in waiting["ask"]["priorities"] if row["id"] == changed)
        reply("approve", dict(groupId="priorities", optionId="change", text=re.search(r"\d+S", codes)[0]),
              *(dict(groupId=g["id"], optionId="show") for g in controls))
        assert run.step() == "L2-READY"
        spec = SpecStore(run.store)
        approved = frontdoor.state(product)["approvedSpec"]
        after = spec.snapshot(approved["revision"]).graph.nodes
        assert {key: after[key]["priority"] for key in before} == {**before, changed: "should"}
        order = approved["buildOrder"]
        assert len(order) == 3
        assert sorted(ref for wave in order for ref in wave["stories"]) == sorted(before)
        assert order[1]["access"] == ["field-review"]
        assert order[1]["stories"] == []
        assert approved["demonstrations"] == ["delivery-1", "delivery-2", "delivery-3"]

        from functools import partial
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        web = tmp_path / "web"
        web.mkdir()
        (web / "index.html").write_text(status_template("status_page.html"), encoding="utf-8")
        payload = status(run.store)
        (web / "state.json").write_text(json.dumps(payload), encoding="utf-8")
        (web / "revision").write_text("fixture", encoding="utf-8")
        browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=web)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(["node", "-e", r"""
const assert = require('node:assert/strict');
require(process.argv[1])(process.argv[2], async ({page}) => {
  await page.setViewportSize({width: 375, height: 812});
  await page.locator('#wavePlan > summary').click();
  const waves = page.locator('#wavePlan li');
  const expected = JSON.parse(process.argv[3]);
  assert.deepEqual(await waves.evaluateAll(rows=>rows.map(row=>row.dataset.wave)), expected.demos);
  assert.deepEqual(await waves.locator('strong').allTextContents(), expected.labels);
  await page.locator('#priorities > summary').click();
  const table = page.getByRole('table');
  assert.equal(await table.getByRole('row').count(), 43);
  const revised = table.locator(`[data-id="${expected.changed}"]`);
  assert.ok(await revised.locator('small').isVisible());
  assert.notEqual(await revised.locator('td').first().evaluate(el=>el.firstChild.textContent),
    await revised.locator('small').evaluate(el=>el.textContent.split(' · ').pop()));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), f"http://127.0.0.1:{server.server_port}/",
                    json.dumps(dict(changed=changed, demos=approved["demonstrations"],
                                    labels=[row["label"] for row in payload["planWork"][
                                        payload["frames"][-1]["plan"]]]))], check=True, timeout=90)
            finally:
                server.shutdown()
                thread.join()
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_b23_review_placement_and_resume(tmp_path, monkeypatch):
    """Review adds a story after Spec. Repair its placement without losing the reviewed order or promises."""
    from dataclasses import replace

    from seldon.lead2.common import chat
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.states import advance

    product = tmp_path / "desk"
    titles = ["Draft", "Check", "Publish", "Archive"]
    direction = "Show each wave working. Put Archive before Publish."
    calls = []

    def provider(question):
        kind, facts = question["kind"], question["facts"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else understanding(dict(
                reason="Publish reviewed entries", product_name="Entry desk", size="big",
                size_reason="Separate teams", in_scope=["Keep approved entries"]))
        elif kind == "LEAD2-STACK":
            answer = dict(reason="Use a shared store")
        elif kind == "LEAD2-SPEC" and "B condition" not in facts:
            stages = [dict(outcome=name, stories=[name]) for name in titles]
            answer = dict(reason="Plan the entry desk", build_order=stages,
                          story=[dict(ref=name, story=name, core_job=True, core_job_why="Part of publication.")
                                 for name in titles],
                          promise=[dict(ref="saved", action="Save", result="The entry survives restart",
                                        not_met_if="The entry disappears")],
                          link=[dict(source="brief", targets=titles), dict(source="Draft", targets=["saved"])])
        elif kind == "REVIEW":
            answer = dict(reason="Add independent review", findings="Add a second reviewer",
                          story=[dict(ref="second", story="Second review")])
        elif kind == "LEAD2-PLACEMENT":
            pending = facts["Features to place"]
            calls.append({item["story"] for item in pending.values()})
            return json.dumps(dict(placements=[dict(story=key, delivery="delivery-2") for key in pending],
                                   reason="Both reviews belong at Check."))
        else:
            assert kind == "LEAD2-SPEC" and facts["B condition"] == direction
            stages = facts["Proposed build order"]
            answer = dict(reason="Move archive earlier",
                          build_order=[dict(stages[i], demo=f"Watch {stages[i]['outcome']} live.")
                                       for i in (0, 1, 3, 2)])
        return json.dumps(dict(answer=answer))

    run = Run(product, tmp_path / "workers", "Publish reviewed entries.", {}, provider, None)

    def reply(option):
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[dict(groupId="round", optionId=option)])

    try:
        assert run.step() == "A"
        approve_alignment(run, reply)
        assert run.step() == run.step() == "L2-STACK"
        reply("approve")
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert run.step() == "B"
        spec = SpecStore(run.store)
        snapshot = spec.snapshot()
        ids = {node["story"]: key for key, node in snapshot.graph.nodes.items() if node["kind"] == "story"}
        promise = next(key for key, node in snapshot.graph.nodes.items() if node["kind"] == "promise")
        # Write the old B wire format through the ordinary decision and revision stores.
        store = run.store
        cursor = store.cursor()
        old_plan = dict(store.read(cursor.leadPlan), build_order=[
            dict(outcome="Complete product", stories=list(ids.values()))],
            delivery_issues=["Missing Second review"], required_proof=[promise])
        groups = [chat.group("priority-" + key, story, chat.options(
            ("must", "Must", ""), ("should", "Should", ""))) for story, key in ids.items()]

        def park(revision, **details):
            ref = store.record("lead2_plan", dict(old_plan, required_proof_revision=revision))
            store.cursor(replace(store.cursor(), leadPlan=ref))
            return chat.request(store, "B", revision, [*groups, chat.gate_group("B")], plan=ref,
                                review=cursor.review, proposal="Complete product", summary="Reviewed spec",
                                details=details)

        first = park(snapshot.revision)
        run.user = lambda _: dict(request=first, replyId="earlier", words=direction)
        assert run.step() == "L2-SPEC"
        change = store.cursor().requestedChange
        revised = dict(snapshot.graph.nodes[promise], result="The entry survives the final stage",
                       not_met_if="The final stage loses the entry")
        result = spec.apply(dict(revision=snapshot.revision, reason="Earlier restricted amendment",
                            mode="substantive", edits=[dict(op="amend", id=promise, node=revised)]),
                            author="planner", owner_answer=change)
        advance(store, "resolved", change, requestedChange=None)
        old = park(result.revision, retained=[dict(group="priority-" + ids["Publish"], optionId="should",
                                                   label="Should", text="")])
        original_a = store.cursor().A
        run.close()

        def drive(_):
            nonlocal run
            run = Run.reopen(product, provider, None)
            assert run.run().state == "B"
            return frontdoor.state(product)

        monkeypatch.setattr(frontdoor, "spawn", drive)
        assert "resume" in frontdoor.state(product)["next"]
        waiting = frontdoor.resume_run(product)["waitingFor"]
        assert waiting["request"] != old and waiting["gate"] == "B"
        assert run.store.cursor().A == original_a and run.store.cursor().B is None
        assert run.store.read(run.store.read(change)["userWords"])["words"] == direction
        assert calls == [{"Second review"}]
        spec = SpecStore(run.store)
        assert spec.snapshot().graph.nodes[promise] == revised
        amendment, = waiting["ask"]["changes"]["Earlier acceptance changes — decide separately"]
        assert "The entry disappears" in amendment["text"]
        assert "The final stage loses the entry" in amendment["text"]
        assert "The final stage loses the entry" in frontdoor.state(product, full_spec=True)[
            "waitingFor"]["ask"]["proposal"]
        assert [g["id"] for g in waiting["ask"]["groups"]] == [
            "acceptance", "delivery-1", "delivery-2", "delivery-3", "delivery-4", "priorities", "round"]
        assert "Missing assignment" in waiting["ask"]["proposal"]
        order = frontdoor.state(product, full_spec=True)["buildOrder"]
        assert [row["outcome"] for row in order[:4]] == titles
        assert sorted(ref for row in order for ref in row["stories"]) == sorted(ids.values())
        for i in (0, 2, 3):
            assert order[i]["stories"] == [ids[titles[i]]]
        assert set(order[1]["stories"]) == {ids["Second review"], ids["Check"]}
        assert len(order) == 4
        assert all(not row.get("demo") for row in order)
        reply("approve")
        assert run.step() == "B" and run.store.cursor().B is None
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[
            dict(groupId="acceptance", optionId="keep"), dict(groupId="round", optionId="approve")])
        assert run.step() == "L2-READY"
        assert spec.snapshot().graph.nodes[ids["Publish"]]["priority"] == "should"
        assert run.store.read(run.store.cursor().B)["demonstrations"] == []
        assert calls == [{"Second review"}]
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("unknown", [False, True], ids=["amend-and-add", "absent-agreed-ref"])
def test_spec_correction_addresses_journey(tmp_path, monkeypatch, unknown):
    """A SPEC retry can repair a named draft row while preserving the A agreement.

    The older ALIGN retry removes a positional link. It never sends a draft-local
    story ref or distinguishes it from an agreed story omitted from the draft.
    """
    from seldon.lead2.store import SpecStore

    agreed = {"done": "Mark a chore complete", "undo": "Undo a completion before the next turn"}
    amended = "Recover the same rotation after restarting midway through a turn"
    added = "Export completed chores for the week"
    draft_stories = {
        "s1": "", "s3": "See the next person", "s4": "Skip an absent person",
        "s5": "Find the household history", "s6": "Recover the rotation after restart",
    }
    correction_facts = {}
    absent = None

    def story(ref, behavior):
        return dict(ref=ref, story=behavior, title="", surface="", core_job=True, core_job_why="Part of the rotation",
                    nice=False, nice_why="")

    def delivery(refs):
        return dict(outcome="Run the household rotation", stories=refs, after=[], access=[], demo="")

    class Planner:
        def invoke(self, question, _):
            nonlocal absent
            kind = question["kind"]
            if "Rejected draft addresses" in question["facts"]:
                assert len(run.store.records("consumption_failure")) <= 4
                assert kind == "LEAD2-SPEC" and "Exact corrections" not in question["facts"]
                correction_facts.update(question["facts"])
                assert "s2" in question["prompt"]
                changes = [
                    dict(field="retire", id="retire:1", value=None),
                    dict(field="story", id="", value=story("s6", amended)),
                    (dict(field="story", id="s2", value=story("s2", absent)) if unknown
                     else dict(field="story", id="", value=story("s7", added))),
                    dict(field="build_order", id="build_order:1", value=delivery(["s2", *draft_stories, "s7"])),
                ]
                answer = dict(changes=changes, correction_note="")
            elif kind == "LEAD2-ALIGN":
                answer = expansion() if expanding(question) else understanding(dict(
                    reason="Share chore turns", product_name="Chore rotation", size="small",
                    size_reason="One household",
                    story=[dict(ref=ref, story=body, title="") for ref, body in agreed.items()],
                    link=[dict(source="brief", targets=["done", "undo"])]))
            elif kind == "LEAD2-SPEC":
                # The persisted A graph assigns call-local handles in ID order.
                rows = question["facts"]["Current proposal"].splitlines()
                current = {line[1:3]: json.loads(line.split("] ", 1)[1])["story"]
                           for line in rows if line.startswith(("[s1] ", "[s2] "))}
                draft_stories["s1"], absent = current["s1"], current["s2"]
                answer = dict(reason="Plan the rotation", retire=["s2"],
                              story=[story(ref, behavior) for ref, behavior in draft_stories.items()],
                              build_order=[delivery(list(draft_stories))])
            else:
                assert kind == "REVIEW"
                answer = dict(reason="Review the rotation", findings="The agreed stories remain in the plan.")
            return json.dumps({"answer": answer}), "rotation-planner"

    def user(request):
        return dict(request=request["request"], replyId=request["gate"], selections=[
            dict(groupId=group["id"], optionId=group["default"]) for group in request["ask"]["groups"]
        ])

    product = tmp_path / "product"
    run = Run(product, tmp_path / "workers", "Share a chore rotation and allow undo.", {"scriptedUser": True},
              Planner(), user)
    try:
        for stage in ("A", "ALIGN", "A", "A", "L2-SPEC"):
            assert run.step() == stage
        spec = SpecStore(run.store)
        approved = spec.snapshot(spec.pins()["A"])

        if unknown:
            paused = run.run()
            assert paused.state == "L2-SPEC" and paused.failure
            from seldon.shared import card_run

            glance = card_run.glance(run.store, str(product), {}, [])
            assert not glance["needsOwner"] and "s2" not in glance["now"]
            assert "s2" in glance["repairDetails"]
            assert len(run.store.records("consumption_failure")) == 4
            first, rejected = [row for _, _, row in run.store.records("consumption_failure")][:2]
            assert first["field"] == "retire"
            assert rejected["field"] == "story" and "s2" in rejected["reason"]
            assert not run.store.cursor().decision
            assert spec.snapshot().revision == approved.revision
            assert run.store.cursor().B is None
        else:
            assert run.step() == "L2-REVIEW"
            rejected, = [row for _, _, row in run.store.records("consumption_failure")]
            assert rejected["field"] == "retire"
            assert run.step() == "B"
            assert run.step() == "B"
            assert run.step() == "L2-READY"
            graph = spec.snapshot(spec.pins()["B"]).graph
            assert all({k: v for k, v in graph.nodes[ref].items() if k != "priority_reason"}
                       == {k: v for k, v in node.items() if k != "priority_reason"}
                       for ref, node in approved.graph.nodes.items()
                       if node["kind"] == "story")
            assert {node["story"] for node in graph.nodes.values() if node["kind"] == "story"} == {
                absent, amended, added, *(body for ref, body in draft_stories.items() if ref != "s6"),
            }
            plan_ref = run.store.read(run.store.cursor().B)["subject"]["plan"]
            order, = run.store.read(plan_ref)["build_order"]
            assert set(order["stories"]) == {ref for ref, node in graph.nodes.items() if node["kind"] == "story"}

        addresses = correction_facts["Rejected draft addresses"]
        assert addresses["story"] == list(draft_stories)
        assert addresses["build_order"] == ["build_order:1"]
        assert all(body not in json.dumps(addresses) for body in (*draft_stories.values(), absent))
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_understanding_and_expansion_journey(tmp_path):
    """Owner confirmation opens expansion, and only an explicit idea choice reaches the plan.

    A plan-only test misses a lost use answer, a missing agent walk or an unedited
    practice schedule reaching B instead of the shared capability the owner accepted.
    """
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.planning.prompts import render
    from seldon.lead2.store import SpecStore
    from seldon.shared.decisions import Waiting

    from seldon.shared import owner_card_views

    product = tmp_path / "studio"
    build = "Shift leads can close and reopen a queue."
    use = "Schedule the weekly handoff drill — no software needed."
    replay = "People and agents can replay a handoff without names."
    compare = "Compare saved handoffs in the drill using anonymous replay."

    def overview(run):
        request = run.store.cursor().decision
        offer = owner_card_views.offer(run.store, "demo", request, run.store.read(request))
        text = offer["overview"]
        assert text.index("What we build") < text.index(build) < text.index("What you'll do with it") < text.index(use)
        assert "Payments" not in text and "idea:" not in text
        assert all(compare not in group["question"] for group in offer["groups"])
        return text

    ambition = "Let shift leads hand off an accurate studio queue."
    role = dict(id="lead", label="Shift lead")
    surfaces = [
        dict(id="operations", label="Studio queue", outcome="Keep live work visible through a shift change."),
        dict(id="training", label="Handoff rehearsal", outcome="Practise a shift change with a reviewable result."),
    ]
    mapped = dict(surfaces=surfaces, roles=[role], moments=[], tiles=[
        dict(id="setup", role="lead", surface="operations", moment="setup",
             label="Open the queue at the start of a shift"),
        dict(id="handoff", role="lead", surface="operations", moment="normal",
             label="Confirm what the next lead needs to finish"),
        dict(id="practice", role="lead", surface="training", moment="normal",
             label="Run a practice handoff using a saved shift"),
    ], links=[], gaps=[dict(id="saved", role="lead", moment="normal", label="Which shift does practice use?", options=[
        dict(id="last", label="Yesterday's shift", price=dict(text="Uses real handoff notes.", estimated=False))])],
        outOfScope=[dict(id="payments", label="Payments")])
    shared_job = ("Replay any saved handoff without names. The lead sees the same remaining item IDs "
                  "that the agent gets as JSON from a script.")
    proposals = [
        dict(title="Practice tomorrow", story="Have both leads compare yesterday's shifts tomorrow.",
             why="A lead can spot a handoff mistake before opening.", cost="Estimate · one day.",
             people=[], surface="training", revises=""),
        dict(title="Remote witness", story="Invite a remote supervisor to observe.",
             why="A supervisor can confirm the handoff from another site.", cost="Estimate · several days.",
             people=[], surface="operations", revises=""),
    ]

    def provider(question):
        kind, facts = question["kind"], question["facts"]
        if kind == "LEAD2-ALIGN" and expanding(question):
            reading = facts["Product understanding"]
            assert reading["in_scope"] == [build] and reading["uses"] == [use]
            confirmed = reading["walks"]
            assert confirmed["surfaces"] == surfaces
            people = {row["label"]: row["id"] for row in confirmed["roles"]}
            assert "Review agent" in people
            assert "People still missing a walk on a product surface" not in facts
            prior = facts.get("Expansion ideas and dispositions", [])
            if prior:
                edit = next(row for row in prior if row["status"] == "editing")
                assert edit["id"] in facts["Earlier replies"]
                assert facts["Earlier replies"].count("We compare saved handoffs without copying customer names.") == 1
                assert edit["story"] == proposals[0]["story"]
                ideas = [{**proposals[0], "title": "Handoff replay", "story": shared_job,
                          "people": list(people.values()), "revises": edit["id"]}]
            else:
                prompt, _ = render(question)
                assert "Yesterday's shift" in prompt
                ideas = [{**idea, "people": [people["Shift lead"]]} for idea in proposals]
            answer = dict(reason="Explore stronger handoffs", ideas=ideas, thin=["Try it with a new shift lead."])
            if prior:
                answer.update(in_scope=[build, replay], uses=[use, compare])
        elif kind == "LEAD2-ALIGN":
            body = dict(
                reason="Share an accurate queue", product_name="Studio queue", idea_headline=ambition,
                size="small", size_reason="One team", in_scope=[build], uses=[use],
                settled=["A lead uses the studio laptop."],
            )
            if missing := facts.get("People still missing a walk on a product surface"):
                [reviewer] = missing
                [lead] = [row["id"] for row in facts["Product understanding"]["walks"]["roles"]
                          if row["label"] == role["label"]]
                complete = {**mapped, "roles": [{**role, "id": lead}, dict(id=reviewer, label="Review agent")],
                            "tiles": [{**tile, "role": lead} for tile in mapped["tiles"]] + [
                                dict(id="evaluate", role=reviewer, surface="training", moment="normal",
                                     label="Replay a saved shift by script and read the remaining item IDs")]}
                answer = understanding(body, mapped=complete)
            else:
                answer = understanding(dict(**body,
                    person=[dict(ref="lead", role=role["label"]), dict(ref="reviewer", role="Review agent")],
                    story=[dict(ref="queue", story="Read the queue at shift change", title="Shared queue")],
                    link=[dict(source=ref, targets=["queue"]) for ref in ("brief", "lead")],
                ), mapped=mapped)
        elif kind == "LEAD2-SPEC":
            stories = {line.split("]", 1)[0][1:]: json.loads(line.split("] ", 1)[1])
                       for line in facts["Current proposal"].splitlines()
                       if line.startswith("[s")}
            assert all(item in facts["Agreed scope"] for item in (build, replay, use, compare))
            assert {node["story"] for node in stories.values()} == {
                "Read the queue at shift change", shared_job,
            }
            answer = dict(
                reason="Deliver the queue and rehearsal",
                promise=[dict(ref=f"promise-{key}", action="Open the queue",
                              result=story["story"], not_met_if="The saved queue is missing")
                         for key, story in stories.items()],
                link=[dict(source=key, targets=[f"promise-{key}"]) for key in stories],
                build_order=[dict(outcome="Hand off a shift", stories=list(stories))],
            )
        elif kind == "REVIEW":
            answer = dict(reason="Review the planned outcomes", findings="The two stories are traced.")
        else:
            raise AssertionError(kind)
        return json.dumps(dict(answer=answer))

    def reply(run, *selections):
        request = run.store.cursor().decision
        run.user = lambda _: dict(request=request, replyId=f"{request}-{selections[0][1]}", selections=[
            dict(groupId=group, optionId=option, **({"text": text[0]} if text else {}))
            for group, option, *text in selections
        ])
        return run.user(None)

    run = Run(product, tmp_path / "workers", "Plan a queue for leads and a review agent. We'll schedule weekly handoff drills.",
              {}, provider, None)
    try:
        assert run.step() == "A"
        first = overview(run)
        draft = status(run.store)
        ref = draft["frames"][-1]["revision"]
        story_id = draft["stories"][ref][0]["id"]
        assert draft["idea"]["line"] == ambition and not draft["idea"]["agreed"]
        assert not draft["trace"][ref]
        assert draft["understanding"]["missingWalks"] == ["Review agent"]
        operation, practice, _ = draft["understanding"]["surfaces"]
        assert operation["roles"][0]["steps"] == [
            "Open the queue at the start of a shift", "Confirm what the next lead needs to finish"]
        assert practice["roles"][0]["steps"] == ["Run a practice handoff using a saved shift"]
        assert draft["understanding"]["settled"] == ["A lead uses the studio laptop."]
        reply(run, ("round", "approve"))
        with pytest.raises(Waiting):
            run.step()
        assert not SpecStore(run.store).pins()
        reply(run, ("round", "complete-walks"))
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        refreshed = status(run.store)["understanding"]
        assert not refreshed["missingWalks"]
        assert refreshed["surfaces"][1]["roles"][1]["steps"] == [
            "Replay a saved shift by script and read the remaining item IDs"]
        # An answered gap on Confirm is a receipt, not a correction: the round still reaches Expand.
        confirmation = reply(run, ("round", "confirm"), ("gap:saved", "last"))
        confirmation["replyId"] = "confirm-understanding"
        run.user = lambda _: confirmation
        assert run.step() == "ALIGN"
        run.close()

        run = Run.reopen(product, provider, None)
        assert run.step() == "A"
        proposal = status(run.store)["understanding"]
        rehearsal, witness = [row["id"] for row in proposal["ideas"]]
        assert [row["surface"] for row in proposal["ideas"]] == ["training", "operations"]
        assert proposal["stage"] == "expand"
        assert not SpecStore(run.store).pins()
        run.user = lambda _: confirmation
        with pytest.raises(Waiting):
            run.step()
        reply(run, (rehearsal, "other", "We compare saved handoffs without copying customer names."),
              (witness, "reject"), ("round", "review"))
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        run.close()
        run = Run.reopen(product, provider, None)
        expanded = overview(run)
        assert expanded.index(replay) < expanded.index(use) < expanded.index(compare)
        assert compare not in first and not status(run.store)["views"][run.store.cursor().decision]["issues"]
        assert status(run.store)["understanding"]["ideas"][0]["id"] == rehearsal
        reply(run, (rehearsal, "accept"), ("round", "review"))
        assert run.step() == "A"
        ready = status(run.store)["understanding"]
        assert [row["status"] for row in ready["ideas"]] == ["accepted", "rejected"]
        assert ready["stage"] == "lock" and ready["thin"] == ["Try it with a new shift lead."]
        assert not SpecStore(run.store).pins()
        reply(run, ("round", "approve"))
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        assert expanded in overview(run)
        planned = status(run.store)
        assert planned["views"][planned["frames"][-1]["view"]]["uses"] == [use, compare]
        assert planned["views"][draft["frames"][-1]["view"]]["uses"] == [use]
        ref = planned["frames"][-1]["revision"]
        graph = SpecStore(run.store).snapshot().graph
        assert {graph.nodes[src]["role"] for src, dst in graph.links
                if dst == ready["ideas"][0]["storyId"] and graph.nodes[src]["kind"] == "person"} == {
                    "Shift lead", "Review agent"}
        assert planned["idea"]["agreed"]
        assert {row["id"] for row in planned["stories"][ref]} == {story_id, ready["ideas"][0]["storyId"]}
        assert {row["group"] for row in planned["trace"][ref]} == {story_id, ready["ideas"][0]["storyId"]}
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_understand_corrects_people_without_losing_walks(tmp_path):
    """An ordinary owner reply can correct people while keeping the rest of the current offer."""
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.store import SpecStore
    from shared.brownfield_journey import fixture

    product = tmp_path / "fixture"
    base = fixture(product)
    direction = (
        "Dana owns development and Riley signs off the team's changes. Run the baseline checks first. "
        "One shift lead opens, reconciles and closes the queue. A desk clerk files the shift report, "
        "a supervisor reads the monitor, and a coordinator receives summaries."
    )
    correction = "The clerk and the shift lead are the same person. The coordinator doesn't use the app."
    users = {"lead": "Shift lead", "clerk": "Desk clerk", "supervisor": "Supervisor", "coordinator": "Coordinator"}
    jobs = [
        ("open", "lead", "queue", "Open the active shift"),
        ("count", "lead", "queue", "Reconcile the queue"),
        ("close", "lead", "queue", "Close the shift"),
        ("file", "clerk", "reports", "File the shift report"),
        ("check", "supervisor", "monitor", "Read the monitor"),
        ("read", "coordinator", "reports", "Read the shift summary"),
    ]
    surfaces = [dict(id=key, label=label, outcome=f"Use the {label.lower()} during a shift")
                for key, label in (("queue", "Queue"), ("reports", "Reports"), ("monitor", "Monitor"))]
    mapped = dict(
        surfaces=surfaces, roles=[dict(id=ref, label=label) for ref, label in users.items()],
        tiles=[dict(id=ref, role=person, surface=surface, moment="normal", label=step)
               for ref, person, surface, step in jobs],
        moments=[], gaps=[], links=[dict(id="handoff", source="close", target="file", label="File on close")],
        outOfScope=[],
    )
    build_work = ["Run the baseline checks before making changes."]
    policy = dict(id="q-report", question="Which report closes the shift?", recommended="The saved report",
                  recommended_means="Keep one record.", alternative="A printout",
                  alternative_means="Use a paper record.")
    monitor = dict(recommended="The supervisor",
                   recommended_means="Keep the current view.", alternative="A floor team",
                   alternative_means="Add the team to the product understanding.")
    monitor_questions = ("Who uses the monitor?", "Who attaches notes to alerts?", "Who resolves alerts?")

    def monitor_question(index):
        return {**monitor, "id": f"q-monitor-{index}", "question": monitor_questions[index - 1]}

    signoff = dict(id="signoff", role="lead", moment="normal", label="What records sign-off?",
                   options=[dict(id="saved", label="Saved entry", price=dict(text="Record it in the queue.",
                                                                          estimated=False))])
    mapped["gaps"] = [signoff]
    reopen_reason = "The floor team needs its own monitor workflow."
    expands = 0

    def provider(question):
        nonlocal expands
        facts = question["facts"]
        if question["kind"] == "LEAD2-EXISTING-PROJECT":
            return json.dumps(dict(macro_paths=["CHARTER.md"], working=[], in_progress=[], decisions=[]))
        assert question["kind"] == "LEAD2-ALIGN"
        assert facts["Owner's words"] == direction
        if expanding(question):
            expands += 1
            choices = facts.get("Newly answered product choices", {})
            if expands <= 3:
                assert "A floor team" in facts["Recorded product answers"][choices[0]]
                return json.dumps(dict(answer={**expansion(), "reopenUnderstanding": reopen_reason}))
            assert not choices
            return json.dumps(dict(answer=expansion()))
        body = dict(reason="Run a shift", product_name="Shift board", size="small", size_reason="One queue",
                    build_work=build_work)
        if not facts.get("Earlier replies"):
            answer = understanding(dict(**body, person=[dict(ref=ref, role=label) for ref, label in users.items()],
                questions=[policy],
                story=[dict(ref="file", story="File the report"), dict(ref="see", story="See the live monitor")],
                link=[dict(source=source, targets=[target]) for source, target in
                      (("clerk", "file"), ("supervisor", "see"), ("brief", "file"), ("brief", "see"))]),
                mapped=mapped)
            return json.dumps(dict(answer=answer))
        assert correction in facts["Earlier replies"]
        prior = facts["Product understanding"]["walks"]
        seen = {row["label"]: row["id"] for row in prior["roles"]}
        receipts = facts["Recorded product answers"]

        def match(key, label):
            handle = next(ref for ref, value in receipts.items() if label in value)
            return dict(question=key, decision=handle, action="match", why="Same closing policy.")
        lead = seen["Shift lead"]
        repeated_gaps = [{**signoff, "id": key, "role": lead} for key in ("signoff", "renamed-signoff")]
        matches = [match(key, "The saved report") for key in ("q-report", "q-renamed-report")]
        matches.extend(match("gap:" + gap["id"], "Saved entry") for gap in repeated_gaps)
        questions = [policy, {**policy, "id": "q-renamed-report", "question": "What closes out the shift?"}]
        if expands:
            assert facts["Why understanding reopened"] == reopen_reason
            repeated = monitor_question(expands)
            link = match(repeated["id"], repeated["question"])
            assert facts["Newly answered product choices"] == [link["decision"]]
            matches.append(link)
            questions.append(repeated)
        if expands < 3:
            legitimate = monitor_question(expands + 1)
            questions.append(legitimate)
            matches.append(dict(question=legitimate["id"], decision="unknown", action="match", why="Uncertain"))
        edits = {} if expands else dict(
            merge_people=[dict(source=seen["Desk clerk"], target=lead)], retire=[seen["Coordinator"]])
        # Simulate the regression: the correction mentions just the affected people and omits
        # all unchanged surfaces and steps. The confirmed offer still needs the complete map.
        answer = understanding(dict(**body, **edits, questions=questions, matched_answers=matches),
                               mapped=dict(surfaces=[], roles=[], tiles=[], moments=[], gaps=repeated_gaps, links=[],
                                           outOfScope=[]))
        return json.dumps(dict(answer=answer))

    def walks(run):
        return {surface["label"]: {row["label"]: row["steps"] for row in surface["roles"]}
                for surface in status(run.store)["understanding"]["surfaces"]}

    lead_steps = ["Open the active shift", "Reconcile the queue", "Close the shift"]
    run = Run(product, tmp_path / "workers", direction, {}, provider, None, existing_candidate=base)
    try:
        def offer():
            request = run.store.cursor().decision
            return run.store.read(request)

        def reply(*picks, words=None):
            request = run.store.cursor().decision
            run.user = lambda _: dict(request=request, replyId=f"reply-{request}", words=words,
                                      selections=[dict(groupId=key, optionId=value) for key, value in picks])

        def product_questions():
            return [group["id"] for group in offer()["ask"]["groups"] if group["id"].startswith(("q", "gap:"))]

        assert run.step() == "ALIGN"  # Brownfield survey
        assert run.step() == "A"
        initial = walks(run)
        assert initial == {"Queue": {"Shift lead": lead_steps},
                           "Reports": {"Desk clerk": ["File the shift report"], "Coordinator": ["Read the shift summary"]},
                           "Monitor": {"Supervisor": ["Read the monitor"]}}
        graph = SpecStore(run.store).snapshot().graph
        people = {node["role"]: ref for ref, node in graph.nodes.items() if node["kind"] == "person"}
        assert set(people) == set(users.values())
        assert {node["story"] for node in graph.nodes.values() if node["kind"] == "story"} == {
            "File the report", "See the live monitor"}
        assert product_questions() == ["q-report", "gap:signoff"]
        reply(("q-report", "o1"), ("gap:signoff", "saved"), words=correction)
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        assert walks(run) == {"Queue": initial["Queue"], "Monitor": initial["Monitor"],
                              "Reports": {"Shift lead": ["File the shift report"]}}
        revised = SpecStore(run.store).snapshot().graph
        assert people["Desk clerk"] not in revised.nodes and people["Coordinator"] not in revised.nodes
        assert (people["Shift lead"], next(ref for ref, node in graph.nodes.items()
                                         if node.get("story") == "File the report")) in revised.links
        assert product_questions() == ["q-monitor-1"]
        for attempt in range(1, 4):
            reply((f"q-monitor-{attempt}", "o2"), ("round", "confirm"))
            assert run.step() == "ALIGN"
            if attempt <= 2:
                assert run.step() == "ALIGN"
                assert run.step() == "A"
                assert offer()["subject"]["alignStage"] == "understand"
                assert reopen_reason in offer()["ask"]["delta"]
                expected = [f"q-monitor-{attempt + 1}"]
                assert product_questions() == expected
            else:
                assert run.step() == "A"
                assert offer()["subject"]["alignStage"] == "reopen"
                assert not product_questions()
        reply(("round", "more"))
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        assert offer()["subject"]["alignStage"] == "expand"
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_provider_check_answer_from_call_directory(tmp_path):
    """The command Copilot receives runs even when its shell has a different Python path."""
    from seldon.shared.providers import Provider

    transport = Provider(tmp_path / "provider calls", {
        "copilotCommand": [sys.executable],
        "providers": {"planner": dict(provider="copilot", model="fusion", timeout=30)},
    })

    def provider(question):
        answer = understanding(dict(reason="Keep the counts visible", product_name="Count board",
                                    size="small", size_reason="One shared view"))
        folder, invocation = transport.prepare(question)
        prompt = (folder / "prompt.txt").read_text(encoding="utf-8")
        command = re.search(r"run (.+?) (?:DRAFT_FILE|<file>)", prompt)[1]
        shell = [shutil.which("pwsh") or shutil.which("powershell"), "-NoProfile", "-Command"] if (
            os.name == "nt") else ["/bin/sh", "-c"]
        env = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"}
        env["PATH"] = str(Path(sys._base_executable).parent)
        draft = folder / "draft.json"

        def check(value):
            draft.write_text(json.dumps({"answer": value}), encoding="utf-8")
            return subprocess.run([*shell, command + " draft.json"], cwd=invocation["cwd"], env=env,
                                  capture_output=True, text=True, timeout=20)

        valid = check(answer)
        assert valid.returncode == 0 and "passes the schema and plan ID checks" in valid.stdout, valid
        invalid = check({**answer, "merge_people": [dict(source="unknown-a", target="unknown-b")]})
        assert invalid.returncode != 0 and "use two distinct existing people" in invalid.stdout, invalid
        return json.dumps(dict(answer=answer))

    run = Run(tmp_path / "product", tmp_path / "workers", "Share a live count.", {}, provider, None)
    try:
        assert run.step() == "A"
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("losses", [1, 2])
def test_play_the_plan_before_approval(tmp_path, monkeypatch, status_process, losses):
    """A stalled drawing must leave the same card answerable. Late answers belong to that revision."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from seldon.lead2.pages.status_read import status
    from seldon.shared import frontdoor
    from seldon.shared.store import side

    product = tmp_path / "loans"
    root = side(product)
    for name in ("temp", "calls"):
        (root / name).mkdir(parents=True)
    for key in ("TEMP", "TMP", "TMPDIR", "SELDON_EVIDENCE_DIR"):
        monkeypatch.setenv(key, str(tmp_path))
    ready, release = Event(), Event()
    renew = "May a reader renew?"
    extra = "Show me the day the van breaks."
    by_phone = "Allow phone renewals"
    parts = [dict(id=f"desk{i}", label=f"Desk {i}", outcome=f"Process loan {i}") for i in range(12)]
    size = 145 if losses == 1 else 12
    tasks = [dict(ref=f"loan{i}", title=f"Loan {i:03}", story=f"Process loan {i:03}",
                  surface=parts[i % len(parts)]["id"]) for i in range(size)]
    remaining = []
    first = understanding(dict(reason="Manage loans", product_name="Loan desk", size="small",
        size_reason="Local log", person=[dict(ref="staff", role="Librarian")], story=tasks,
        link=[dict(source=key, targets=[t["ref"] for t in tasks]) for key in ("brief", "staff")]),
        mapped=dict(surfaces=parts, roles=[dict(id="staff", label="Librarian")],
                    moments=[], links=[], gaps=[], outOfScope=[], tiles=[]))
    answers = []
    mode = "ready"

    def planner(question):
        facts, kind = question["facts"], question["kind"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else first
        elif kind == "LEAD2-SPEC":
            if "B condition" in facts:
                answers.append(facts["B condition"])
            ids = [line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                   if line.startswith("[s")]
            answer = dict(reason="Deliver lending", build_order=[dict(outcome="Replacements" if answers else "Loan desk", stories=ids)])
        elif kind == "REVIEW":
            answer = dict(reason="Desk covered", findings="Ready to review")
        else:
            assert kind == "LEAD2-PREVIEW"
            if mode == "hang":
                ready.set()
                release.wait()
                raise ProviderFailure("Closed", False, True)
            if mode == "empty":
                return ""
            if "Remaining features" in facts:
                remaining.append(list(facts["Remaining features"]))
                rows = [dict(feature=key, person="p0", chapter="Close", say="Jo files the receipt.")
                        for key in remaining[-1]]
                if len(remaining) > 1:
                    rows[-1] = rows[0]
                return json.dumps(dict(answer=dict(reason="Closing time", moments=rows)))
            who = next(iter(facts["People"]))
            ids = list(facts["Parts to group"])
            step = dict(when="Monday", say="Jo checks 14 loans.", app="Flags 2 overdue.", to=who,
                        tell="Two need attention.", set=[dict(hold="loan", value="2 overdue")],
                        ifs=[dict(q="Another week?", answer="", gap="renew")], **{"from": who})
            cast = [dict(id=who, name="Jo", role="Librarian")]
            stories = facts["Features by ID (users, part, scope, behaviour)"]
            # IDs are random. Play features from two different parts to keep the coverage counts fixed.
            start = next(iter(stories))
            opened = [next(k for k in stories if stories[k][1] != stories[start][1]), start]
            opening = dict(step, chapter="Review", uses=opened)
            closing_step = dict(step, chapter="Close", uses=["missing"],
                                set=[dict(hold="queue", value="3 waiting")])
            returning = dict(step, say="Jo finds a late return.", chapter="Return", uses=list(stories)[1:2],
                             ifs=[dict(q="A late fee?", gap="fee", answer="")])
            answer = dict(reason="Consider late returns", holds=[
                dict(id="desk", name="Desk", remembers="Location", belongs="alone"),
                dict(id="loan", name="Loans", remembers="Due date", belongs="desk"),
                dict(id="queue", name="Queue", remembers="Next reader", belongs="loan")], links=[],
                a_to_z=dict(people=cast, steps=[opening, closing_step]),
                joining_later=dict(people=cast, steps=[returning]), extras=[],
                gaps=[dict(id="fee", question="Charge overdue fees?", quote="Invented source", options=[]),
                      dict(id="renew", question=renew, quote="Handle book loans.", options=[
                    dict(label=by_phone, means="No trip"), dict(label="In person", means="One visit")])],
                areas=[dict(label="Inside", parts=ids[::2]), dict(label="Outside", parts=ids[1::2])])
            if size == 12:
                answer["a_to_z"]["moments"] = [
                    dict(feature=key, chapter="Review", person=who, say="Jo checks another loan.")
                    for key in stories if key not in opened]
            for note, words in facts.get("Owner notes", {}).items():
                if words == extra:
                    answer["extras"].append(dict(note=note, title="Van trouble", people=cast,
                        steps=[dict(opening, say="Jo calls the stranded driver.")]))
            if facts.get("builds"):
                answer["holds"].extend([
                    dict(id="receipt", name="Receipt", remembers="Number", belongs=""),
                    dict(id="file", name="Backup", remembers="File", belongs="alone"),
                    dict(id="approval", name="Confirmation", remembers="Choice", belongs="file")])
                closing_step["ifs"] = [dict(q="Lose the ticket?", gap="lost", answer="")]
                answer["gaps"].append(dict(answer["gaps"][1], id="lost", question="Replace a lost ticket?"))
        return json.dumps(dict(answer=answer))

    monkeypatch.setattr(frontdoor.providers, "Provider", lambda *_: planner)
    monkeypatch.setattr(frontdoor.providers, "setup_facts", lambda: {})

    def drive(run):
        frontdoor.drive(run)
        return frontdoor.state(run)

    monkeypatch.setattr(frontdoor, "spawn", drive)

    def waiting():
        return frontdoor.state(product)["waitingFor"]

    def reply(option, group="round", **extra):
        ref = waiting()["request"]
        frontdoor.relay_answer(product, ref, replyId=ref,
                               selections=[dict(groupId=group, optionId=option, **extra)])

    def page():
        with frontdoor.opened(product, readonly=True) as store:
            data = status(store)
            return data["views"][data["frames"][-1]["view"]]["map"]

    with closing(Run(product, root / "workers", "Handle book loans.", {}, planner, None)) as run:
        run.run()
    def lose_drawing(run):
        child = subprocess.run([sys.executable, "-c", """
import os, sys
from seldon.shared import frontdoor
def crash(question):
    assert question["kind"] == "LEAD2-PREVIEW"
    os._exit(17)
frontdoor.providers.Provider = lambda *_: crash
frontdoor.providers.setup_facts = lambda: {}
frontdoor.drive(sys.argv[1])
""", str(run)], timeout=30)
        assert child.returncode == 17
        return frontdoor.state(run)

    reply("confirm")
    with monkeypatch.context() as lost:
        lost.setattr(frontdoor, "spawn", lose_drawing)
        reply("review")
        offer = waiting()["request"]
        assert page()["preview"]["state"] == "drawing"
        if losses == 2:
            frontdoor.resume_run(product)
    frontdoor.resume_run(product)
    mapped = page()
    assert waiting()["request"] == offer
    if losses == 2:
        assert mapped["preview"]["state"] == "failed"
        reply("approve")
        assert waiting()["gate"] == "B"
        assert len(page()["preview"]["walks"][0]["moments"]) == size - 2 and not remaining
        return
    assert [w["title"] for w in mapped["preview"]["walks"]] == ["A to Z", "Joining later"]
    assert not mapped["preview"]["walks"][1]["steps"][0]["ifs"]
    assert len(mapped["tree"]) == 2
    assert {p["label"] for a in mapped["tree"] for p in a["parts"]} == {p["label"] for p in parts}
    walk = mapped["preview"]["walks"][0]
    assert walk["people"][0]["person"] in {r["id"] for r in mapped["roles"]}
    played = set(walk["steps"][0]["uses"])
    moments = [m["feature"] for m in walk["moments"]]
    assert len(remaining) == 1 and len(moments) == size - 2
    assert set(moments) == mapped["stories"].keys() - played and not walk["steps"][1]["uses"]
    browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
    subprocess.run(["node", "-e", """
const assert = require("node:assert/strict");
require(process.argv[1])(process.argv[2], async ({page, errors}) => {
  await page.emulateMedia({reducedMotion:"reduce"});
  const press = selector => page.locator(selector).first().press("Enter");
  await press(".mapHead [data-map=ring]");
  const globe = page.locator("#map canvas");
  await globe.press("ArrowRight");
  assert.equal(await page.locator(".panel h3").innerText(),"Outside");
  await press(".turns button");
  assert.equal(await page.locator(".panel h3").innerText(),"Inside");
  const touch = await page.context().newCDPSession(page);
  await touch.send("Emulation.setTouchEmulationEnabled",{enabled:true});
  const bounds = await globe.boundingBox();
  const x = Math.floor(bounds.x+bounds.width*.54);
  let y = Math.floor(bounds.y+bounds.height*.35);
  const tip = page.locator(".tip b");
  for (;y<bounds.y+bounds.height*.65;y+=6) {
    await page.mouse.move(x,y);
    if (await tip.isVisible()) break;
  }
  const title = await tip.innerText();
  await touch.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[{x,y}]});
  await touch.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
  assert.equal(await page.locator("dialog details[open] b").innerText(),title);
  await page.keyboard.press("Escape");
  await press("#catalog > summary");
  assert.equal(await page.locator("#catalog details[open]").count(),0);
  await press("#catalog details > summary");
  await press("#catalog details details > summary");
  const item = page.locator("#catalog [data-id]").first();
  assert.ok(await item.locator(".in").isHidden());
  await item.locator("summary").press("Enter");
  assert.ok(await item.locator(".in").isVisible());
  await press(".mapHead [data-map=skeleton]");
  await press('[data-sk="depth:2"]');
  const counts = await page.locator(".limb .coverage").allTextContents();
  assert.deepEqual(counts.map(text=>parseInt(text)).sort(), [...Array(10).fill(0),1,1]);
  await press(".leafPlay");
  assert.equal(await page.locator(".wUses p").count(),2);
  await press('[data-w="chapter:1"]');
  assert.ok(await page.locator(".kept").isVisible());
  assert.ok(!(await page.locator(".kept").innerText()).includes("2 overdue"));
  assert.ok(await page.locator(".wMore p").first().isHidden());
  await press(".wMore summary");
  assert.equal(await page.locator(".wMore p:visible").count(),143);
  await press('[data-w="if:0"]');
  assert.ok((await page.locator(".wAnswer").innerText()).includes(process.argv[3]));
  await press(".mapHead [data-map=holds]");
  assert.equal(await page.locator(".ownerBox .hCols [data-h]").count(),2);
  await page.setViewportSize({width:430,height:900});
  assert.ok(await page.locator(".ownerBox .parent").isVisible());
  assert.ok((await page.locator(".ownerBox .parent").innerText()).includes("Loans"));
  await press(".hCols [data-h]");
  assert.ok((await page.locator(".hMore").innerText()).includes(process.argv[4]));
  assert.deepEqual(errors,[]);
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), frontdoor.display(product)["statusPage"], renew, walk["title"]], check=True, timeout=60)
    question, = [g for g in waiting()["ask"]["groups"] if g["question"] == renew]
    original = waiting()["request"]
    frontdoor.save_note(product, extra)
    assert waiting()["request"] == original and question in waiting()["ask"]["groups"]
    assert [w["title"] for w in page()["preview"]["walks"]] == ["A to Z", "Joining later", "Van trouble"]
    mode = "hang"
    with ThreadPoolExecutor(1) as worker:
        blocked = worker.submit(reply, question["default"], question["id"])
        try:
            blocked.add_done_callback(lambda _: ready.set())
            ready.wait()
            if blocked.done():
                blocked.result()
            mode = "ready"
            drive(product)
            assert page()["preview"]["state"] == "drawing"
            assert any(by_phone in row for row in waiting()["ask"]["turn"]["settled"])
            reply("approve")
            preview = page()["preview"]
            assert waiting()["gate"] == "B" and preview["state"] == "ready"
            assert any(h.get("open") and h["name"] in h["open"] for h in preview["holds"])
            walk = preview["walks"][0]
            brief = waiting()["ask"]["proposal"]
            labels = [page()["stories"][ref]["label"] for ref in walk["steps"][0]["uses"]]
            assert brief.index(labels[0]) < brief.index(labels[1])
            assert len(remaining) == 2 and len(walk["missing"]) == 1
            assert len(walk["moments"]) == size - 3
            missing = page()["stories"][walk["missing"][0]]["label"]
            subprocess.run(["node", "-e", """
const assert = require("node:assert/strict");
require(process.argv[1])(process.argv[2], async ({page}) => {
  await page.locator("[data-map=walk]").press("Enter");
  await page.locator(".missing summary").press("Enter");
  assert.deepEqual(await page.locator(".missing p").allTextContents(),[process.argv[3]]);
  await page.locator("[data-map=holds]").press("Enter");
  assert.equal(await page.locator(".ownerBox").count(),2);
  assert.equal(await page.locator(".ownerBox [data-h=receipt]").count(),0);
  assert.ok(await page.locator(".ownerBox:has([data-h=file]) [data-h=approval]").isVisible());
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), frontdoor.display(product)["statusPage"], missing], check=True, timeout=60)
        finally:
            release.set()
        blocked.result()

    assert len(page()["preview"]["walks"]) == 3
    changed = waiting()
    optional, = [g for g in changed["ask"]["groups"] if g["id"].startswith("day:")]
    with monkeypatch.context() as cards:
        cards.setenv("SELDON_ON", "cards")
        response = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
        frame = response.structured_content
        assert frame["currentRequest"] == changed["request"]
        assert frame["statusPage"] == frontdoor.display(product)["statusPage"]
        _card_browser(tmp_path, frame, lambda *a, **kw: None, """
  const parts = card.locator("#body li[data-count]");
  await parts.first().waitFor();
  const total = await parts.evaluateAll(rows => rows.reduce((n,r) => n + Number(r.dataset.count), 0));
  assert.equal(total, """ + str(size) + """);
  await card.locator(".story-foot .map-link").press("Enter");
  await page.waitForFunction(() => window.openedLink);
  assert.equal(await page.evaluate(() => window.openedLink), """ + json.dumps(frame["statusPage"]) + """);
  await page.goto(await page.evaluate(() => window.openedLink));
  await page.locator("#catalog > summary").press("Enter");
  const entries = page.locator("#catalog [data-id]");
  const found = await entries.evaluateAll(rows => rows.map(row => row.dataset.id));
  assert.deepEqual(found.sort(), """ + json.dumps(sorted(page()["stories"])) + """);
""", advertise_tools=False)
    assert optional["question"] != renew and optional["options"][-1]["id"] == "other"
    mode = "empty"
    reply("skip", "delivery-1")
    assert page()["preview"]["state"] == "ready"
    direction = "Print a replacement at the desk"
    reply("other", optional["id"], text=direction)
    assert any(direction in words for words in answers)
    assert waiting()["gate"] == "B" and page()["preview"]["state"] == "failed"
    with closing(Run.reopen(product, planner, None)) as run:
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"


@pytest.mark.fast
def test_fresh_lead_big_plan_radiant_journey(tmp_path, caplog):
    """The saved plan keeps each story and its check reachable through a compact Plan."""
    import subprocess
    from copy import deepcopy
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from seldon.lead2.pages.status_home import status_template
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.planning.skeleton import breakdown
    from seldon.shared import frontdoor

    product = tmp_path / "seed-library"
    capabilities = ["Catalog", "Loan desk", "Returns", "Inventory", "Reports"]
    counts = [4, 4, 4, 4, 3]
    surfaces = [dict(id=f"cap-{i}", label=label, outcome=f"Run the {label.lower()} workflow.")
                for i, label in enumerate(capabilities)]
    ideas = [dict(title=f"{label} task {n}", story=f"Complete task {n} for {label.lower()}.",
                  why="Keep the seed library usable by volunteers.", cost="One small change.",
                  people=[], surface=f"cap-{i}", revises="")
             for i, (label, count) in enumerate(zip(capabilities, counts, strict=True))
             for n in range(1, count + 1)]
    questions = ["Who can lend rare seeds?", "How long can seeds stay checked out?"]
    mapped = dict(surfaces=surfaces, roles=[dict(id="volunteer", label="Volunteer")], moments=[],
                  tiles=[dict(id=f"step-{i}-{n}", role="volunteer", surface=surface["id"],
                              moment="setup" if i == n == 0 else "normal",
                              label="Open the branch catalog" if i == n == 0 else
                              f"Record step {n + 1} for {surface['label'].lower()} in the branch log.")
                         for i, surface in enumerate(surfaces) for n in range(8)],
                  links=[], gaps=[], outOfScope=[dict(id="shipping", label="Postal delivery")])

    def provider(question):
        kind = question["kind"]
        if kind == "LEAD2-ALIGN" and expanding(question):
            answer = dict(reason="Expand the library workflows.", ideas=ideas, thin=[])
        elif kind == "LEAD2-ALIGN":
            answer = understanding(dict(
                reason="Make the library easy to run.", product_name="Seed library",
                idea_headline="Volunteers can lend and track seeds across a shift.",
                size="small", size_reason="One branch", in_scope=["Run the local branch desk"],
                questions=[dict(question=q, recommended="Use the branch policy", recommended_means="Keep one rule.",
                                alternative="Let each branch choose", alternative_means="Allow a local policy.")
                           for q in questions],
                person=[dict(ref="volunteer", role="Volunteer")],
                placements=[dict(tile="step-0-0", stories=["manual", "browse"], feature="", scope="in",
                                 confidence="asked for", decision="", why="Both start at the catalog.")],
                story=[dict(ref="manual", title="Print a desk guide", story="Print the desk guide.", surface="cap-0"),
                       dict(ref="loan", title="Lend a seed packet", story="Lend a seed packet.", surface="cap-1"),
                       dict(ref="browse", title="Browse the catalog", story="Browse the catalog.", surface="cap-0")],
                link=[dict(source=ref, targets=["manual", "loan", "browse"]) for ref in ("brief", "volunteer")]),
                mapped=mapped)
        elif kind == "LEAD2-SPEC":
            stories = dict(line[1:].split("] ", 1) for line in question["facts"]["Current proposal"].splitlines()
                           if line.startswith("[s"))
            manual = next(ref for ref, node in stories.items() if json.loads(node)["title"] == "Print a desk guide")
            answer = dict(reason="Make the guide printable and prepare returns.",
                          story=[dict(ref=manual, title="Print a desk guide", story="Print the desk guide.",
                                      surface="cap-2", core_job_why="Volunteers need it.", core_job=True),
                                 dict(ref="find-return", title="Find a returned packet", story="Find a returned packet.",
                                      surface="cap-2", core_job_why="Volunteers need it.", core_job=True),
                                 dict(ref="help", title="Ask for help", story="Ask for help.",
                                      surface="unknown-surface", core_job_why="Volunteers need it.", core_job=True)],
                          promise=[dict(ref="guide", title="Desk guide is printable", action="Print the guide",
                                        result="The guide prints", not_met_if="A blank page prints")],
                          # Existing graph nodes include kind. Echoing that or another extra field
                          # used to pause the run before review despite the usable check.
                          check=[dict(kind="check", ref="read", action="Open the printed guide",
                                      expected="The steps are readable", extra=True)],
                          link=[dict(source=manual, targets=["guide"]), dict(source="guide", targets=["read"]),
                                dict(source="brief", targets=["find-return", "help"])],
                          build_order=[dict(outcome="Run the seed library", stories=[*stories, "find-return", "help"])])
        elif kind == "REVIEW":
            answer = dict(reason="Check the planned workflows.", findings="The print path has a check.")
        else:
            raise AssertionError(kind)
        return json.dumps(dict(answer=answer))

    def reply(run, option, *choices):
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[
            dict(groupId=group, optionId=pick) for group, pick in [("round", option), *choices]])

    run = Run(product, tmp_path / "workers", "Help volunteers run a local seed library.", {}, provider, None)
    align_offers = {}
    try:
        assert run.step() == "A"
        align_offers["understand"] = status(run.store)
        reply(run, "confirm")
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        align_offers["expand"] = status(run.store)
        groups = run.store.read(run.store.cursor().decision)["ask"]["groups"]
        reply(run, "review", *((g["id"], "accept") for g in groups if g["id"].startswith("idea:")))
        assert run.step() == "A"
        align_offers["lock"] = status(run.store)
        reply(run, "approve")
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert not run.store.records("provider_reply")[-1][2]["errors"]
        assert run.store.records("answer")[-1][2]["answer"]["check"] == [
            dict(ref="read", action="Open the printed guide", expected="The steps are readable",
                 evidence="", owner_try="")]
        assert run.step() == run.step() == "B"
        payload = status(run.store)
        import asyncio
        answer = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product)}))
        assert not answer.is_error
        short = answer.content[-1].text
        assert all(label in short for label in capabilities)
        full = asyncio.run(frontdoor.server().call_tool("state", {"run": str(product), "full_spec": True}))
        assert not full.is_error
        tree = full.content[-1].text
        assert all(label in tree for label in [*capabilities, *(i["title"] for i in ideas),
                                               *(t["label"] for t in mapped["tiles"]),
                                               "Find a returned packet", "Ask for help", "Print a desk guide",
                                               "Lend a seed packet", "Browse the catalog"])
        assert tree != short and ideas[-1]["title"] not in short
    finally:
        run.close()

    initial = align_offers["understand"]
    original_frame = initial["frames"][-1]
    original_stories = initial["stories"][original_frame["revision"]]
    original_guide = next(story["id"] for story in original_stories if story["label"] == "Print a desk guide")
    history_frame = next(frame for frame in payload["frames"]
                         if frame["revision"] == original_frame["revision"])
    assert any(story["id"] == original_guide and story["surface"] == "cap-0"
               for story in payload["stories"][history_frame["revision"]])

    web = tmp_path / "web"
    template = status_template("status_page.html")
    # Spread the same catalog across branches, including a build too wide for the ring.
    def branches(per_area):
        snapshot = deepcopy(payload)
        frame = snapshot["frames"][-1]
        frame["stage"] = 6
        mapped = snapshot["views"][frame["view"]]["map"]
        refs = list(mapped["stories"])
        mapped["features"] = [
            dict(id=f"desk-{i}", label=f"Desk {i}", surface=f"cap-{i // per_area}",
                 stories=refs[3*i:3*i+3]) for i in range(8)]
        mapped["tree"] = breakdown(mapped, [])
        changed = mapped["features"][-1]["stories"][0]
        snapshot["frames"].insert(-1, dict(frame, storyStates={changed: "failed"}))
        return snapshot

    for name, snapshot in {"": payload, **align_offers, "areas": branches(2), "wide": branches(7)}.items():
        folder = web / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(template, encoding="utf-8")
        (folder / "state.json").write_text(json.dumps(snapshot), encoding="utf-8")
        (folder / "revision").write_text("fixture", encoding="utf-8")

    from functools import partial
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=web)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
        try:
            subprocess.run(["node", "-e", """
const assert = require('node:assert/strict');
require(process.argv[1])(process.argv[2], async ({page}) => {
  page.setDefaultTimeout(5000);
  const expected = JSON.parse(process.argv[3]);
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.setViewportSize({width:430,height:900});
  for (const [path,ids,issues] of expected.offers) {
    await page.goto(process.argv[2] + path + '/');
    await page.locator('#scope > summary').click();
    assert.deepEqual(await page.locator('#scope [data-issue]').evaluateAll(rows=>rows.map(r=>r.dataset.issue)),
      issues);
    assert.deepEqual(await page.locator('#map [data-arc]').evaluateAll(rows=>rows.map(r=>r.dataset.arc).sort()), ids);
    if (path==="understand") assert.ok(await page.locator('#map .node').count());
    await page.locator('[data-map=skeleton]').press("Enter");
    assert.ok(await page.locator('#map .limb').count());
    if (path==="understand") {
      const data = await page.request.get(page.url()+"state.json").then(r=>r.json());
      const frame = data.frames.at(-1);
      const shared = data.views[frame.view].map.tiles.find(t=>t.stories.length>1);
      for (const id of shared.stories) {
        const leaf = page.locator('.leaf[data-id="'+id+'"]');
        await leaf.click();
        const shown = await leaf.innerText();
        assert.ok(shown.includes(data.stories[frame.revision].find(s=>s.id===id).text));
        assert.ok(!shown.includes(shared.label));
      }
    }
  }
  await page.goto(process.argv[2]);
  assert.ok(await page.locator('#map .node').count());
  await page.locator('[data-map=skeleton]').press("Enter");
  await page.locator('[data-sk="depth:1"]').press("Enter");
  const limbs = page.locator('.limb');
  const open = page.locator('.limb[aria-expanded=true]');
  assert.equal(await open.count(),0);
  const catalog = page.getByRole("button",{name:/Catalog/,description:/4.*new/i});
  await catalog.focus();
  assert.ok(await page.getByText(/bar.*feature/i).isVisible());
  const bars = page.locator('.branch').filter({has:catalog}).locator('[title]');
  await bars.first().hover();
  const names = await bars.evaluateAll(items=>items.map(item=>item.title));
  await limbs.first().press("Enter");
  const titles = await page.locator('.leaf[data-kind=story] b').allTextContents();
  assert.equal(titles.length,5);
  assert.ok(titles.every(title=>names.some(name=>name.includes(title))));
  await limbs.nth(1).press("Enter");
  assert.equal(await open.count(),1);
  assert.equal(await limbs.first().getAttribute("aria-expanded"),"false");
  const find = page.locator('input[type=search]');
  await find.pressSequentially("print");
  assert.deepEqual(await page.locator('.leaf[data-kind=story]').evaluateAll(rows=>rows.map(r=>r.dataset.id)),
    [expected.guide]);
  await find.fill("");
  await page.locator('[data-sk="depth:2"]').press("Enter");
  assert.equal(await open.count(),await limbs.count());
  await limbs.first().press("Enter");
  assert.equal(await open.count(),await limbs.count()-1);
  await page.locator('[data-map=ring]').press("Enter");
  await page.locator('#map .node').first().waitFor();
  const returns = page.locator('#map .node').filter({hasText:"Returns"});
  assert.equal(await returns.locator('.story').count(),3);
  assert.equal(await page.locator('#map .node').first().locator('.story').count(),5);
  assert.equal(await page.locator('#scope [data-issue]').count(),0);
  for (const width of [430,1024,1440]) {
    await page.setViewportSize({width,height:900});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    // Measure the responsive layout after the browser has delivered its resize observation.
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const groups = page.locator('#map .node');
    const boxes = await groups.evaluateAll(nodes=>nodes.map(el=>el.getBoundingClientRect()));
    assert.ok(!boxes.some((a,i)=>boxes.slice(i+1).some(b=>
      a.left<b.right && b.left<a.right && a.top<b.bottom && b.top<a.bottom)));
  }
  assert.match(await returns.innerText(),/\\+\\s*3/);
  const found = [];
  for (const group of await page.locator('#map .node').all()) {
    await group.press('Enter');
    const stories = page.locator('dialog [data-id]');
    const ids = await stories.evaluateAll(rows=>rows.map(row=>row.dataset.id));
    found.push(...ids);
    if (ids.includes(expected.guide)) {
      const detail = stories.nth(ids.indexOf(expected.guide));
      await detail.locator('summary').press('Enter');
      assert.deepEqual(await detail.locator('[data-promise]').evaluateAll(rows=>rows.map(r=>r.dataset.promise)),
        expected.promises);
    }
    await page.keyboard.press('Escape');
    assert.ok(await group.evaluate(el=>el===document.activeElement));
  }
  assert.deepEqual(found.sort(),expected.ids);
  // Move between two parts before the browser dispatches the first dialog's close event.
  const reopened = await page.evaluate(async () => {
    const parts = document.querySelectorAll("#map .node"), sheet = document.querySelector("dialog");
    parts[0].click();
    const closed = new Promise(resolve=>sheet.addEventListener("close",resolve,{once:true}));
    sheet.close();
    parts[1].click();
    await closed;
    return sheet.querySelectorAll("[data-id]").length;
  });
  assert.ok(reopened);
  await page.keyboard.press("Escape");
  await page.locator('[data-watch]').press('Enter');
  assert.equal(await page.locator('#map path').count(),0);
  await page.locator('[data-watch]').press('Enter');
  assert.equal(await page.locator('#timeline input').inputValue(),'1');
  assert.equal(await page.locator('[data-proof]').count(),0);
  assert.deepEqual(await page.evaluate(()=>document.getAnimations().map(a=>a.playState)),[]);
  await page.goto(process.argv[2]+"areas/");
  const parts = page.locator(".onSide");
  await parts.first().waitFor();
  assert.equal(await parts.count(),2);
  assert.match(await parts.nth(1).innerText(),/Desk 1/);
  const globe = page.locator(".globe canvas");
  await globe.press("Enter");
  assert.ok(await parts.first().evaluate(el=>el===document.activeElement));
  const seen = [];
  for (let side=0;side<4;side++) {
    for (const part of await parts.all()) {
      await part.press("Enter");
      seen.push(...await page.locator("dialog [data-id]").evaluateAll(rows=>rows.map(r=>r.dataset.id)));
      await page.keyboard.press("Escape");
      assert.ok(await part.evaluate(el=>el===document.activeElement));
    }
    await globe.press("ArrowRight");
  }
  assert.deepEqual(seen.sort(),expected.ids);
  await page.locator("#timeline > summary").press("Enter");
  await page.locator("#timeline input").press("ArrowLeft");
  const failed = parts.filter({has:page.locator(".broken")});
  assert.match(await failed.innerText(),/Desk 7/);
  const changed = await failed.locator("span").innerText();
  await failed.press("Enter");
  assert.ok(changed.includes(await page.locator("dialog summary:has(.broken) b").innerText()));
  await page.keyboard.press("Escape");
  await page.goto(process.argv[2]+"wide/");
  await parts.first().waitFor();
  assert.equal(await parts.count(),7);
  await page.locator('[data-side="1"]').press("Enter");
  assert.equal(await parts.count(),1);
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), f"http://127.0.0.1:{server.server_port}/",
                json.dumps(dict(
                    offers=[(name, sorted(s["id"] for s in item["stories"][item["frames"][-1]["revision"]]),
                             [q["id"] for q in item["views"][item["frames"][-1]["view"]]["issues"]])
                            for name, item in align_offers.items()],
                    guide=original_guide,
                    ids=sorted(s["id"] for s in payload["stories"][payload["frames"][-1]["revision"]]),
                    promises=[row["promise"] for row in payload["trace"][payload["frames"][-1]["revision"]]
                              if any(s["id"] == original_guide for s in row["stories"])],
                ))], check=True, timeout=90)
        finally:
            server.shutdown()
            thread.join()

    assert any("unknown-surface" in message and "unplaced" in message for message in caplog.messages)


@pytest.mark.fast
def test_fresh_lead_resumes_a_pending_legacy_alignment_offer(tmp_path, monkeypatch):
    """An old waiting offer can be superseded by ordinary resume without accepting its lock."""
    from contextlib import closing

    from seldon.lead2.common import chat
    from seldon.lead2.planning.planning_edits import _add_words
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.states import advance

    product = tmp_path / "studio"
    words = "Share the studio queue."
    with closing(Run(product, tmp_path / "workers", words, {}, None, None)) as run:
        spec = SpecStore(run.store)
        _add_words(spec, 0, words, "Record the initial brief")
        answer = run.store.record("answer", {"answer": {"questions": [], "product_name": "Studio"}})
        advance(run.store, "aligned", answer, vision=answer)
        chat.request(run.store, "A", spec.snapshot().revision, [chat.group("round", "How should we continue?",
                     chat.options(("approve", "Lock this vision", "Accept the old offer.")))],
                     proposal=words, summary="Old A", size="small")
        old = run.store.cursor().decision

    def provider(question):
        assert question["kind"] == "LEAD2-ALIGN" and not expanding(question)
        return json.dumps({"answer": understanding(dict(reason="Confirm the studio queue",
                          product_name="Studio", size="small", size_reason="One team"))})

    def drive(_):
        with closing(Run.reopen(product, provider, None)) as run:
            assert run.run().state == "A"
            assert not SpecStore(run.store).pins()
        return frontdoor.state(product)

    monkeypatch.setattr(frontdoor, "spawn", drive)
    assert "resume" in frontdoor.state(product)["next"]
    waiting = frontdoor.resume_run(product)["waitingFor"]
    assert waiting["request"] != old and waiting["subject"]["alignStage"] == "understand"
    assert [option["id"] for option in waiting["ask"]["groups"][-1]["options"]] == [
        "confirm", "confirm-note", "revise", "other"]


@pytest.mark.fast
def test_fresh_lead_retries_typed_corrections(tmp_path):
    """A schema-only retry used to ask for an owner decision before a typed retire could repair the draft."""
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.schema import validation_errors

    old_story = "Write daily totals on paper"
    new_story = "See today's total on the inventory screen"
    prose = "Retire the earlier paper-total story because the screen replaces it."
    failed_drafts = 0

    class Planner:
        def invoke(self, question, _):
            nonlocal failed_drafts
            facts = question["facts"]
            kind = question["kind"]
            if question["execution"]["session"] and "Exact corrections" not in facts:
                assert "missing-story" in question["prompt"]
                fields = question["schema"]["properties"]["answer"]["properties"]
                operations = fields["changes"]["items"]["anyOf"]
                retire = next(op for op in operations if op["properties"]["field"]["enum"] == ["retire"])
                # Model a provider which can emit only schema-valid values.
                candidate = dict(field="retire", id="", value=prose)
                if validation_errors(candidate, retire):
                    candidate["value"], = retire["properties"]["value"]["anyOf"][0]["enum"]
                answer = dict(changes=[dict(field="link", id="link:2", value=None), candidate], correction_note="")
            elif kind == "LEAD2-ALIGN":
                if expanding(question):
                    return json.dumps({"answer": expansion()}), "inventory-planner"
                initial = old_story not in facts["Current proposal"]
                answer = understanding(dict(reason="Plan the daily inventory total",
                              product_name="Inventory", size="small", size_reason="One workflow",
                              idea_headline="See the daily inventory total",
                              story=[dict(ref="paper" if initial else "screen",
                                          story=old_story if initial else new_story)],
                              link=[dict(source="brief", targets=["paper" if initial else "screen"])]))
                if not initial and failed_drafts % 3:
                    assert "story[0].story" in str(facts["Exact corrections"])
                if not initial and failed_drafts < 7:
                    failed_drafts += 1
                    answer["story"][0]["story"] = None
                elif not initial:
                    answer["link"].append(dict(source="brief", targets=["missing-story"]))
            elif kind == "LEAD2-SPEC":
                answer = dict(reason="Deliver the screen", build_order=[dict(outcome=new_story, stories=["s1"])])
            else:
                assert kind == "REVIEW"
                answer = dict(reason="Review the inventory flow", findings="The inventory screen is the plan.")
            return json.dumps({"answer": answer}), "inventory-planner"

    product = tmp_path / "product"
    planner = Planner()
    run = Run(product, tmp_path / "workers", "See the daily inventory total.", {"scriptedUser": True},
              planner, None)

    def reply(words=None):
        offer = frontdoor.state(product)["waitingFor"]
        if words is not None:
            run.user = lambda _: dict(request=offer["request"], replyId=offer["request"], words=words)
        else:
            run.user = lambda _: dict(request=offer["request"], replyId=offer["request"], selections=[
                dict(groupId=group["id"], optionId=group["default"]) for group in offer["ask"]["groups"]
            ])
        return offer

    try:
        assert run.step() == "A"
        reply("Revise the paper workflow into a screen.")
        assert run.step() == "ALIGN"
        for failures in (3, 6):
            paused = run.run()
            assert paused.state == "ALIGN" and paused.failure and failed_drafts == failures
            run.close()
            run = Run.reopen(product, planner, None)
        assert run.step() == "A" and failed_drafts == 7
        stories = {node["story"] for node in SpecStore(run.store).snapshot().graph.nodes.values()
                   if node["kind"] == "story"}
        assert stories == {new_story}
        for stage in ("ALIGN", "A", "L2-SPEC"):
            reply()
            assert run.step() == stage
            if stage == "ALIGN":
                assert run.step() == "A"
        assert run.step() == "L2-REVIEW"
        assert run.step() == "B"
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_coaches_json_then_resumes_with_compact_progress(tmp_path, monkeypatch, status_process):
    """A missing comma needs a useful second prompt. Working-state tests miss idle history on resume."""
    import asyncio

    from seldon.shared import card_run, frontdoor
    from seldon.shared.providers import render_question

    project = tmp_path / "queue"
    answer = _align3_understanding()
    raw = json.dumps(answer)
    bad = raw.replace(', "product_name"', ' "product_name"')
    attempts = iter([bad, raw])

    def planner(question):
        reply = next(attempts)
        if reply == raw:
            assert not card_run.glance(run.store, str(project), {}, [])["needsOwner"]
            for provider in ("codex", "copilot"):
                prompt, _ = render_question(question, provider)
                help_text, error = prompt.split("Error at answer", 1)
                assert "JSON" in help_text and answer["reason"] in help_text
                assert "Expecting ',' delimiter" in error and "column" in error and "character" in error
                assert "Shift queue" in error.splitlines()[0]
        return reply

    with closing(Run(project, tmp_path / "workers", "Keep a shared queue", {}, planner, None)) as run:
        assert run.step() == "A" and _align3_offer(run)["gate"] == "A"
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
    monkeypatch.delenv("SELDON_ON", raising=False)
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)  # Inspect the idle handoff without launching a provider.
    app = frontdoor.server()

    def call(tool, **args):
        result = asyncio.run(app.call_tool(tool, dict(run=str(project), **args)))
        assert not result.is_error
        return result.structured_content or json.loads(result.content[0].text)

    for progress in (call("resume"), call("state")):
        assert progress["state"] == "ALIGN" and progress["next"]
        assert "calls" not in progress and "spec" not in progress
    detail = call("state", full_spec=True)
    assert len(detail["calls"]) == 2 and detail["spec"]


@pytest.mark.fast
def test_fresh_lead_attempt_and_pause_journey(tmp_path, monkeypatch):
    """Schema repair is automatic, while a transport failure still gives an actionable pause.

    The approval journey cannot catch hidden retries, raw provider warnings leaking into chat,
    or the idle controller reporting a paused run as active.
    """
    from types import SimpleNamespace

    from seldon.shared import card_run, decisions, frontdoor
    from seldon.lead2.common import chat
    from seldon.lead2.pages.status_read import status

    warning = '{"type":"warning","message":"private diagnostic"}'
    clock = time.time
    monkeypatch.setattr(chat, "time", SimpleNamespace(time=lambda: clock() + 180))
    product = tmp_path / "product"

    class Planner:
        calls = 0

        def invoke(self, question, started):
            self.calls += 1
            progress = frontdoor.state(product)
            assert progress["status"] == "RUNNING" and "resume" not in progress["next"].lower()
            assert progress["attempt"]["number"] == (2 if self.calls == 2 else 1)
            assert "3 min" in progress["reason"] and warning not in progress["reason"]
            if self.calls == 1:
                raise ProviderFailure(f"Provider timed out; {warning}", True, True)
            if self.calls in (2, 3):
                if self.calls == 3:
                    from seldon.shared.providers import render_question

                    assert question["facts"]["Exact corrections"][0]["Errors"] == ["answer.answer.reason: expected string"]
                    prompt, _ = render_question(question)
                    assert prompt.index('{"reason": "12"}') < prompt.index("expected string")
                    assert "got 12" in prompt
                return json.dumps({"answer": understanding({"reason": 12, "product_name": "Shelf",
                                   "idea_headline": "View the shelf", "size": "micro",
                                   "size_reason": "One screen"})}), None
            if self.calls == 5:
                raise ProviderFailure(f"Provider timed out; {warning}", False, True)
            assert "reason: expected string" in str(question["facts"]["Exact corrections"])
            answer = understanding({"reason": "Keep the shelf visible", "product_name": "Shelf", "size": "micro",
                      "size_reason": "One screen", "questions": [], "retire": [],
                      "person": [{"ref": "keeper", "role": "Librarian"}],
                      "story": [{"ref": "shelf", "story": "View the shelf"}],
                      "link": [{"source": "brief", "targets": ["shelf"]},
                               {"source": "keeper", "targets": ["shelf"]}]})
            return json.dumps({"answer": answer}) + "}\n", None  # a stray closing brace is kept, not rejected

    def waiting(_):
        raise decisions.Waiting()

    planner = Planner()
    run = Run(product, tmp_path / "workers", "Show a shared shelf.", {}, planner, waiting)
    try:
        assert run.run().state == "A" and planner.calls == 4
        paused = frontdoor.pause(str(product))
        detail = frontdoor.state(product)
        assert paused["status"] == detail["status"] == "PAUSED"
        pane = status(run.store)
        assert not pane["waiting"] and pane["frames"][-1]["activity"] == "Paused"
        request = detail["waitingFor"]["request"]
    finally:
        run.close()
    reply = {"request": request, "replyId": "revise",
             "selections": [{"groupId": "round", "optionId": "revise"}]}
    run = Run.reopen(product, planner, lambda _: reply)
    try:
        assert run.run().state == "ALIGN" and planner.calls == 5
        failed = frontdoor.state(product)
        assert failed["status"] == "PAUSED" and failed["reason"] == "The planner timed out."
        assert status(run.store)["timeCost"]["activeStartedAt"] is None
        assert card_run.glance(run.store, str(product), {}, [])["needsOwner"]
        assert warning in run.store.records("provider_failure")[-1][2]["reason"]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_attempt_clock_after_pause_journey(tmp_path, monkeypatch):
    """An unfinished retry stops ticking at pause and its successor starts a fresh clock.

    The completed-attempt cases cannot catch an interrupted attempt resurfacing at resume.
    Exercise the front-door pause, controller run loop, and the browser's cached status reader.
    """
    import subprocess
    from contextlib import closing
    from types import SimpleNamespace

    from seldon.lead2.common import chat
    from seldon.lead2.pages.status_run_pages import Projection
    from seldon.shared import frontdoor, inference
    from seldon.shared.store import Store

    product = tmp_path / "product"
    marker = tmp_path / "in-retry"
    side = frontdoor.side(product)
    side.mkdir()
    now = time.time()
    monkeypatch.setenv("PYTHONPATH", str(Path(frontdoor.__file__).resolve().parents[2]))
    script = """
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from seldon.shared import inference
from seldon.shared.providers import ProviderFailure
from seldon.shared.run import Run

product, workers, marker = map(Path, sys.argv[1:4])

class Planner:
    calls = 0
    elapsed = 0

    def invoke(self, question, started):
        self.calls += 1
        if self.calls == 1:
            self.elapsed = 12
            raise ProviderFailure("Provider timed out.", True, True)
        marker.touch()
        sys.stdin.read()

planner = Planner()
inference.time = SimpleNamespace(time=lambda: float(sys.argv[4]), monotonic=lambda: planner.elapsed)
with closing(Run(product, workers, "Show a shared shelf.", {}, planner, None)) as run:
    run.run()
"""
    monkeypatch.setattr(chat, "time", SimpleNamespace(time=lambda: now))
    with subprocess.Popen([sys.executable, "-c", script, str(product), str(tmp_path / "workers"),
                           str(marker), str(now - 959)], stdin=subprocess.PIPE) as child:
        try:
            side.joinpath("controller.json").write_text(json.dumps({"pid": child.pid}), encoding="utf-8")
            deadline = time.monotonic() + 10
            while not marker.exists():
                assert child.poll() is None and time.monotonic() < deadline
                time.sleep(.01)
            with closing(Store(product, readonly=True)) as store:
                projection = Projection((), store, "journey")

                def browser():
                    return json.loads(projection.read(full=True)[1])["timeCost"]

                live = frontdoor.state(product)
                assert live["attempt"] == {"number": 2, "elapsedSeconds": 959, "role": "planner"}
                assert live["calls"][-1]["elapsedSeconds"] is None
                before = browser()
                assert (before["active"], before["activeStartedAt"]) == ("planning_pre_spec", now - 959)
                booked = before["phases"]["planning_pre_spec"]
                assert booked["rounds"] == 2 and booked["seconds"] == 12

                frontdoor.pause(str(product))
                paused = frontdoor.state(product)
                assert paused["status"] == "PAUSED" and "attempt" not in paused
                at_pause = browser()
                assert paused["calls"] == live["calls"] and at_pause["phases"] == before["phases"]

                resumed = []
                monkeypatch.setattr(inference, "time", SimpleNamespace(
                    time=lambda: now - 7, monotonic=time.monotonic))

                def provider(question):
                    resumed.append((frontdoor.state(product), browser()))
                    raise ProviderFailure("Provider timed out.", False, True)

                with closing(Run.reopen(product, provider, None)) as run:
                    step = run.step

                    def before_step():
                        # The run loop has published resume and owns the lease. The next
                        # question and attempt will be published only after these reads.
                        resumed.append((frontdoor.state(product), browser()))
                        return step()

                    run.step = before_step
                    run.run()
                (gap, at_resume), (current, at_call) = resumed
                assert gap["status"] == current["status"] == "RUNNING"
                assert (at_pause["activeStartedAt"], gap.get("attempt"), at_resume["activeStartedAt"]) == (
                    None, None, None)
                assert "Attempt" not in gap["reason"] and "Attempt 1, 7 s elapsed." in current["reason"]
                assert at_pause["active"] is at_resume["active"] is None
                assert gap["calls"] == live["calls"] and at_resume["phases"] == before["phases"]
                assert current["attempt"] == {"number": 1, "elapsedSeconds": 7, "role": "planner"}
                assert current["calls"][:-1] == live["calls"]
                assert (at_call["active"], at_call["activeStartedAt"]) == ("planning_pre_spec", now - 7)
                assert at_call["phases"]["planning_pre_spec"] == {**booked, "rounds": 3}
        finally:
            if child.poll() is None:
                child.kill()

def _align3_question(key):
    return dict(id=f"q{key}", question=f"How should shift {key} close?", recommended="Save",
                recommended_means="Keep a record.", alternative="Print", alternative_means="Use paper.")


def _align3_idea(key, **changes):
    return dict(id=key, title=f"Review {key}", story=f"Let a lead review {key} in the queue.",
                why="Catch an incomplete handoff.", cost="One day, estimated.", people=[], surface="main",
                revises="") | changes


def _align3_run(tmp_path, answer, grow, *, plan=None):
    class Planner:
        def invoke(self, question, started):
            if question["kind"] == "LEAD2-SPEC":
                return json.dumps({"answer": plan(question)}), "stub-align3"
            fields = question["schema"]["properties"]["answer"]["properties"]
            draft = grow(question) if expanding(question) or "changes" in fields else answer
            if "ideas" in fields and "topics" not in fields:
                draft = {**draft, "ideas": [{k: v for k, v in row.items() if k != "id"}
                                            for row in draft.get("ideas", [])]}
                draft.pop("topics", None)
            if "map" in fields and "sameAs" not in fields["map"]["properties"]["gaps"]["items"]["properties"]:
                draft = {**draft, "map": {**draft["map"], "gaps": [
                    {k: v for k, v in row.items() if k != "sameAs"} for row in draft["map"]["gaps"]]}}
            return json.dumps({"answer": draft}), "stub-align3"

    return Run(tmp_path / "queue", tmp_path / "workers", "Keep the shift queue accurate.", {}, Planner(), None)


def _align3_understanding(**fields):
    return understanding(dict(reason="Keep a shared queue", product_name="Shift queue", size="small",
                              size_reason="One shared view", person=[dict(ref="lead", role="Shift lead")],
                              **fields))


def _align3_offer(run):
    return run.store.read(run.store.cursor().decision)


def _align3_reply(run, *picks, words=None):
    request = run.store.cursor().decision
    run.user = lambda item: dict(request=request, replyId=f"reply-{request}", selections=[
        dict(groupId=group, optionId=option, **({"text": text[0]} if text else {}))
        for group, option, *text in picks
    ], **({"words": words} if words else {}))
    return run.step()


def _align3_enter_expand(run):
    assert run.step() == "A"
    assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
    assert run.step() == "A"


@pytest.mark.fast
@pytest.mark.parametrize("scope", ["in", "out", "open", None])
def test_fresh_lead_existing_project_correction_placement(tmp_path, scope):
    from seldon.shared.providers import render_question

    accessible = scope is not None
    needs_placement = scope in {"open", None}
    project = tmp_path / "project"
    project.mkdir()
    base = gitwork.init(project)
    guide = project / "README.md"
    guide.write_text("Shift leads review the queue.")
    gitwork.git(project, "add", "README.md")
    base = gitwork.commit(project, gitwork.git(project, "write-tree"), base)
    gitwork.git(project, "update-ref", "HEAD", base)
    guide.write_text("Uncommitted change.")
    correction = "Show the queue history."

    def planner(q):
        facts = q["facts"]
        if q["kind"] == "LEAD2-EXISTING-PROJECT":
            folder = Path(q["execution"]["inspectProject"])
            assert not (folder / ".git").exists()
            if not accessible:
                return json.dumps(dict(macro_paths=[], working=[], in_progress=["Unavailable"], decisions=[]))
            text = (folder / "README.md").read_text()
            return json.dumps(dict(macro_paths=["README.md"], working=[text], in_progress=[], decisions=[]))
        if expanding(q):
            prompts = [v for k, v in facts.items() if k.startswith("Not placed yet")]
            assert prompts == ([{"history": correction}] if needs_placement else [])
            return json.dumps(expansion())
        if "Product understanding" not in facts:
            if accessible:
                assert "Shift leads review the queue." in render_question(q)[0]
            return json.dumps(_align3_understanding())
        answer = _align3_understanding(
            named=[dict(id="history", kind="step", quote=correction, person="lead", reason="Requested history")],
            turn=[dict(kind="propose", text=correction, focus=["history"], payoff="Trace changes",
                       cost="One view", branches=[])],
            story_edits=[dict(ref="log", story=correction)] if scope == "in" else [],
            placements=[dict(tile="history", stories=["log"] if scope == "in" else [], feature="History", scope=scope,
                             confidence="asked for", decision="", why="Needs saved logs.")] if accessible else [])
        answer["map"]["tiles"][0]["id"] = "history"
        return json.dumps(answer)

    with closing(Run(project, tmp_path / "workers", "Keep a queue", {}, planner, None,
                     existing_candidate=base)) as run:
        run.step()
        assert run.step() == "A"
        assert _align3_reply(run, words=correction) == "ALIGN"
        assert run.step() == "A"
        offer = _align3_offer(run)
        record = run.store.read(offer["subject"]["alignment"])
        assert record["deferred"] == ([correction + " — Needs saved logs."] if scope == "out" else [])
        assert record["unresolved"] == ([correction + " — Not placed yet"] if needs_placement else [])
        assert ("Deferred · " in offer["ask"]["delta"]) == (scope == "out")
        if accessible:
            assert [t["scope"] for t in record["map"]["tiles"] if t["id"] == "history"] == [scope]
        if scope == "in":
            from seldon.lead2.pages.status_read import status
            page = status(run.store)
            [feature] = page["stories"][record["revision"]]
            assert feature["surface"] == record["map"]["tiles"][0]["surface"]
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
        assert run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        if not accessible:
            assert "Project not inspected" in _align3_offer(run)["ask"]["delta"]
    assert guide.read_text() == "Uncommitted change."


@pytest.mark.fast
@pytest.mark.parametrize("missing", [False, True])
def test_fresh_lead_step_order_needs_no_link_repair(tmp_path, missing):
    """A previous round owns the step IDs. A missing story beside a redundant step still needs repair."""
    from seldon.lead2.store import SpecStore

    work = ["Import the shift totals", "Reconcile the queue", "Publish the report"]
    repairs = []

    def planner(question):
        facts = question["facts"]
        if expanding(question):
            ref, = [line.split("]")[0][1:] for line in facts["Current proposal"].splitlines()
                    if line.startswith("[s")]
            return json.dumps(dict(expansion(), step_coverage=[
                dict(step="send", features=[ref]), dict(step="balance", features=[])]))
        if "Draft links" in facts:
            repairs.append(question["prompt"])
            # Each patch resolves its target but can expose another invalid target at the same address.
            target = f"missing-story-{len(repairs)}"
            assert missing and target in repairs[-1], repairs[-1]
            bad, = [key for key, row in facts["Draft links"].items() if target in row["targets"]]
            value = dict(source="brief", targets=[f"missing-story-{len(repairs) + 1}"])
            change = dict(field="link", id=bad, value=value if len(repairs) < 5 else None)
            return json.dumps(dict(changes=[change], correction_note=""))
        if "Product understanding" not in facts:
            return json.dumps(_align3_understanding(named=[
                dict(id=key, kind="step", quote=quote, person="lead", reason="")
                for key, quote in zip(("load", "balance"), work[:2], strict=True)]))
        links = [dict(source="brief", targets=["preview"]),
                 dict(source="$load", targets=["balance"]), dict(source="balance", targets=["send"]),
                 dict(source=work[0], targets=work[1:])]
        if missing:
            links.append(dict(source="brief", targets=["missing-story-1"]))
        answer = _align3_understanding(build_work=work, link=links, story=[dict(ref="report", story=work[-1])],
            named=[dict(id="send", kind="step", quote=work[-1], person="lead", reason="")])
        answer["map"]["tiles"][0]["id"] = "preview"
        return json.dumps(answer)

    run = Run(tmp_path / "queue", tmp_path / "workers", ". ".join(work[:2]), {}, planner, None)
    try:
        assert run.step() == "A"
        assert _align3_reply(run, words=work[-1]) == "ALIGN"
        assert run.step() == "A" and len(repairs) == (5 if missing else 0)
        offer = _align3_offer(run)
        assert run.store.read(offer["subject"]["alignment"])["build_work"] == work
        graph = SpecStore(run.store).snapshot().graph
        (source, target), = graph.links
        assert graph.nodes[source]["words"] == work[-1] == graph.nodes[target]["story"]
        if not missing:
            from seldon.shared import owner_card_views
            assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
            assert run.step() == "A"
            assert _align3_reply(run, ("round", "review")) == "A"
            card = owner_card_views.offer(run.store, "queue", run.store.cursor().decision, _align3_offer(run))
            risks = card["approval"]["risks"]
            assert any(work[1] in row for row in risks) and all(work[-1] not in row for row in risks)
            assert work[1] in owner_card_views.describe(owner_card_views.compact(card))
            assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_lock_accounts_for_each_owner_request(tmp_path):
    from seldon.shared import owner_card_views

    named = [dict(id=key, kind=kind, quote=words, person=person, reason="Discussed")
             for key, kind, words, person in [
                 ("staff", "user", "shift leads", "lead"), ("guest", "user", "guest auditors", ""),
                 ("logs", "topic", "daily logs", ""), ("paper", "topic", "paper copies", ""),
                 ("audit", "topic", "weekend audit", ""), ("alerts", "step", "send warnings", "")]]
    question = dict(_align3_question(1), question="Include paper copies?", recommended="Skip paper")
    first = _align3_understanding(named=named, questions=[question],
                                 story=[dict(ref="log", story="Save daily logs")],
                                 link=[dict(source="lead", targets=["log"])])

    def grow(q):
        decision, = q["facts"]["Recorded product answers"]
        return dict(expansion(), step_coverage=[
            dict(step="logs", features=["s1"]), dict(step="paper", features=[], decision=decision),
            dict(step="audit", features=["unknown"], decision="missing")])

    with closing(_align3_run(tmp_path, first, grow)) as run:
        assert run.step() == "A"
        assert _align3_reply(run, ("q1", "o1"), ("round", "confirm")) == "ALIGN"
        assert run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        offer = _align3_offer(run)
        card = owner_card_views.offer(run.store, "queue", run.store.cursor().decision, offer)
        short = owner_card_views.describe(owner_card_views.compact(card))
        assert "Yes, with these open" in short
        for words in ("weekend audit", "guest auditors", "send warnings"):
            assert words in short and words in offer["ask"]["delta"]
        risks = " ".join(card["approval"]["risks"])
        assert all(words not in risks for words in ("daily logs", "shift leads", "paper copies"))
        assert any("paper copies" in row and "Skip paper" in row for row in card["approval"]["excluded"])


@pytest.mark.fast
def test_fresh_lead_align3_repairs_uncovered_owner_topics(tmp_path):
    """A fake provider returns a dangling idea ID. The bound owner offer needs a real idea or a reason."""
    from seldon.lead2.planning.planner_check import check

    direction = "Focus on reminders and weekend staffing."
    ideas = [_align3_idea("queue")]
    topics = [dict(id="reminders", topic="Reminders", ideaIds=["missing"], reason=""),
              dict(id="staffing", topic="Weekend staffing", ideaIds=[], reason="Staffing is set outside this tool.")]

    def grow(question):
        facts = question["facts"]
        if facts.get("Rejected draft addresses"):
            return dict(changes=[
                dict(field="ideas", id="", value=_align3_idea("reminders")),
                dict(field="topics", id="reminders", value={**topics[0], "ideaIds": ["reminders"]}),
            ], retry=[], cannot_complete=[], correction_note="")
        if direction in facts.get("Earlier replies", []):
            return {**expansion(), "ideas": ideas, "topics": topics}
        return expansion()

    run = _align3_run(tmp_path, _align3_understanding(), grow)
    try:
        _align3_enter_expand(run)
        assert _align3_reply(run, ("round", "more"), words=direction) == "ALIGN"
        assert run.step() == "A"
        offer = _align3_offer(run)["ask"]
        assert "Staffing is set outside this tool." in offer["delta"]
        drafts = [row for _, _, row in run.store.records("question") if direction in row["facts"].get("Earlier replies", [])]
        [draft] = drafts
        assert any("Reminders" in error for error in check(
            {"answer": {**expansion(), "ideas": ideas, "topics": topics}}, draft))
        assert any(group["question"].endswith("Review reminders") for group in offer["groups"])
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_align3_lock_words_receive_one_expansion(tmp_path):
    """A missing item at Lock must be visible on the very next Lock offer."""
    from seldon.shared import cli, frontdoor

    def say(text):
        cli.cli_answer(str(run.project), text, run.store.cursor().decision)
        run.user = lambda item: frontdoor.delivery(run.project, item)
        return run.step()

    def label(option):
        return next(o["label"] for g in _align3_offer(run)["ask"]["groups"] if g["id"] == "round"
                    for o in g["options"] if o["id"] == option)

    words = None
    contradiction = "The handoff is for dispatchers instead of shift leads."

    def grow(question):
        direction = question["facts"].get("Earlier replies", [])
        if contradiction in direction:
            return {**expansion(), "reopenUnderstanding": "The owner changed who uses the handoff."}
        if words and words in direction:
            return {**expansion(), "ideas": [_align3_idea("drafts")],
                    "topics": [dict(id="drafts", topic="Drafts", ideaIds=["drafts"], reason="")]}
        return dict(expansion(), ideas=[_align3_idea("backup"), _align3_idea("archive")])

    run = _align3_run(tmp_path, _align3_understanding(), grow)
    try:
        assert run.step() == "A"
        assert say("  " + label("confirm").swapcase() + ".  ") == "ALIGN"
        assert run.step() == "A" and _align3_offer(run)["subject"]["alignStage"] == "expand"
        duplicate = next(o["label"] for g in _align3_offer(run)["ask"]["groups"]
                         if g["id"].startswith("idea:") for o in g["options"] if o["id"] == "accept")
        assert say(duplicate) == "ALIGN"
        assert run.store.records("user_words")[-1][2]["ownerWords"] == duplicate
        assert run.step() == "A"
        assert say(label("review")) == "A"
        words = label("approve") + " only after adding a way to save a handoff draft."
        assert say(words) == "ALIGN"
        assert run.store.records("user_words")[-1][2]["ownerWords"] == words
        assert run.step() == "A"
        offer = _align3_offer(run)
        assert offer["subject"]["alignStage"] == "lock"
        assert any(group["question"].endswith("Review drafts") for group in offer["ask"]["groups"])
        assert _align3_reply(run, words=contradiction) == "ALIGN"
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        reopened = _align3_offer(run)
        assert reopened["subject"]["alignStage"] == "understand"
        assert "The owner changed who uses the handoff." in reopened["ask"]["delta"]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_align3_pass_disposes_only_displayed_unticked_ideas(tmp_path, monkeypatch):
    """The next card keeps deferred ideas, and an explicit owner request can revive a passed one."""
    import asyncio
    from seldon.lead2.pages.status_read import status
    from seldon.shared import frontdoor


    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    app = frontdoor.server()
    direction = "Bring back the backup review."
    def grow(question):
        prior = question["facts"].get("Expansion ideas and dispositions")
        if not prior:
            return {**expansion(), "ideas": [_align3_idea("handoff", revises="s1"),
                                             *(_align3_idea(key) for key in ("backup", "notes", "history"))]}
        passed = next(row for row in prior if row["title"] == "Review backup")
        return {**expansion(), "ideas": [_align3_idea("backup", revises=passed["id"])]}

    initial = _align3_understanding(story=[dict(ref="queue", story="Read the queue.", surface="main")])
    run = _align3_run(tmp_path, initial, grow)
    try:
        _align3_enter_expand(run)

        def call(name, **values):
            result = asyncio.run(app.call_tool(name, values))
            assert not result.is_error, result
            return result.structured_content

        state = call("state", run=str(run.store.project), request=run.store.cursor().decision)
        _card_browser(tmp_path, state, call, """
  await button(/Add this idea/).first().click();
  await card.locator("summary:not(#outline summary)").filter({hasText:"Review backup"}).click();
  await card.locator("summary:not(#outline summary)").filter({hasText:"Review notes"}).click();
  await button(/Pass these 2.*backup.*notes/).click();
  await button("Review the vision").click();
  await card.getByText(/Submitted · waiting/).waitFor();
""")
        run.user = lambda item: frontdoor.delivery(run.store.project, item)
        assert run.step() == "A"
        ideas = {row["title"]: row["status"] for row in status(run.store)["understanding"]["ideas"]}
        assert ideas == {"Review handoff": "accepted", "Review backup": "passed", "Review notes": "passed",
                         "Review history": "proposed"}
        upcoming = _align3_offer(run)["ask"]["groups"]
        assert [g["question"] for g in upcoming if g["id"].startswith("idea:")] == ["Shift queue · Review history"]
        assert _align3_reply(run, ("round", "more")) == "ALIGN"
        assert run.step() == "A"
        assert all(not g["question"].endswith("Review backup") for g in _align3_offer(run)["ask"]["groups"])
        assert _align3_reply(run, ("round", "more"), words=direction) == "ALIGN"
        assert run.step() == "A"
        assert any(g["question"].endswith("Review backup") for g in _align3_offer(run)["ask"]["groups"])
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_confirm_with_unreviewed_map_and_ideas(tmp_path):
    """Small note journeys never overflowed. A page must not consume a stage decision or invent answers."""
    from seldon.lead2.store import SpecStore

    note = "Consider storm cover during handoff."
    handoff = "Keep it local."
    answer = _align3_understanding(questions=[_align3_question(i) for i in range(1, 6)],
                                   story=[dict(ref="draft", story="Review the draft handoff")],
                                   link=[dict(source="brief", targets=["draft"])])
    answer["map"]["tiles"] = [dict(id=f"step{i}", role="lead", moment="normal", surface="main",
                                   label=f"Review item {i}") for i in range(22)]
    answer["map"]["gaps"] = [dict(id="backup", role="lead", moment="normal", label="Who covers absences?",
                                  sameAs="", options=[dict(id="deputy", label="Deputy",
                                                          price=dict(text="Same shift", estimated=False))])]
    answer["concerns"] = [dict(question=k, disposition="assume", why="Can change before launch.")
                          for k in ["q2", "q3", "q4", "q5", "gap:backup"]]
    inputs = []

    def planner(question):
        if question["kind"] == "LEAD2-SPEC":
            assert question["facts"]["Owner direction at Vision Lock"] == [handoff]
            return json.dumps(dict(answer=dict(reason="Trace the handoff",
                build_order=[dict(outcome="Review the draft", stories=["s1"])])))
        if not expanding(question):
            return json.dumps(dict(answer=answer))
        inputs.append(question["facts"])
        if question["facts"].get("Checking explicit Lock with planning note"):
            return json.dumps(dict(answer=dict(expansion(), synthesis=answer["synthesis"],
                note_effect=[dict(effect="handoff", why="Local build.")])))
        return json.dumps(dict(answer=dict(expansion(), ideas=[_align3_idea(str(i)) for i in range(5)],
                                           readiness=[dict(ready=True, why="Ready for local use.")])))

    run = Run(tmp_path / "desk", tmp_path / "workers", "Check the shifts.",
              {"ownerCards": True}, planner, None)
    try:
        assert run.step() == "A"
        first = _align3_offer(run)
        assert len(first["ask"]["map"]["tiles"]) == 22 and "q5" in {g["id"] for g in first["ask"]["groups"]}
        assert _align3_reply(run, ("q1", "o2"), ("round", "confirm-note", note)) == "ALIGN"
        assert run.step() == "A"
        offer = _align3_offer(run)
        assert offer["subject"]["alignStage"] == "expand"
        assert inputs[0]["Earlier replies"].count(note) == 1
        assert note not in offer["ask"]["delta"] + offer["ask"]["proposal"]
        open_items = inputs[0]["Open product questions from the previous offer"]
        assert "Deputy" in open_items["gap:backup"] and "Save" in open_items["q5"]
        assert "q1" not in open_items
        assert _align3_reply(run, ("round", "review")) == "A"
        lock = _align3_offer(run)
        assert lock["subject"]["alignStage"] == "lock"
        for card in (offer, lock):
            lines = card["ask"]["delta"].splitlines()
            for question, recommendation in (("shift 5", "Save"), ("absences", "Deputy")):
                assert any(question in line and recommendation in line and "assumed — change anytime" in line
                           for line in lines)
            assert not any("shift 1" in line and "assumed" in line for line in lines)
            assert len([g for g in card["ask"]["groups"] if g["id"].startswith("idea:")]) == 5
        assert "Review item 21" in lock["ask"]["proposal"]
        assert "review 0 in the queue" not in lock["ask"]["proposal"]
        assert _align3_reply(run, ("round", "approve-note"), words=handoff) == "ALIGN"
        assert not run.store.cursor().A
        assert run.step() == "L2-SPEC"
        spec = SpecStore(run.store)
        pinned = spec.snapshot(spec.pins()["A"])
        assert pinned.parent == lock["subject"]["lead2_revision"]
        assert {n["decision"] for n in pinned.graph.nodes.values() if n.get("owner_choice") is False} == {
            "Who covers absences? Deputy", *(f"How should shift {i} close? Save" for i in range(2, 6))}
        assert run.step() == "L2-REVIEW"
    finally:
        run.close()


def _check_look_gallery_browser(tmp_path, payload, state, previews, card_html, approved_html):
    from seldon.lead2.pages.status_home import status_template
    from seldon.shared import frontdoor

    fixture = tmp_path / "gallery.json"
    fixture.write_text(json.dumps(dict(status=payload, card=state, previews=previews,
                                       page=status_template("status_page.html"), app=card_html, approved=approved_html)), encoding="utf-8")
    browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
    subprocess.run(["node", "-e", """
const fs = require('node:fs'), assert = require('node:assert/strict');
const data = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const host = 'http://127.0.0.1:48123';
require(process.argv[1])('about:blank', async ({page}) => {
  await page.route(host + '/**', route => {
    const name = new URL(route.request().url()).pathname;
    if (name === '/state.json') return route.fulfill({json: data.status});
    if (name === '/revision') return route.fulfill({body: 'fixture'});
    return route.fulfill({contentType: 'text/html', body: ({'/card': data.app, '/approved': data.approved})[name] || data.page});
  });
  await page.goto(host);
  const gallery = page.locator('#mockOptions');
  for (const [width, height] of [[1280, 900], [390, 844]]) {
    await page.setViewportSize({width, height});
    await gallery.getByRole('heading', {name: 'Dispatch board', exact: true}).waitFor();
    for (const theme of ['Clear', 'Warm']) {
      const dispatch = gallery.frameLocator(`iframe[title="${theme} · Dispatch board"]`);
      const assign = dispatch.getByRole('button', {name: 'Assign van'});
      await assign.waitFor();
      assert.equal(await assign.evaluate(el => el.ownerDocument.defaultView.innerWidth), 1440);
      const thumb = gallery.locator(`iframe[title="${theme} · Dispatch board"]`);
      await page.waitForFunction(frame => {
        const outer = frame.parentElement.getBoundingClientRect();
        const inner = frame.getBoundingClientRect();
        return Math.abs(inner.width - outer.width) < 1 && Math.abs(inner.height - outer.height) < 1;
      }, await thumb.elementHandle());
      const box = await thumb.boundingBox();
      assert.ok(box.width < width && Math.abs(box.height / box.width - 900 / 1440) < .001);
      const stock = gallery.frameLocator(`iframe[title="${theme} · Stock room"]`);
      await stock.getByText('Reserve stock').waitFor();
    }
    assert.equal(await gallery.getByText('Screen not drawn').count(), 2);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }

  const opened = page.waitForEvent('popup');
  await gallery.getByRole('link', {name:'Open full size Warm · Stock room'}).click();
  const tab = await opened;
  const selected = tab.frameLocator('iframe').getByText('Reserve stock');
  await selected.waitFor();
  assert.deepEqual(await selected.evaluate(el => {
    const win = el.ownerDocument.defaultView;
    return [win.innerWidth, win.innerHeight];
  }), [390, 844]);
  await tab.close();
  await page.evaluate(({card, previews}) => {
    const frame = document.createElement('iframe');
    frame.width = '100%'; frame.height = '800';
    window.addEventListener('message', ({source, data}) => {
      if (source !== frame.contentWindow) return;
      const send = message => source.postMessage({jsonrpc: '2.0', ...message}, '*');
      if (data.method === 'ui/initialize') send({id: data.id, result: {hostCapabilities: {serverTools: {}}, hostContext: {}}});
      if (data.method === 'ui/notifications/initialized') {
        send({method: 'ui/notifications/tool-result', params: {structuredContent: card}});
      }
      if (data.method === 'tools/call') send({id: data.id, result: {structuredContent: card}});
      if (data.method === 'resources/read') {
        send({id: data.id, result: {contents: [{text: previews[data.params.uri]}]}});
      }
    });
    frame.src = '/card'; frame.id = 'owner'; document.body.replaceChildren(frame);
  }, {card: data.card, previews: data.previews});
  const card = page.frameLocator('#owner');
  await card.getByRole('heading', {name: 'Choose a look'}).waitFor();
  for (const theme of ['Clear', 'Warm']) {
    await card.frameLocator(`iframe[title="${theme} · Dispatch board"]`).getByText('Assign van').waitFor();
    await card.frameLocator(`iframe[title="${theme} · Stock room"]`).getByText('Reserve stock').waitFor();
    await card.getByText('Screen not drawn').filter({visible: true}).waitFor();
    assert.equal(await card.getByRole('button', {name: 'Use this look'}).isEnabled(), true);
    if (theme === 'Clear') await card.getByRole('button', {name: 'Next look'}).click();
  }
  await page.goto(host + '/approved');
  const stock = page.frameLocator('iframe[title="Stock room"]');
  await stock.getByText('Reserve stock').waitFor();
  assert.equal(await stock.getByRole('heading').evaluate(node => getComputedStyle(node).color), 'rgb(123, 48, 38)');
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(browser), str(fixture)], check=True, timeout=90)


@pytest.mark.fast
def test_fresh_lead_preview_uses_the_approved_look_and_keeps_the_agreed_priority(tmp_path):
    from seldon.lead2.planning import preview_job
    from seldon.shared import owner_cards, owner_card_views

    pending = "Layout approval pending."
    repaired = []

    def planner(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else _align3_understanding(
                story=[dict(ref="find", story="Find a case")])
        elif "Rejected draft addresses" in facts:
            repaired.append(q["prompt"])
            answer = dict(changes=[dict(field="story_edits", id="s1", value=None)], correction_note="")
        elif kind == "LEAD2-SPEC":
            answer = dict(reason="Keep a list", design=[dict(ref="draft", decision="Offer a grid",
                          words=pending, reason="Compare cases")],
                          story_edits=[dict(ref="s1", priority="should", decision="Should, as requested.")],
                          mockups=[dict(id="list", label="List", means="See cases together", css="main{}")],
                          screens=[dict(id="main", stories=["s1"], html="<main>Cases</main>")])
        elif kind == "REVIEW":
            answer = dict(reason="Check the list", findings="Ready",
                          story_edits=[dict(ref="s1", priority="nice")])
        else:
            assert kind == "LEAD2-PREVIEW"
            assert any("List" in choice for choice in facts["Settled"])
            step = dict(when="Start", chapter="Search", uses=["s1"], say="Lee searches.", app="One match",
                        to="", tell="", set=[], ifs=[dict(q="Which layout?", gap="old", answer="")],
                        **{"from": "p0"})
            walk = dict(people=[dict(id="p0", name="Lee", role="Lead")], steps=[step])
            answer = dict(reason="Find a case", a_to_z=dict(walk, moments=[]), joining_later=walk,
                          holds=[], links=[], areas=[], extras=[], gaps=[dict(id="old", quote=pending,
                          question="Which layout should we approve?", options=[
                              dict(label="Grid", means="Compare"), dict(label="List", means="Scan")])])
        return json.dumps(dict(answer=answer))

    with closing(Run(tmp_path / "cases", tmp_path / "workers", "Find a case", {}, planner, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        run.step()
        assert len(repaired) == 1
        assert _align3_reply(run, ("mockup", "list")) == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        preview_job.draw(run.store, planner)
        ref = run.store.cursor().decision
        card = owner_card_views.offer(run.store, "cases", ref, owner_cards.read_offer(run.store, ref))
        assert card["storyState"] == "ready"
        assert not any(group["id"].startswith("day:") for group in card["groups"])
        assert card["priorities"][0]["priority"] == "must"
        assert "as requested" not in card["proposal"]


@pytest.mark.fast
def test_fresh_lead_gallery_follows_confirmed_surfaces(tmp_path):
    """A matching label can hide a reflowed preview or stale redraw. Follow real offers into tabs and approval."""
    import asyncio

    from mcp.server import MCPServer
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor
    from seldon.shared.desktop import MOCK
    from seldon.shared.owner_card_views import URI, Views

    jobs = [
        ("dispatch", "Dispatch board", "Assign today's deliveries",
         "<p><strong>08:30 · North route</strong><br>5 stops · Van 02 ready</p><button>Assign van</button>"),
        ("stock", "Stock room", "Count crates ready for dispatch",
         "<label>Reserve stock</label><meter value='9' max='12'>9 crates</meter><p>9 of 12 crates ready</p>"),
        ("returns", "Returns desk", "Resolve a damaged crate",
         "<p><strong>Return #204</strong><br>Cracked lid · Deposit $12</p><button>Refund deposit</button>"),
    ]
    roles = [dict(id="lead", label="Shift lead")]
    mapped = dict(surfaces=[dict(id=key, label=label, outcome=story) for key, label, story, _ in jobs],
                  roles=roles, moments=[], links=[], gaps=[], outOfScope=[],
                  tiles=[dict(id=key, role="lead", moment="normal", label=story, surface=key)
                         for key, _, story, _ in jobs])
    initial = _align3_understanding(
        story=[dict(ref=key, story=story, surface=key) for key, _, story, _ in jobs],
        link=[dict(source=source, targets=[key for key, _, _, _ in jobs]) for source in ("brief", "lead")])
    initial["map"] = mapped

    changes = []
    directions = [dict(id="clear", label="Clear", means="Scan jobs in daylight.",
                       css="main{display:grid;color:#123454}"),
                  dict(id="warm", label="Warm", means="Read jobs in a low-lit room.",
                       css="aside{float:right}h1{color:#7b3026}")]

    def plan(question):
        facts = question["facts"]
        if "Shared CSS" in facts:
            if "Existing screens" in facts:
                return dict(drawings=[dict(surface="stock", look="warm",
                                           html="<main><h1>Stock room</h1><p>9 crates available</p></main>")])
            if "mockups" in question["schema"]["properties"]["answer"]["properties"]:
                return dict(screens=[], mockups=directions, correction_note="")
            assert "returns" in question["prompt"]
            return dict(screens=[], correction_note="")
        if "Owner's look reply" in facts:
            changes.append(facts["Owner's look reply"])
        handles = {text: next(line[1:].split("] ", 1)[0] for line in question["facts"]["Current proposal"].splitlines()
                              if text in line and '"kind":"story"' in line)
                   for _, _, text, _ in jobs}
        screens = [dict(id=key, stories=[handles[story]],
                        width=390 if key == "stock" else 1440, height=844 if key == "stock" else 900,
                        drawings=[dict(look="clear", html=f"<main><h1>{label}</h1>{control}</main>"),
                                  dict(look="warm", html=f"<aside>{control}</aside><h1>{label}</h1>"
                                       f"<p>{story} · Revision {len(changes)}</p>")])
                   for key, label, story, control in jobs]
        if len(changes) == 2:
            screens[1]["drawings"].pop()  # Only one composition needs repair.
            screens[1]["stories"].append(handles[jobs[0][2]])  # Extra ref belongs to dispatch.
        else:
            screens.pop()  # The planner omits the returns desk, even after correction.
        return dict(reason="Compare directions on the daily jobs", screens=screens,
                    screen_css="body{margin:0;font:15px system-ui}",
                    mockups=[] if len(changes) == 1 else directions,
                    build_order=[dict(outcome="Run the shift", stories=list(handles.values()))])

    run = _align3_run(tmp_path, initial, lambda _: expansion(), plan=plan)
    try:
        _align3_enter_expand(run)
        assert _align3_reply(run, ("round", "review")) == "A"
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        run.step()
        # A redraw with a missing direction list must keep the new drawings through repair.
        assert _align3_reply(run, ("mockup", "redraw", "Lead with the van")) == "L2-SPEC"
        run.step()
        assert "Revision 1" in status(run.store)["mockups"][1]["screens"][0]["html"]
        assert _align3_reply(run, words="Make the counts clearer") == "L2-SPEC"
        run.step()
        clear, warm = status(run.store)["mockups"]
        assert "9 crates available" in warm["screens"][1]["html"]
        assert "Reserve stock" in clear["screens"][1]["html"]
        assert len(warm["screens"][1]["stories"]) == 1
        assert _align3_reply(run, ("mockup", "unclear", "Emphasize returns")) == "L2-SPEC"
        assert "Keep exploring" in _align3_offer(run)["ask"]["proposal"]
        assert changes == ["Lead with the van", "Make the counts clearer"]
        _align3_reply(run, ("mockup", "redraw"))
        run.step()
        assert "Emphasize returns" in changes[-1]
        payload = status(run.store)
        looks = payload["mockups"]
        assert [look["id"] for look in looks] == ["clear", "warm"]
        graph = SpecStore(run.store).snapshot().graph
        for look in looks:
            assert [screen["id"] for screen in look["screens"]] == [key for key, *_ in jobs]
            assert [screen["label"] for screen in look["screens"]] == [label for _, label, *_ in jobs]
            for screen, (key, label, story, control) in zip(look["screens"], jobs, strict=True):
                if key == "returns":
                    assert screen["html"] == "" and screen["screen_missing"]
                else:
                    assert label in screen["html"] and control in screen["html"]
                    [story_id] = screen["stories"]
                    assert graph.nodes[story_id]["surface"] == key
        assert "Revision 3" in looks[1]["screens"][0]["html"]
        app = MCPServer("Gallery fixture")
        views = Views(app, frontdoor.opened, frontdoor.Refusal)
        with mock.patch.dict(os.environ, {"SELDON_ON": "cards,card-buttons"}):
            state = views.state(str(tmp_path / "queue"), None, None)

        def resource(uri):
            [content] = asyncio.run(app.read_resource(uri))
            return content.content

        previews = {screen["uri"]: resource(screen["uri"])
                    for look in state["card"]["previews"].values() for screen in look if screen["uri"]}
        card_html = resource(URI)
        assert _align3_reply(run, ("mockup", "warm")) == "L2-REVIEW"
        [approved] = status(run.store)["mockups"]
        assert approved["approved"] and [row["id"] for row in approved["screens"]] == [key for key, *_ in jobs]
        assert "Revision 3" in approved["screens"][0]["html"]
        approved_html = (Path(run.store.cursor().scratch) / MOCK).read_text(encoding="utf-8")
        _check_look_gallery_browser(tmp_path, payload, state, previews, card_html, approved_html)
    finally:
        run.close()

@pytest.mark.fast
def test_fresh_lead_first_demo_and_cumulative_repair(tmp_path, monkeypatch, status_process):
    """A final-only journey misses a repeated K1, forgotten acceptance and a later restart regression."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=False)


@pytest.mark.fast
def test_fresh_lead_walk_frame_fix(tmp_path, monkeypatch, status_process):
    """A final release may offer bulk fixes. A mid-build frame must also work without that action."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=True)


def _notes_delivery(tmp_path, monkeypatch, frame_fix):
    import asyncio
    from contextlib import closing
    from shared.w3_fixture import Walker
    from seldon.lead2.pages import walk_page
    from seldon.lead2.pages.status_read import status
    from seldon.shared import frontdoor, owner_card_views
    from seldon.shared.decisions import Waiting
    from seldon.shared.providers import ResumeUnavailable, render_question

    product = tmp_path / "notes"
    side = frontdoor.side(product)
    side.mkdir()
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    demos = ["Save and reopen a note", "Share a saved note"]
    opening = ["python", "notes.py", "--data", "{data}/sample.txt", "save", "hello", "read"]
    walkthrough = ["Run python notes.py save hello", "Run python notes.py read and look for hello",
                   "Run python notes.py share and check the receiver"]
    failures = ["Restart loses the note", "Recipient gets an empty note"]
    builds, walks = [], []
    recipe = "python notes.py save hello && python notes.py read"
    stack = "Use Python for the command line."
    departure = "Used a shell script in place of Python for a quicker prototype."
    unchecked = []
    confirmation = "Saving a note gives no confirmation."
    calls = []
    change = "Let me print a copy before sharing."
    condition = "Only on this computer."
    limits = "Use the test receiver only."

    def launch(folder, *args):
        return subprocess.check_output([sys.executable, "notes.py", *args], cwd=folder, text=True).strip()

    def answer(question):
        kind, facts, execution = (question[key] for key in ("kind", "facts", "execution"))
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(question) else understanding(dict(
                reason="Keep notes across sessions", product_name="Notes", size="medium",
                size_reason="Local storage and a shared channel", in_scope=["Authors save and share notes"],
                uses=["Pick a draft using the shared notes"]))
        if kind == "LEAD2-STACK":
            return dict(reason="Python CLI and local storage", stack=[
                dict(ref="runtime", decision=stack, reason="Portable scripts", words="Keep it portable.")])
        if kind == "LEAD2-SPEC":
            if "Release change" in facts:
                assert change in facts["Release change"] and condition in facts["Release change"]
                return dict(reason="Print locally", promise=[dict(
                    ref="print", action="Print note", result="Paper copy", not_met_if="Empty page")],
                    story_edits=[dict(ref="s1", acceptance=["print"])])
            return dict(reason="Keep saving independent of sharing",
                        person=[dict(ref="author", role="Author")],
                        story=[dict(ref=f"task{i}", title=demo, story=demo, core_job=True,
                                    core_job_why="Owner requested", nice=False, nice_why="") for i, demo in enumerate(demos)],
                        promise=[dict(ref=f"p{i}", action=demo, result=result, not_met_if=failures[i])
                                 for i, (demo, result) in enumerate(zip(demos, ["Note survives", "Note arrives"]))],
                        walk=[dict(ref=f"w{i}", scenario=demo, interruption="Restart") for i, demo in enumerate(demos)],
                        link=[dict(source=ref, targets=["task0", "task1"]) for ref in ("author", "brief")]
                        + [dict(source=f"task{i}", targets=[f"p{i}"]) for i in range(2)]
                        + [dict(source=f"p{i}", targets=[f"w{i}"]) for i in range(2)],
                        access=[dict(id="field-channel", need="Connect a receiver", supplier="Owner",
                                     stand_in="Local outbox", deferred=True)],
                        build_order=[dict(outcome=name, stories=[f"task{i}"], after=[],
                                          access=["field-channel"] if i else [], demo=demos[i])
                                     for i, name in enumerate(["Saving", "Sharing"])])
        if kind == "REVIEW":
            return dict(reason="Check both deliveries", findings="Ready.")
        if kind == "LEAD2-ACCESS-CHANGE":
            assert facts["Proposed need"] == "Connect a receiver"
            decisions = list(facts["Owner decisions"].values())
            assert any(row.get("approved_waves") == ["Saving", "Sharing"] for row in decisions)
            assert any(row.get("approved") is False for row in decisions)
            return dict(decision="new", remaining="", reason="Sharing approved, receiver still needed.")
        if kind == "WORK":
            folder = Path(execution["cwd"])
            base = gitwork.git(folder, "rev-parse", "HEAD")
            prompt = render_question(question)[0]
            context = Path(execution["evidence"]).with_name("context")
            assert str(context) in prompt
            spec = (context / "spec.json").read_text(encoding="utf-8")
            assignment = (context / "assignment.json").read_text(encoding="utf-8")
            assert failures[0] in spec
            if not builds:
                assert "Authors save and share notes" in assignment and "Pick a draft using the shared notes" in assignment
                assert failures[1] not in spec and failures[1] not in prompt and demos[0] in assignment
                assert stack in spec
                if not (folder / "notes.sh").exists():
                    (folder / "notes.sh").write_text("echo hello")
                    return dict(outcome="done", outcomes=met(facts, "sh notes.sh"),
                                launch_recipe="sh notes.sh", deviations=[departure])
                assert departure in assignment and "Only a shell entry point" in assignment
                (folder / "notes.sh").unlink()
            elif len(builds) == 1:
                assert not execution["session"] and base == walks[0] and base in assignment
                assert failures[1] in spec and "Local outbox" in prompt
                assert not frontdoor.state(product)["pendingRequests"]
                assert launch(folder, "save", "cold") == "" and launch(folder, "read") == "cold"
            else:
                assert execution["session"] == "notes-writer" and base == walks[-1]
                assert "lost after restart" in assignment and "replay.py" in assignment
            builds.append(base)
            app = ("from pathlib import Path\nimport sys\np = Path('note')\n"
                   "args = sys.argv[1:]\n"
                   "if args[0]=='--data': p, args = Path(args[1]), args[2:]\n"
                   "if args[0]=='save':\n"
                   "    p.write_text(args[1])\n"
                   "    args = args[2:]\n"
                   + ("elif args == ['read']: print('lost'); sys.exit()\n" if len(builds) == 2 else "")
                   + "if args == ['read']: print(p.read_text())\n")
            if len(builds) > 1:
                app += "if args == ['share']: print(p.read_text())\n"
            (folder / "TRY.md").write_text(recipe)
            (folder / ".gitignore").write_text("/note\n")
            (folder / "notes.py").write_text(app)
            share = [key for key, label in facts["Plan references"].items() if label == "Note arrives"]
            checks = []
            if "Granted checks" in facts:
                assert facts["Granted checks"]["field-channel"]["limits"] == limits
                received = launch(folder, "save", "available", "share")
                proof = Path(execution["evidence"]) / "received.txt"
                proof.parent.mkdir(parents=True, exist_ok=True)
                proof.write_text(received)
                checks.append(dict(id="field-channel", observed=received, passed=received == "available",
                                   file=proof.name))
            reports = met(facts, recipe)
            for row in reports:
                if row["id"] in share and not checks:
                    row.update(status="blocked", owner_need="Connect a receiver")
            return dict(outcome="done", outcomes=reports, launch_recipe=recipe, real_checks=checks,
                        summary="Restore saved notes on restart" if checks else "Save notes locally",
                        dependencies=[dict(access="field-channel", promises=share)] if share else [])
        assert kind == "LEAD2-W3"
        walker = Walker(question)
        # Earlier journeys check receipts but would miss advice leaking from a later demo.
        plan = walker.context["Approved plan"]
        assert set(walker.context["Everyday conditions"]["storySurfaces"]) == set(plan["stories"])
        assert stack in str(walker.context)
        if (walker.product / "notes.sh").exists():
            walker.record("runtime", [], observed="shell", expected=stack, failure="Only a shell entry point")
            runtime, = [key for key, row in walker.context["Commitments"]["due"].items()
                        if row.get("decision") == stack]
            walker.ledger["findings"][0].update(deviation=True, commitment=runtime)
            return walker.save()
        if not unchecked:
            unchecked.append(facts["Candidate"])
            return dict(note="Interrupted before saving evidence.")
        if (walker.target / "findings/confirmation.txt").is_file():
            return dict(note="The confirmation is still missing.")
        if not frame_fix and len(unchecked) == 1:
            unchecked.append(facts["Candidate"])
            walker.record("confirmation", list(walker.nodes), observed=launch(walker.product, "save", "hello"),
                          expected="Saved", failure=confirmation)
            walker.ledger["findings"][-1].update(severity="Minor", mustFix=False)
            return walker.save()
        walks.append(facts["Candidate"])
        assert facts["Candidate"] == gitwork.git(walker.product, "rev-parse", "HEAD")
        # Before the receiver grant, the local restart regression must still be exercised.
        assert {row["scenario"] for row in walker.nodes.values()} == set(demos if len(builds) == 3 else demos[:1])
        replay = "findings/replay.py"
        (walker.target / replay).write_text(
            "import subprocess, sys\nsubprocess.check_call([sys.executable, 'notes.py', 'save', 'hello'])\n"
            "assert subprocess.check_output([sys.executable, 'notes.py', 'read']).strip() == b'hello'\n")
        for key, row in walker.nodes.items():
            action = "read" if row["scenario"] == demos[0] else "share"
            current = launch(walker.product, "save", "hello", action)
            shots = []
            if frame_fix:
                import base64
                shots.append("findings/result.png")
                (walker.target / shots[0]).write_bytes(base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUB"
                    "AScY42YAAAAASUVORK5CYII="))
            walker.record(action, [key], observed=current, expected="hello", modules=["notes.py"],
                          screenshots=shots)
            walker.record(action + "-restart", [key], phase="recovery", observed=launch(walker.product, action),
                          expected="hello", failure="Note lost after restart", replay=replay)
        if len(builds) == 1:
            # Even a genuine failure attached to a current check cannot pull sharing forward.
            later, = walker.context["Commitments"]["later"]
            walker.record("share", list(walker.nodes), observed=launch(walker.product, "share"),
                          expected="hello", failure=failures[1])
            walker.ledger["findings"][-1].update(deviation=True, commitment=later)
        guide = [dict(action=walkthrough[0], evidenceIds=walker.evidence(list(walker.nodes)))]
        for key, row in walker.nodes.items():
            guide.append(dict(action=walkthrough[1 + demos.index(row["scenario"])],
                              evidenceIds=walker.evidence([key], "recovery")))
        return walker.save() | dict(tryIt=dict(mainStory="worked", argv=opening, steps=guide))

    class Provider:
        def invoke(self, question, started):
            calls.append(question["kind"])
            if question["kind"] == "WORK":
                if len(builds) == 1 and question["execution"]["session"]:
                    raise ResumeUnavailable("Writer expired", False, True)
                return json.dumps(answer(question)), "notes-writer"
            return json.dumps(answer(question)), None

    def owner(item):
        if item["gate"] in ("A", "Stack", "B"):
            return dict(request=item["request"], replyId=item["request"], selections=[
                dict(groupId=g["id"], optionId="show" if g["id"].startswith("delivery-") else g["default"])
                for g in item["ask"]["groups"] if item["gate"] != "A" or g["id"] == "round"])
        reply = frontdoor.read_answer(side / "answer.json")
        if reply and reply["request"] == item["request"]:
            return reply
        raise Waiting()

    def send(ref, option, words=None):
        return frontdoor.relay_answer(product, ref, replyId=option, words=words,
                                      selections=[dict(groupId="round", optionId=option)])

    with closing(Run(product, tmp_path / "work", "Save notes first, then share. Show both.",
                     {"ownerCards": True}, Provider(), owner)) as run:
        row = run.run()
        assert not row.failure, run.store.records("lead2_fault")
        # Final-only checks miss the wave default and a silent runtime substitution.
        def compact(run):
            ref = run.store.cursor().decision
            return owner_card_views.compact(owner_card_views.offer(run.store, "notes", ref, run.store.read(ref)))

        drift = compact(run)
        shown = owner_card_views.short_description(drift)
        assert departure in shown and "Only a shell entry point" in shown and stack in shown
        assert {"Keep and continue", "Rebuild to plan", "Other"} <= {
            option["label"] for option in drift["groups"][0]["options"]}
        assert drift["groups"][0]["recommended"] == "rebuild"
    send(row.decision, "rebuild")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        interrupted = compact(run)
        assert interrupted["gate"] == "Walk decision" and interrupted["groups"][0]["recommended"] == "rewalk"
        assert "unverified" in interrupted["notices"][0] and "evidence ledger" in interrupted["notices"][0]
    send(row.decision, "rewalk")
    if not frame_fix:
        with closing(Run.reopen(product, Provider(), owner)) as run:
            row = run.run()
            faults = compact(run)
            assert faults["groups"][0]["recommended"] == "revise"
            assert faults["fixable"] == ["w3:confirmation"] and confirmation in owner_card_views.short_description(faults)
        send(row.decision, "rewalk")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        handoff = compact(run)["groups"][0]
        assert handoff["recommended"] == "continue"
        assert re.findall(r"\d+", handoff["question"]) == ["1", "2"]
        assert "wave" not in handoff["question"].lower()
        state = frontdoor.state(product, full_spec=True)
        assert state["releaseNotes"]["mainStoryProven"]
        first_card = owner_card_views.short_description(compact(run))
        assert first_card.index(walkthrough[0]) < first_card.index(walkthrough[1])
        assert walkthrough[2] not in first_card
        offer = state["waitingFor"]
        assert offer["gate"] == "Walk decision" and state["approvedSpec"]["demonstrations"] == [
            "delivery-1", "delivery-2"]
        card = owner_card_views.offer(run.store, "notes", row.decision, run.store.read(row.decision))
        page = status(run.store)
        assert page["waiting"]["gate"] == offer["gate"]
        assert page["proof"]["walk"] == card["subject"]["walk"] == offer["subject"]["walk"]
        assert page["proof"]["candidate"] == card["subject"]["candidate"] == walks[0]
        for text in (card["proposal"], offer["ask"]["proposal"]):
            assert recipe in text and "Sharing" in text and "passed" in text
        assert state["build"]["features"]["Wave 2 · Sharing"] == "planned"
        assert not state["pendingRequests"]
        first, = page["proof"]["checks"].values()
        assert b"hello" in walk_page.check(run.store, first["receipt"] + "/")[1]
        assert len(walks) == len(builds) == 1
        if frame_fix:
            monkeypatch.setenv("SELDON_ON", "cards")
            app = frontdoor.server()
            frame, = card["frames"]
            group = next(g for g in card["groups"] if g["id"] == frame["id"])
            choice, = group["options"]
            prior = len(run.store.records("lead2_walk_repair"))
            direction = "Keep the title visible after reopening."
            reply = asyncio.run(app.call_tool("answer", dict(
                run=str(product), request=card["request"], replyId="fix", words=direction,
                selections=[dict(groupId=group["id"], optionId=choice["id"], text=direction)])))
            assert not reply.is_error, reply.content
            run.user = lambda item: frontdoor.delivery(product, item)
            assert run.step() == "L2-READY"
            repair, = run.store.records("lead2_walk_repair")[prior:]
            assert repair[2]["observations"] == {frame["id"]: frame["observation"]}
            assert direction in repair[2]["direction"] and choice["note"]
            return
    with closing(Run.reopen(product, Provider(), owner)) as run:
        assert run.run().decision == offer["request"]
    # Day two changes at C. An intermediate walk used to ask a second model to guess the action.
    calls.clear()
    frontdoor.relay_answer(product, offer["request"], replyId="print", words=condition, selections=[
        dict(groupId="round", optionId="change", text=change)])
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        assert calls == ["LEAD2-SPEC"], run.store.records("lead2_fault")
        proposal = frontdoor.state(product)["waitingFor"]
        assert proposal["gate"] == "scope" and "Paper copy" in proposal["ask"]["proposal"]
        assert "Note survives" in proposal["ask"]["proposal"] and "Note arrives" not in proposal["ask"]["proposal"]
    send(row.decision, "keep")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        assert compact(run)["gate"] == "Walk decision"
    calls.clear()
    send(row.decision, "continue")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        while len(walks) < 2:
            run.step()
        assert calls[0] == "WORK"
        page = status(run.store)
        assert page["proof"]["candidate"] == walks[1] != walks[0]
        checks = {r["label"]: r for r in page["proof"]["checks"].values()}
        assert checks["Note arrives"]["status"] == "unexercised"
        assert checks["Note survives"]["status"] == "failed"
        assert {step["phase"]: step["status"] for step in checks["Note survives"]["scenarios"].values()} == {
            "ordinary": "proven", "recovery": "failing witness"}
        assert b"check_output" in walk_page.check(run.store, checks["Note survives"]["receipt"] + "/")[1]
        assert any(r["candidate"] == walks[0] and "passed" in r["text"]
                   for r in page["releaseNotes"]["items"] if r["section"] == "history")
        access, = frontdoor.state(product)["pendingRequests"]
        assert access["subject"]["id"] == "field-channel"
        page = frontdoor.display(product)["statusPage"]
        wake = subprocess.check_output([sys.executable, "-m", "seldon.shared.cli", "wait",
                                        str(product), "--timeout", "0"], text=True)
        assert access["request"] in wake.split() and page in wake
        command = next(part for part in card["proposal"].split("`") if part.startswith("git worktree add"))
        subprocess.run(command.split(), cwd=product, check=True)
        saved = product / command.split()[-2]
        launch(saved, "save", "available")
        if os.name == "nt":
            demo = run.store.read(card["subject"]["walk"])["command"]
            assert demo and demo in first_card
            output = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", demo],
                                             cwd=saved, text=True)
            assert output.strip() == "hello"
        assert launch(saved, "read") == "available"
        run.step()
        assert run.store.cursor().state == "L2-READY"
    calls.clear()
    send(access["request"], "enabled", limits)
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        assert calls[0] == "WORK"
        assert row.state == "C", run.store.records("lead2_fault")
        final = frontdoor.state(product, full_spec=True)
        assert final["releaseNotes"]["mainStoryProven"]
        assert walkthrough[2] in owner_card_views.short_description(compact(run))
        assert builds[1:] == walks[:2] and len(set(walks)) == len(walks) == 3
        assert gitwork.git(product, "rev-parse", "seldon/wave-1") == walks[0]
        assert gitwork.git(product, "rev-parse", "seldon/wave-2") == walks[2]
        assert gitwork.git(product, "show", "-s", "--format=%s", walks[2]) == "Restore saved notes on restart"
        assert not final["pendingRequests"] and final["waitingFor"]["subject"]["candidate"] == walks[2]
        assert [r["status"] for r in final["releaseNotes"]["requiredPromises"].values()] == ["passed"] * 2
        assert "lost after restart" in final["waitingFor"]["ask"]["proposal"]
        assert checks["Note survives"]["receipt"] in final["waitingFor"]["ask"]["proposal"]


@pytest.mark.fast
def test_fresh_lead_alignment_history_after_partial_reply(tmp_path):
    """A local ID collision used to hide new work. Old journeys only repeated the old meaning."""
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.store import SpecStore

    first = _align3_question(1)
    new = dict(first, question="Who sees the audit?", recommended="Leads", alternative="Everyone")
    named = [dict(id="audit", kind="topic", quote="weekend audit", person="", reason=""),
             dict(id="auditor", kind="user", quote="Guest auditors", person="guest", reason="")]

    def planner(question):
        facts = question["facts"]
        if "changes" in question["schema"]["properties"]["answer"]["properties"]:
            assert "weekend audit" in question["prompt"]
            return json.dumps(dict(answer=dict(changes=[], retry=[], cannot_complete=[], correction_note="")))
        if expanding(question):
            return json.dumps(dict(answer=expansion()))
        if "Product understanding" not in facts:
            answer = _align3_understanding(questions=[first, _align3_question(2)], named=named)
        else:
            handle = next(k for k, v in facts["Recorded product answers"].items() if "shift 1" in v)
            assert "/" not in handle
            conflict = "Paper is mandatory" in facts["Earlier replies"]
            if conflict:
                rows = [dict(first, id="q-paper", question="What should be printed?")]
                links = [dict(question="q-paper", action="reopen", decision=handle, why="Paper is mandatory")]
            else:
                rows = [dict(first, id="q-close", question="How do we finish the first shift?"), new]
                links = [dict(question="q-close", action="match", decision=handle, why="Same shift"),
                         dict(question="q1", action="new", decision="", why="Different audience")]
            answer = understanding(dict(product_name="Shift queue", reason="Review access", size="small",
                                        size_reason="Local", questions=rows, matched_answers=links))
        return json.dumps(dict(answer=answer))

    run = Run(tmp_path / "desk", tmp_path / "workers", "Guest auditors need a weekend audit.", {}, planner, None)
    try:
        assert run.step() == "A"
        assert _align3_reply(run, ("q1", "o1")) == "A"
        partial = _align3_offer(run)["ask"]
        assert {group["id"] for group in partial["groups"]} == {"q2", "size", "round"}
        assert "Save" in partial["delta"]
        assert _align3_reply(run, words="Also review access.") == "ALIGN"
        assert run.step() == "A"
        ask = _align3_offer(run)["ask"]
        assert {g["question"] for g in ask["groups"] if g["id"].startswith("q")} == {
            new["question"], _align3_question(2)["question"]}
        assert ask["delta"].count("Save") == 1 and "Same shift" in ask["delta"]
        assert _align3_reply(run, ("q1", "o2"), ("q2", "o1"), words="Paper is mandatory") == "ALIGN"
        assert run.step() == "A"
        ask = _align3_offer(run)["ask"]
        assert "Save" in ask["delta"] and "Paper is mandatory" in ask["delta"]
        assert _align3_reply(run, ("q-paper", "o2"), ("round", "confirm")) == "ALIGN"
        assert run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        lock = _align3_offer(run)
        for label in ("Guest auditors", "weekend audit"):
            assert label in lock["ask"]["delta"]
        settled = status(run.store)["understanding"]["settled"]
        assert any("Everyone" in row for row in settled) and any("Print" in row for row in settled)
        assert not any("shift 1" in row for row in settled)
        spec = SpecStore(run.store)
        assert not spec.pins()
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        assert spec.pins()["A"] == lock["subject"]["lead2_revision"]
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("blocked", [False, True, "foundations", "close", "keep", "wait",
                                     "unknown", "denied", "unchecked", "unproven", "corrected",
                                     "forward", "reverse", "persistent", "Print", "Preview", "Archive",
                                     "dependent", "all", "setup"])
def test_fresh_lead_scope_between_demos(tmp_path, monkeypatch, blocked):
    """A final-only walk misses phantom retirements and corrections parked behind future work.
    A review override changes the graph. Here only the schedule moves a completed wave forward.
    """
    import asyncio
    from shared.w3_fixture import Walker
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor, owner_card_views
    from seldon.shared.decisions import Waiting

    # Prior journeys always returned complete. A partial done could skip the moved fix,
    # and a green local walk could hide two external needs behind Continue.
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    product = tmp_path / "labels"
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    stages = ["Print", "Preview", "Archive"]
    results = ["Short date", "Preview available", "Archive retained", "Page count", "Archive listing"]
    labels = {"Print": {results[0], results[3]}, "Preview": {results[1]}, "Archive": {results[2], results[4]}}
    # The old access case grants before Continue. It cannot catch a premature close,
    # a rejected proposal turning into a hold or a later wave forgetting the device.
    parked = blocked if blocked in [*stages, "dependent", "all"] else None
    collision = blocked if blocked in ("forward", "reverse", "persistent") else None
    setup = blocked == "setup"
    layout = "Put the date first."
    urgent = "Keep the short date format."
    advice = "Print Short date above Page count."
    spacing = "Leave a gap between lines."
    if collision or parked or setup:
        blocked = True
    rig = isinstance(blocked, str)
    reviews, rig_ids = [], {}
    missing = {"Short date": "No calibrated paper feed", "Page count": "No physical tray reading"}
    inputs = {"Short date": "printer", "Page count": "tray"}
    if rig:
        results.extend(["Import labels", "Tray audit"])
    builds, walks, replies = [], [], {}
    note = "Fix the printed date, drop the page count and keep the archive searchable."

    def promise(ref, text):
        return dict(ref=ref, action="Read the label", result=text, not_met_if="Missing " + text)

    corrections = []
    pending = {}

    def provider(q):
        if not collision or q["kind"] != "WORK":
            return respond(q)
        if "Exact corrections" in q["facts"]:
            from seldon.shared.providers import render_question

            field, key, gap = pending["conflict"]
            assert collision == "persistent" or field not in corrections
            assert run.store.cursor().candidate == pending["candidate"]
            assert run.store.cursor().leadReturn == pending["delivery"]
            message = render_question(q)[0]
            assert field in message and key in message and gap in message
            assert "conflicting" in message.lower()
            assert gap in str(q["facts"]["Exact corrections"][-1]["Errors"])
            corrections.append(field)
            return pending["bad"] if collision == "persistent" else json.dumps(pending["answer"])
        if collision == "persistent" and builds:
            assert "Short date" in (Path(q["execution"]["cwd"]) / "labels.txt").read_text()
            return pending["bad"]
        answer = json.loads(respond(q))
        if len(builds) == 2:
            return json.dumps(answer)
        # One return says both "done" and "still blocked" for the same outcome or field check.
        field = "real_checks" if "real_checks" in answer else "outcomes"
        rows = answer[field]
        if field == "outcomes":
            row = next(r for r in rows if r.get("owner_need") == "Supply original for Short date")
            gap = row["owner_need"]
            opposite = dict(status="met", evidence="Sample file opened")
        else:
            row, = rows
            gap = "No signal from the printer"
            opposite = dict(passed=False, observed=gap)
        key = row["id"]
        alias = dict(row, id=" $" + key + " ")
        pending.update(answer=dict(answer, **{field: rows + [alias]}), conflict=(field, key, gap),
                       candidate=run.store.cursor().candidate, delivery=run.store.cursor().leadReturn)
        pair = [row, dict(opposite, id=alias["id"])]
        answer[field] = [r for r in rows if r != row] + (pair[::-1] if collision == "reverse" else pair)
        pending["bad"] = json.dumps(answer)
        return json.dumps(answer)

    def respond(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            return json.dumps(expansion() if expanding(q) else understanding(dict(
                reason="Label documents", product_name="Labels", size="medium", size_reason="Three stages")))
        if kind == "LEAD2-STACK":
            return json.dumps(dict(reason="Local files", stack=[
                dict(ref="file", decision="Plain text", reason="Readable", words="Labels")]))
        if kind == "REVIEW" and "Proposed deferrals" in facts:
            proposals = facts["Proposed deferrals"]
            assert not q["execution"].get("session")
            assert facts["Candidate"] == gitwork.git(q["execution"]["inspectProject"], "rev-parse", "HEAD")
            assert all(why in str(proposals) for why in missing.values())
            reviews.append(facts["Candidate"])
            if blocked == "corrected":
                assert set(proposals) == {rig_ids[label] for label in missing}
                if len(reviews) == 1:
                    assert all(row["probe"] == "Unconfirmed" for row in proposals.values())
                    return json.dumps(dict(confirmed=[], reason="Document the absence of both inputs."))
                assert reviews == [reviews[0]] * 2
            assert "Documented absent" in str(proposals) and "Sample rendered" in str(proposals)
            if blocked in ("unknown", "denied"):
                confirmed = list(proposals) if blocked == "unknown" else []
                return json.dumps(dict(confirmed=confirmed, reason="The local spool test is still missing."))
            return json.dumps(dict(confirmed=list(proposals), reason="Only the physical readings remain."))
        if kind == "REVIEW":
            return json.dumps(dict(reason="All stages covered", findings="Ready."))
        if kind == "LEAD2-ACCESS-CHANGE":
            return json.dumps(dict(decision="new", remaining="", reason="Original still required."))
        if setup and kind == "LEAD2-SPEC" and "Release change" in facts:
            assert facts["Release change"] == layout
            assert urgent in facts["Owner notes"].values()
            return json.dumps(dict(reason=advice))
        if setup and kind == "LEAD2-SPEC" and "Owner notes" in facts:
            assert spacing in facts["Owner notes"].values()
            return json.dumps(dict(reason=spacing, build_action="build"))
        if parked and kind == "LEAD2-SPEC" and "Proposed build order" in facts:
            request = facts.get("Owner answer ID") or next(iter(facts["Owner notes"]))
            held = results if parked == "all" else labels["Print" if parked == "dependent" else parked]
            if parked == "all" and (words := facts.get("Owner notes", {}).get(request, "")):
                held = labels["Print"] if words == "Hold Print" else set(results) - labels["Print"]
            timing = "hold" if facts.get("Owner notes", {}).get(request, "").startswith("Hold ") else "resume"
            if "Release change" in facts:
                from seldon.shared.providers import render_question

                assert not facts["Proposed build order"][0]["delivered"]
                assert facts["Release change"] == "Resume Print"
                assert any("Short date" in line and "hold" in line
                           for line in facts["Current proposal"].splitlines())
                ref = offer["request"]
                decision = facts["Owner decisions"][ref]
                assert decision["revision"] == offer["subject"]["lead2_revision"]
                prior = run.store.read(ref)["ask"]["proposal"].splitlines()[0]
                assert prior and prior not in render_question(q)[0]
                receipt = run.store.read(SpecStore(run.store).decision("scope", decision["revision"]))
                assert decision["answer"] == run.store.read(receipt["userWords"])["words"]
                assert decision["approved"] is True
            return json.dumps(dict(reason=timing, story_edits=[
                dict(ref=ref, request=request, timing=timing) for ref, body in
                re.findall(r"^\[(v[^\]]+)\] (.+)$", facts["Current proposal"], re.M)
                if json.loads(body)["result"] in held]))
        if kind == "LEAD2-SPEC" and not builds:
            access = [] if blocked else [dict(id="printer", need="Enable the printer", supplier="Owner",
                                               deferred=False)]
            if rig:
                access = [dict(id="printer", need="Enable the printer", supplier="Owner",
                               deferred=False, promises=["p0"]),
                          dict(id="tray", need="Supply tray readings", supplier="Owner",
                               deferred=False, promises=["p3", "p6"])]
            order = [dict(outcome=f"Wave {n} — {name}", stories=[name], demo=f"Wave {n}: {name}",
                          after=(["printer"] if blocked == "wait" else []
                                 if rig or parked == "Print" else ["Print"]) if name == "Preview" else [],
                          access=[a["id"] for a in access] if name == "Print" else [])
                     for n, name in zip((1, 3, 2), stages)]
            if setup:
                access = [dict(id="spool", need="Prepare the spool", supplier="Owner", deferred=False)]
                order.insert(0, dict(outcome="Setup", stories=[], access=["spool"], demo="Show the spool"))
            return json.dumps(dict(reason="Separate deliveries",
                story=[dict(ref=name, story=name, core_job=True, core_job_why="Requested", nice=False,
                            nice_why="") for name in stages],
                promise=[promise(f"p{i}", text) for i, text in enumerate(results)],
                check=[dict(ref=f"c{i}", action="Read", expected=text) for i, text in enumerate(results)],
                link=[dict(source="brief", targets=stages)]
                     + [dict(source=stage, targets=[f"p{i}"]) for i, stage in
                        enumerate([*stages, "Print", "Archive"] + (["Print", "Preview"] if rig else []))]
                     + [dict(source=f"p{i}", targets=[f"c{i}"]) for i in range(len(results))],
                story_edits=[dict(ref="Print", wave=1)] if not blocked else [],
                access=access, build_order=order))
        if kind == "LEAD2-SPEC":
            assert "Rejected draft addresses" not in facts, q["prompt"]
            assert note in facts["Owner notes"].values()
            assert "Short date" in (Path(q["execution"]["inspectProject"]) / "labels.txt").read_text()
            ids = {json.loads(line.split("] ", 1)[1])["result"]: line[1:].split("]")[0]
                   for line in facts["Current proposal"].splitlines() if line.startswith("[v")}
            order = facts["Proposed build order"]
            printed, = next(row["stories"] for row in order if row["delivered"])
            archive, = order[-1]["stories"]
            old, count = ids["Short date"], ids["Page count"]
            return json.dumps(dict(reason="Revise the labels",
                retire=[old, ids["Archive listing"]],
                replaces=[dict(source=old, targets=["$date"]), dict(source=ids["Archive listing"], targets=["index"])],
                promise=[promise("date", "Full date"), promise("index", "Searchable index")],
                link=[dict(source=archive, targets=["date", "index"])],
                story_edits=[dict(ref=printed, wave=1, acceptance=["$date"]),
                             dict(ref=count, remove=True),
                             dict(ref="date", wave=3),
                             dict(ref=archive, acceptance=["index"])]))
        if kind == "WORK":
            values = {n["result"] for n in facts["Approved spec"]["outcomes"].values() if n["kind"] == "promise"}
            if not blocked:
                label = "Wave 3 · Preview"
                mission = facts["Mission"]
                if mission["through"] == 2:
                    assert mission["build"][0]["outcome"] == label and mission["demo"] == "Preview"
                elif mission["through"] == 1:
                    assert label in mission["future"]
            folder = Path(q["execution"]["cwd"])
            remaining = facts["Remaining outcomes"]
            if setup and not builds:
                assert not remaining and "spool" in facts["Access and local substitutes"]
                (folder / "spool.txt").write_text("Ready")
                builds.append(values)
                return json.dumps(dict(outcome="done", outcomes=[], launch_recipe="Read spool.txt"))
            if not blocked and len(builds) < 3:
                # A revision changes the printed content while the same background request is open.
                from seldon.lead2.common.work_marks import launcher
                subprocess.run([*launcher(tmp_path, q["execution"]["markTool"]), "printer", "env",
                                "--missing", "Enable the printer"], cwd=folder, check=True)
            result = folder / "labels.txt"
            if setup and len(builds) == 2:
                assert facts["Owner's change"] == layout
                assert all(text in facts["Planner direction"] for text in (advice, spacing))
                assert gitwork.git(folder, "rev-parse", "HEAD") == demo["subject"]["candidate"]
                builds.append(values)
                result.write_text("Short date\n\nPage count")
                return json.dumps(dict(outcome="done", outcomes=met(facts, "Read labels.txt")))
            if setup and len(builds) == 3:
                assert "Planner direction" not in facts and "Owner's change" not in facts
            if (not (rig or parked or setup) and "Preview available" in values
                    and "Archive retained" not in values):
                if "Preview available" not in builds[-1]:
                    assert "Full date" in remaining.values() and "Searchable index" not in remaining.values()
                    values.remove("Full date")
                else:
                    assert list(remaining.values()) == ["Full date"]
                    assert "Preview saved" in str(facts["Previous progress"])
                    assert "Preview available" in result.read_text()
            builds.append(values)
            result.write_text("\n".join(sorted(values)))
            (folder / "TRY.md").write_text("Read labels.txt")
            reports = met(facts, "Read labels.txt")
            if parked or setup:
                stage = facts["Mission"]["demo"]
                pending.setdefault("assignments", []).append(stage)
                assert set(remaining.values()) == {stage} | labels[stage]
                return json.dumps(dict(outcome="done", outcomes=reports))
            if rig:
                rig_ids.update({label: ref for ref, label in remaining.items()})
                turn = len(builds)
                importer = folder / "import.py"
                if "Granted checks" in facts:
                    assert list(remaining.values()) == ["Short date"]
                    assert set(facts["Granted checks"]) == {"printer"}
                    if blocked == "unproven":
                        assert facts["Mission"]["through"] == 1
                        return json.dumps(dict(outcome="done", outcomes=reports))
                    proof = Path(q["execution"]["evidence"]) / "print.txt"
                    proof.parent.mkdir(parents=True)
                    proof.write_text((tmp_path / "print.txt").read_text())
                    return json.dumps(dict(outcome="done", outcomes=reports, real_checks=[
                        dict(id="printer", observed=proof.read_text(), passed=True, file=proof.name)]))
                if facts["Mission"]["through"] > 1:
                    assert not (missing.keys() | {"Tray audit"}) & set(remaining.values())
                    return json.dumps(dict(outcome="done", outcomes=reports))
                if "Repair records" in facts:
                    assert "Import lost a label" in str(facts["Repair records"]) and len(walks) == 1
                    assert not missing.keys() & set(remaining.values())
                    importer.write_text("print(input().upper())")
                    return json.dumps(dict(outcome="done", outcomes=reports))
                assert turn <= (5 if blocked == "foundations" else 2)
                if blocked != "corrected":
                    (folder / "spool.txt").write_text(f"Stage {turn}")
                if blocked == "foundations":
                    assert not walks and not reviews and not frontdoor.state(product)["pendingRequests"]
                    if turn <= 4:
                        for row in reports:
                            row.update(status="not_yet", advanced=True, progress=f"Spool {turn}", evidence="")
                        return json.dumps(dict(outcome="blocked", outcomes=reports))
                    return json.dumps(dict(outcome="done", outcomes=reports))
                importer.write_text("print(input()[:1])" if blocked == "close" else "print(input().upper())")
                assert len(reviews) == (turn - 1 if blocked == "corrected" else 0)
                probe = "Unconfirmed" if blocked == "corrected" and turn == 1 else "Documented absent"
                for row in reports:
                    label = remaining[row["id"]]
                    if label in missing:
                        row.update(status="needs_env", owner_need=inputs[label], evidence="Sample rendered",
                                   progress=missing[label], environment_check=probe,
                                   advanced=True)
                    if blocked in ("close", "unknown") and turn == 1 and label == "Import labels":
                        row.update(status="not_yet", advanced=True, progress="Sample file created")
                task = "Finish the offline import" if blocked == "close" and turn == 1 else ""
                return json.dumps(dict(outcome="blocked", outcomes=reports, offline_task=task,
                                       launch_recipe="Read labels.txt"))
            for row in reports:
                label = remaining[row["id"]]
                if label == "Full date" and label not in values:
                    row.update(status="not_yet", advanced=True, progress="Preview saved", evidence="")
                if blocked and len(builds) == 1:
                    if label in ("Page count", "Short date"):
                        row.update(status="blocked", owner_need="Supply original for " + label)
                    else:
                        row.update(status="not_yet", advanced=True, progress="Sample loaded")
            if blocked and len(builds) == 3:
                assert list(remaining.values()) == ["Short date"]
                assert len(facts["Granted checks"]) == 1 and "Page count" in str(facts["Verification on hold"])
                proof = Path(q["execution"]["evidence"]) / "date.txt"
                proof.parent.mkdir(parents=True, exist_ok=True)
                proof.write_text(result.read_text())
                key, = facts["Granted checks"]
                return json.dumps(dict(outcome="done", outcomes=reports, real_checks=[
                    dict(id=key, observed="Short date", passed=True, file=proof.name)]))
            if blocked and len(builds) == 2:
                assert not walks and not frontdoor.state(product)["pendingRequests"]
                assert "Sample loaded" in str(facts["Previous progress"])
                assert not set(remaining.values()) & {"Page count", "Short date"}
            return json.dumps(dict(outcome="blocked" if blocked and len(builds) == 1 else "done",
                                   outcomes=reports, launch_recipe="Read labels.txt"))
        assert kind == "LEAD2-W3"
        walker = Walker(q)
        actual = (walker.product / "labels.txt").read_text().splitlines()
        if setup and len(builds) == 3:
            assert actual == ["Short date", "", "Page count"]
            actual = sorted(filter(None, actual))
        walks.append({n["result"] for n in walker.context["Approved plan"]["nodes"].values() if n["kind"] == "promise"})
        if rig and blocked != "foundations":
            assert len(reviews) == (2 if blocked == "corrected" else 1)
            assert not walker.scenarios(rig_ids["Page count"])
            if not (tmp_path / "print.txt").exists():
                assert not walker.scenarios(rig_ids["Short date"])
            actual = subprocess.check_output([sys.executable, "import.py"], cwd=walker.product,
                                             text=True, input="label").strip()
            if blocked != "unchecked":
                walker.record("import", list(walker.nodes), observed=actual, expected="LABEL",
                              failure="Import lost a label")
            return json.dumps(walker.save())
        for phase in ("ordinary", "recovery"):
            walker.record(phase, list(walker.nodes), phase=phase, observed=actual, expected=sorted(walks[-1]))
        return json.dumps(walker.save())

    def owner(item):
        if item["gate"] == "B" and not blocked:
            from seldon.lead2.pages.status_read import status

            # A batch sort used to pull the independent third wave ahead of the requested second.
            label = "Wave 3 · Preview"
            assert label in item["ask"]["overview"] and label in item["ask"]["proposal"]
            assert status(run.store)["planWork"][item["subject"]["plan"]][1]["label"] == label
        if item["gate"] in ("A", "Stack", "B"):
            return dict(request=item["request"], replyId=item["request"], selections=[
                dict(groupId=g["id"], optionId="show" if g["id"].startswith("delivery-") else g["default"])
                for g in item["ask"]["groups"] if item["gate"] != "A" or g["id"] == "round"])
        if option := replies.get(item["request"]):
            if option == "revise":
                return dict(request=item["request"], replyId=option, words="Hold the rest too",
                            selections=[dict(groupId="round", optionId=option)])
            return dict(request=item["request"], replyId=item["request"],
                        **({"words": layout if setup else "Resume Print"} if option == "change" else {}),
                        selections=[dict(groupId="round", optionId=option)])
        raise Waiting()

    def card(run):
        row = run.run()
        assert row.decision and not row.failure, (row.failure, run.store.records("lead2_fault"))
        return owner_card_views.offer(run.store, "labels", row.decision, run.store.read(row.decision))

    with closing(Run(product, tmp_path / "work", "Print, preview and archive labels.", {}, provider, owner)) as run:
        if collision == "persistent":
            end = run.run()
            state = frontdoor.state(product)
            assert state["status"] == "PAUSED" and "Conflicting reports" in state["reason"], state
            assert corrections == ["outcomes"] * 2 and len(builds) == 1 and not walks
            assert end.candidate == pending["candidate"] and not end.leadReturn
            assert "Short date" in (Path(end.scratch) / "builder" / "labels.txt").read_text()
            with closing(Run.reopen(product, provider, owner)) as run:
                assert run.run().failure == end.failure
                assert corrections == ["outcomes"] * 4 and not walks
            return
        if parked:
            while run.step() != "L2-READY":
                pass
            note_args = dict(run=str(product), words="Hold " + ("Print" if parked == "all" else parked))
            response = asyncio.run(frontdoor.server().call_tool("note", note_args))
            assert response.structured_content["saved"]
            offer = card(run)
            assert offer["gate"] == "scope"
            if parked == "all":
                replies[offer["request"]] = "revise"
                offer = card(run)
            replies[offer["request"]] = "approve"
            demo = card(run)
            if parked == "all":
                assert not builds and not walks and "on hold" in str(demo).lower()
                assert card(run)["request"] == demo["request"]
                replies[demo["request"]] = "release"
                assert card(run)["gate"] == "scope" and not builds
                return
            if parked == "Preview":
                handoff = demo["groups"][0]["question"]
                assert re.findall(r"\d+", handoff)[-1] == "2" and "wave" not in handoff.lower()
            while demo["gate"] == "Walk decision":
                replies[demo["request"]] = "continue"
                demo = card(run)
            expected = ["Archive"] if parked == "dependent" else [s for s in stages if s != parked]
            assert pending["assignments"] == expected
            assert demo["gate"] == "C" and builds == walks == [
                set().union(*(labels[s] for s in expected[:i])) for i in range(1, len(expected) + 1)]
            for stage in set(stages) - set(expected):
                assert any("on hold" in line and stage in line for line in demo["notices"])
            if parked == "Print":
                replies[demo["request"]] = "change"
                change = card(run)
                assert change["gate"] == "scope"
                replies[change["request"]] = "approve"
                assert card(run)["gate"] == "C"
                assert pending["assignments"] == [*expected, "Print"] and walks[-1] == set(results)
            return
        demo = card(run)
        if setup:
            assert demo["gate"] == "Walk decision" and "Demonstration · Show the spool" in demo["proposal"]
            replies[demo["request"]] = "continue"
            demo = card(run)
            assert demo["gate"] == "Walk decision"
            assert builds == [set(), labels["Print"]] and walks == [labels["Print"]]
            replies[demo["request"]] = "change"
            assert run.step() == "L2-SPEC"
            saved = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(product), words=urgent,
                                                                          now=True)))
            assert saved.structured_content["saved"]
            assert run.step() == "L2-READY"
            progress = frontdoor.state(product)["build"]["features"]
            assert [i for i, state in enumerate(progress.values(), 1) if state == "building"] == [2]
            run.close()
            saved = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(product), words=spacing)))
            assert saved.structured_content["saved"]
            with closing(Run.reopen(product, provider, owner)) as resumed:
                updated = card(resumed)
                assert updated["gate"] == demo["gate"]
                assert updated["subject"]["walk"] != demo["subject"]["walk"]
                assert updated["subject"]["lead2_revision"] == demo["subject"]["lead2_revision"]
                replies[updated["request"]] = "continue"
                assert card(resumed)["gate"] == "Walk decision"
                assert walks == builds[1:] == [labels["Print"], labels["Print"],
                                              labels["Print"] | labels["Preview"]]
            return
        if blocked == "corrected":
            # A one-shot denial misses stale decisions when only the evidence changes.
            assert demo["gate"] == "Build blocker" and not walks
            revision = run.store.read(demo["request"])["subject"]["lead2_revision"]
            replies[demo["request"]] = "build"
            demo = card(run)
            assert demo["gate"] == "Walk decision", demo
            assert run.store.read(demo["request"])["subject"]["lead2_revision"] == revision
            assert len(walks) == 1 and demo["groups"][0]["recommended"] == "continue"
            assert all(why in str(demo["notices"]) for why in missing.values())
            return
        if blocked == "foundations":
            assert len(builds) == 5 and len(walks) == 1 and not reviews
            assert not frontdoor.state(product)["releaseNotes"]["ownerFieldChecks"]
            return
        if rig:
            if blocked in ("unknown", "denied", "unchecked"):
                assert demo["gate"] == "Build blocker" and len(reviews) == len(builds) == 1
                assert "continue" not in [o["id"] for o in demo["groups"][0]["options"]]
                assert ("Import labels" if blocked == "unchecked" else "local spool test") in str(demo)
                return
            assert demo["gate"] == "Walk decision" and len(reviews) == 1
            group = demo["groups"][0]
            assert all(why in str(demo["notices"]) for why in missing.values())
            if blocked == "wait":
                assert "Nothing offline can start" in group["question"] and "Preview" in group["question"]
                assert "wave" not in group["question"].lower()
                assert [o["id"] for o in group["options"]] == ["wait", "change", "other"]
            else:
                assert group["recommended"] == "continue" and "2 outcomes wait" in group["question"]
                assert "Preview available" in group["question"] and "Tray audit" in group["question"]
                assert [o["id"] for o in group["options"]] == ["continue", "build", "other"]
            if blocked == "unproven":
                # Grant and stale Continue compete. A successful grant alone can't expose a false pass.
                replies[demo["request"]] = "continue"
                run.close()
            elif blocked in ("keep", "wait"):
                replies[demo["request"]] = "wait" if blocked == "wait" else "build"
                waiting = card(run)
                assert waiting["request"] != demo["request"] and waiting["groups"][0]["options"]
                run.close()
                with closing(Run.reopen(product, provider, owner)) as paused:
                    assert card(paused)["request"] == waiting["request"]
                assert len(builds) == len(walks) == len(reviews) == 1
                if blocked == "wait":
                    return
            else:
                assert len(builds) == 3 and len(walks) == 2 and walks[0] == walks[1]
                for stage in ("Preview available", "Archive retained"):
                    replies[demo["request"]] = "continue"
                    demo = card(run)
                    assert stage in builds[-1]
                assert demo["gate"] == "C" and len(walks) == 4
                notes = frontdoor.state(product)["releaseNotes"]
                for label, need in {**inputs, "Tray audit": "tray"}.items():
                    assert f"Needs {need}: {label}" in demo["proposal"] and label in str(demo["notices"])
                assert not any(row["repair"] for row in notes["items"])
                checks = {row["label"]: row["status"] for row in notes["requiredPromises"].values()}
                assert checks["Import labels"] == "passed" and checks["Tray audit"] == "unexercised"
                assert all(checks[label] == "unexercised" for label in missing)
                run.close()
            request, = frontdoor.state(product)["pendingRequests"]
            (tmp_path / "print.txt").write_text("17 Dec, 2 pages")
            frontdoor.relay_answer(product, request["request"], replyId="printer-ready", selections=[
                dict(groupId=g, optionId="enabled" if need["id"] == "printer" else "field")
                for g, need in request["subject"]["needs"].items()])
            with closing(Run.reopen(product, provider, owner)) as resumed:
                updated = card(resumed)
                assert updated["request"] != demo["request"]
                final = frontdoor.state(product)["releaseNotes"]
                if blocked == "unproven":
                    assert updated["gate"] == "Build blocker" and "Short date" in str(updated["groups"])
                    assert "Needs printer: Short date" in updated["proposal"]
                    assert not final.get("environmentChecks")
                    return
                assert final["environmentChecks"]["printer"]["observed"] == "17 Dec, 2 pages"
                notices = str(updated["notices"])
                assert "Needs printer:" not in notices and "Needs tray:" in notices
            return
        if blocked:
            if collision:
                assert corrections == ["outcomes"]
            assert builds == [{"Short date", "Page count"}] * 2 and not walks
            assert "0 checks run: all on hold" in demo["notices"][0]
            pending, = frontdoor.state(product)["pendingRequests"]
            groups = pending["ask"]["groups"]
            assert len(groups) == 2
            text = owner_card_views.short_description(owner_card_views.compact(demo))
            assert "Short date" in text and "Page count" in text
            assert demo["groups"][0]["recommended"] not in ("continue", "rewalk")
            assert not frontdoor.state(product)["releaseNotes"]["recommendAccept"]
            frontdoor.relay_answer(product, pending["request"], replyId="one-original", selections=[
                dict(groupId=g["id"], optionId="enabled" if "Short date" in g["question"] else "field")
                for g in groups])
            updated = card(run)
            assert len(builds) == 3 and updated["request"] != demo["request"]
            assert not frontdoor.state(product)["pendingRequests"]
            notes = frontdoor.state(product)["releaseNotes"]
            assert {c["label"]: c["status"] for c in notes["requiredPromises"].values()} == {
                "Short date": "passed", "Page count": "unexercised"}
            assert "Short date" in updated["notices"][0] and "Page count" not in updated["notices"][0]
            assert any("Page count" in text for text in updated["notices"][1:])
            assert not any("Short date" in text for text in updated["notices"][1:])
            if collision:
                assert corrections == ["outcomes", "real_checks"]
                for _, _, saved in run.store.records("answer"):
                    if saved["kind"] == "WORK":
                        for field in corrections:
                            ids = [r["id"].lstrip("$") for r in saved["answer"].get(field, [])]
                            assert len(ids) == len(set(ids))
            return
        assert builds == walks == [{"Short date", "Page count"}]
        printer, = frontdoor.state(product)["pendingRequests"]
        before = SpecStore(run.store).snapshot()
        saved = asyncio.run(frontdoor.server().call_tool("note", dict(run=str(product), words=note, now=True)))
        assert saved.structured_content["saved"]
        replies[demo["request"]] = "continue"
    with closing(Run.reopen(product, provider, owner)) as run:
        offer = card(run)
        assert offer["gate"] == "scope" and SpecStore(run.store).snapshot() == before
        text = owner_card_views.short_description(owner_card_views.compact(offer))
        assert note in text
        assert "Saved for Wave 1 · scheduled for Wave 3" in text and "Superseded" not in text
        assert "New link to Full date · Wave 3" in text
        assert "Page count → removed · Wave 3" in text
        assert "New link to Searchable index · Wave 2" in text
        assert "Retired · Page count" in text and "Retired · Short date" not in text
        assert "Short date → replaced by Full date" in offer["proposal"]
        replies[offer["request"]] = "approve"
    with closing(Run.reopen(product, provider, owner)) as run:
        second = card(run)
        assert second["gate"] == demo["gate"]
        assert list(frontdoor.state(product)["build"]["features"]) == [
            "Wave 1 · Print", "Wave 3 · Preview", "Wave 2 · Archive"]
        assert builds[1] == {"Preview available"}
        assert builds[2:] == walks[1:] == [{"Full date", "Preview available"}]
        assert "Short date → replaced by Full date" in second["proposal"]
        assert "Archive listing → replaced by Searchable index" in second["proposal"]
        retired = frontdoor.state(product)["releaseNotes"]["changes"]["retired"]
        assert [node["result"] for node in retired.values()] == ["Page count"]
        assert SpecStore(run.store).snapshot().revision != before.revision
        assert [ref for ref, _, item in run.store.records("decision_request")
                if item["gate"] == printer["gate"]] == [printer["request"]]
        assert frontdoor.state(product)["pendingRequests"] == [printer]
        frontdoor.relay_answer(product, printer["request"], replyId="skip", selections=[
            dict(groupId="round", optionId="field")])
        replies[second["request"]] = "continue"
        assert card(run)["gate"] == "C"
        assert builds[-1] == walks[-1] == {"Full date", "Preview available", "Archive retained", "Searchable index"}


@pytest.mark.fast
@pytest.mark.parametrize("case", ["forward", "reverse", "alias", "full"])
def test_fresh_lead_reconciles_two_notes_on_one_promise(tmp_path, case):
    """Separate-note journeys miss a last writer dropping a requirement and its receipt."""
    import asyncio
    from copy import deepcopy

    from seldon.lead2.planning.planner_check import check
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    product = tmp_path / "meter"
    first, second, joint = "Show filename", "Show units", "Show filename and units"
    promise = dict(action="Reopen", result="Show reading", not_met_if="Missing reading")
    full = dict(result=first, action="Reopen file", not_met_if="Missing units")
    rows, issues, corrections = [], [], []
    handle = None

    def provider(q):
        nonlocal handle
        facts = q["facts"]
        if q["kind"] == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Read saved data", product_name="Meter", size="small", size_reason="One view"))
        elif q["kind"] == "REVIEW":
            answer = dict(reason="Reviewed", findings="Ready")
        elif addresses := facts.get("Rejected draft addresses"):
            corrections.append(q["prompt"])
            assert spec.snapshot() == before and run.store.records("owner_note_effect") == prior
            changes = [dict(field="story_edits", id=key, value=dict(row, result=joint))
                       for key, row in zip(addresses["story_edits"][:2], rows, strict=True)]
            if case == "full":
                changes.append(dict(field="promise", id=handle, value=dict(full, ref=handle, result=joint)))
            answer = dict(changes=changes, correction_note="")
        elif "Owner notes" in facts:
            handle, = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
            notes = {text: key for key, text in facts["Owner notes"].items()}
            rows.extend([dict(request=notes[first], ref=handle, result=first, action="Reopen file"),
                         dict(request=notes[second], ref="$" + handle if case == "alias" else handle,
                              result=second, not_met_if="Missing units")])
            if case == "reverse":
                rows.reverse()
            extra = [dict(promise, ref=name, result=name) for name in ("source", "units")]
            if case == "full":
                rows[0].pop("result")
                extra.append(dict(full, ref=handle))
            story, = facts["Proposed build order"][0]["stories"]
            links = [dict(ref=story, request=notes[text], acceptance=[name])
                     for text, name in [(first, "source"), (second, "units")]]
            answer = dict(reason="Show context", promise=extra, story_edits=rows + links)
            issues.extend(check(deepcopy(answer), q))
        else:
            answer = dict(reason="One meter", story=[dict(ref="read", story="Read data", core_job=True,
                          core_job_why="Main task", nice=False, nice_why="")],
                          promise=[dict(ref="data", **promise)], link=[dict(source="read", targets=["data"])])
        return json.dumps(answer)

    with closing(Run(product, tmp_path / "work", "Read saved data", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        approve = ("round", "approve")
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_reply(run, approve) == "L2-READY"
        spec = SpecStore(run.store)
        before = spec.snapshot()
        prior = run.store.records("owner_note_effect")
        app = frontdoor.server()
        for text in (first, second):
            result = asyncio.run(app.call_tool("note", dict(run=str(product), words=text, now=True)))
            assert result.structured_content["saved"]
        run.step()
        card = _align3_offer(run)
        assert card["gate"] == "scope" and spec.snapshot() == before
        assert card["subject"]["lead2_revision"] == before.revision + 1
        graph = spec.snapshot(card["subject"]["lead2_revision"]).graph
        receipts = card["ask"]["changes"]["Your notes since the last card"]
        assert len(issues) == len(corrections) == 1, (issues, corrections, receipts)
        for message in (issues[0], corrections[0]):
            assert all(part in message for part in (handle, "result", first, second, "same value"))
        assert {r["title"] for r in receipts if joint in r["summary"]} == {first, second}
        assert {graph.nodes[b]["result"] for a, b in graph.links if graph.nodes[a]["kind"] == "story"} == {
            joint, "source", "units"}
        saved = next(node for node in graph.nodes.values() if node.get("result") == joint)
        assert saved["action"] == "Reopen file" and saved["not_met_if"] == "Missing units"


@pytest.mark.fast
def test_fresh_lead_repeat_kit_after_withdrawal(tmp_path):
    """Single corrections miss duplicate outcomes and suppression of a fresh request after withdrawal."""
    import asyncio
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    product = tmp_path / "lab"
    kit = "Add the session kit to Wave 3."
    requests = []

    def provider(q):
        facts = q["facts"]
        if q["kind"] == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Prepare a session", product_name="Lab", size="small", size_reason="One rig"))
        elif q["kind"] == "REVIEW":
            answer = dict(reason="Checked", findings="Ready")
        elif "Owner notes" not in facts:
            stages = ["Set up", "Connect", "Run"]
            answer = dict(reason="Stage the session", owner_staged=True,
                          story=[dict(ref=s, story=s, core_job=True, nice=False,
                                      core_job_why="Required", nice_why="") for s in stages],
                          build_order=[dict(outcome=s, stories=[s], demo=s) for s in stages])
        else:
            key, = facts["Owner notes"]
            requests.append(key)
            story, = facts["Proposed build order"][2]["stories"]
            existing = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
            answer = dict(reason="Update the session")
            if len(requests) == 3:
                edit = dict(ref=existing[0], remove=True)
            else:
                if not existing:
                    answer["promise"] = [dict(ref="kit", action="Prepare", result="Kit ready", not_met_if="Missing")]
                edit = dict(ref=story, priority="must", wave=3, acceptance=existing or ["kit"])
            answer["story_edits"] = [dict(request=key, **edit)]
        return json.dumps(answer)

    with closing(Run(product, tmp_path / "work", "Run a lab session", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        approve = ("round", "approve")
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_reply(run, approve) == "L2-READY"
        app = frontdoor.server()
        spec = SpecStore(run.store)
        for i, words in enumerate([kit, kit, "Withdraw the kit.", kit]):
            result = asyncio.run(app.call_tool("note", dict(run=str(product), words=words, now=True)))
            assert result.structured_content["saved"]
            before = spec.snapshot()
            run.step()
            if i == 1:
                assert not run.store.cursor().decision and spec.snapshot() == before
                continue
            card = _align3_offer(run)
            rows = card["ask"]["changes"]["Your notes since the last card"]
            if i == 2:
                repeat, withdrawal = rows
                assert repeat["title"] == kit and "Already saved · Wave 3" in repeat["summary"]
                assert "Superseded" in repeat["summary"] and "Kit ready → outcome removed" in repeat["summary"]
                assert "Kit ready → removed" in withdrawal["summary"]
            else:
                revision = card["subject"]["lead2_revision"]
                assert f"Proposed in revision {revision}, awaiting approval" in rows[-1]["summary"]
                assert "New link to Kit ready · Wave 3" in rows[-1]["summary"]
            assert _align3_reply(run, approve) == "L2-READY"
            graph = spec.snapshot().graph
            promises = [ref for ref, node in graph.nodes.items() if node["kind"] == "promise"]
            assert len(promises) == (0 if i == 2 else 1)
            assert sum(target in promises for _, target in graph.links) == len(promises)
        assert len(set(requests)) == 4


@pytest.mark.fast
def test_fresh_lead_owner_inbox(tmp_path, monkeypatch):
    """Card replies miss input arriving inside a call, stale offers and a done builder skipping new work."""
    import asyncio
    from seldon.shared import frontdoor
    from seldon.shared.decisions import Waiting
    from seldon.shared.providers import render_question
    from seldon.lead2.store import SpecStore

    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    app = frontdoor.server()
    product = tmp_path / "desk"
    address = str(product)
    urgent = "Correct the audience to shift leads."
    idea = "Call it a shift log."
    ordinary = ["Keep the date.", "Show the time too."]
    detail = "Use a 24-hour clock."
    correction = "Switch to local time."
    change = "Send a copy to the next shift."
    builds = []

    def call(tool, **args):
        result = asyncio.run(app.call_tool(tool, dict(run=address, **args)))
        assert not result.is_error, result
        return result

    def reply(option):
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[dict(groupId="round", optionId=option)])

    class Provider:
        def invoke(self, q, started):
            kind, facts = q["kind"], q["facts"]
            prompt = render_question(q)[0]
            notes = facts.get("Owner notes", {})
            if kind == "LEAD2-ALIGN" and not expanding(q):
                if not notes:
                    call("note", words=idea)
                    answer = understanding(dict(reason="Initial draft", product_name="Desk",
                                                size="small", size_reason="One desk"))
                elif urgent not in prompt:
                    assert idea in prompt and "Initial draft" in prompt
                    assert call("note", words=urgent, now=True).structured_content["saved"]
                    answer = understanding(dict(reason="Obsolete audience", product_name="Desk",
                                                size="small", size_reason="One desk"))
                else:
                    assert idea in prompt and "Obsolete audience" not in prompt
                    answer = understanding(dict(reason="Keep shift records", product_name="Desk",
                                                size="small", size_reason="One desk",
                                                in_scope=["Shift leads save a log"]))
            elif kind == "LEAD2-ALIGN":
                assert urgent not in prompt
                answer = expansion()
            elif kind == "LEAD2-SPEC" and not builds:
                for words in ordinary:
                    call("note", words=words)
                answer = dict(reason="One log", story=[dict(ref="save", story="Save a log", core_job=True,
                              core_job_why="Main task", nice=False, nice_why="")],
                              promise=[dict(ref="entry", action="Save", result="Log retained", not_met_if="Lost")],
                              link=[dict(source="save", targets=["entry"])])
            elif kind == "REVIEW":
                assert all(words in prompt for words in ordinary)
                answer = dict(reason="Check timestamps", findings="Ready.",
                              inbox_effects={key: "Applied" for key in notes})
            elif kind == "WORK":
                folder = Path(q["execution"]["cwd"])
                if not builds:
                    timing = call("note", words=detail).content[0].text
                    assert "planner" in timing and "after the builder finishes" in timing
                    answer = dict(outcome="done")
                elif len(builds) == 1:
                    assert detail in prompt and q["execution"]["session"] == "desk-builder"
                    (folder / "format.txt").write_text("HH:mm")
                    call("note", words=correction, now=True)
                    answer = dict(outcome="done")
                else:
                    assert "Format in the local zone." in prompt
                    call("note", words=change)
                    answer = dict(outcome="done")
                builds.append(folder)
                answer["outcomes"] = met(facts, "Read format.txt")
                return json.dumps(answer), "desk-builder"
            elif kind == "LEAD2-SPEC" and detail in prompt:
                answer = dict(reason=detail)
            elif kind == "LEAD2-SPEC" and correction in prompt:
                answer = dict(reason="Format in the local zone.")
            else:
                assert kind == "LEAD2-SPEC" and change in prompt and detail not in prompt
                assert (builds[-1] / "format.txt").read_text() == "HH:mm"
                ref = next(line[1:].split("]")[0] for line in facts["Current proposal"].splitlines()
                           if line.startswith("[v"))
                answer = dict(reason="Ask before sharing", story_edits=[
                    dict(ref=ref, result="Copy sent", not_met_if="Copy missing")])
            return json.dumps(answer), None

    with closing(Run(product, tmp_path / "work", "Save a log.", {"ownerCards": True}, Provider(), None)) as run:
        assert run.step() == "ALIGN" and not run.store.cursor().decision
        assert run.step() == "ALIGN" and not run.store.cursor().decision
        assert run.step() == "A"
        first = call("state")
        address = first.structured_content["card"]["run"]
        assert "Shift leads save a log" in first.content[0].text and "Obsolete" not in first.content[0].text
        assert "Add a note any time: say 'note: ...'" in first.content[0].text
        assert idea in first.content[0].text and urgent in first.content[0].text
        approve_alignment(run, reply)
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        offered = call("state")
        text = offered.content[0].text
        notes = offered.structured_content["card"]["approval"]["notes"]["rows"]
        assert [row["words"] for row in notes] == ordinary
        assert all(row["result"] in text for row in notes)
        assert "Your notes since the last card" in text and urgent not in text
        assert all(line in text for line in ordinary) and text.count("Note recorded. No scope change shown") == 2
        reply("approve")
        assert run.step() == "L2-READY"
        before = SpecStore(run.store).snapshot()

        def wait(item):
            raise Waiting()

        run.user = wait
        assert not run.run().failure, run.store.records("lead2_fault")
        card = call("state").structured_content["card"]
        assert card["gate"] == "scope" and SpecStore(run.store).snapshot() == before
        assert all(line in str(card["changes"]) for line in [
            detail, "Note recorded. No scope change shown", change, "Log retained → Copy sent", "Lost → Copy missing"])


@pytest.mark.fast
def test_fresh_lead_qualified_pick_and_proposed_reversal(tmp_path):
    """Prior journeys used separate notes. A note on a listed pick failed before the planner saw it."""
    from seldon.shared import owner_cards, owner_card_views

    note = "Keep the signed original."
    question = _align3_question(1)
    initial = _align3_understanding(questions=[question], impossible_sizes=["micro"],
                                    in_scope=["Leads save handoffs"])
    initial["map"]["gaps"] = [dict(id="q1", role="lead", moment="normal", label="Handoff record",
                                   sameAs="", options=[])]

    def planner(call):
        facts = call["facts"]
        if expanding(call):
            return json.dumps(expansion())
        if call["kind"] == "LEAD2-STACK":
            archive = dict(question="Where do records live?", recommended="Local files",
                           recommended_means="Available offline", alternative="Hosted", alternative_means="Shared")
            return json.dumps(dict(reason="Keep a local copy", questions=[] if "Previous stack" in facts else [archive],
                                   stack=[dict(ref="store", decision="Files", reason="Offline", words="Save handoffs")]))
        if "Product understanding" not in facts:
            return json.dumps(initial)
        [(handle, saved)] = facts["Recorded product answers"].items()
        if "Use the shift log" in facts["Earlier replies"]:
            return json.dumps(dict(initial, questions=[], map=dict(initial["map"], gaps=[], roles=[], tiles=[]),
                                   in_scope=["Leads use the shift log"],
                                   revisions=[dict(before=handle, after="Shift log", why="Owner correction",
                                                   needs_choice=False)]))
        assert "Save" in saved and "Keep a record." in saved and note in saved
        assert not facts["Product understanding"]["walks"]["gaps"]
        return json.dumps(dict(reason="Review storage", product_name="Shift queue", size="small",
                               size_reason="One desk", map=dict(initial["map"], gaps=[], roles=[], tiles=[]),
                               in_scope=["Leads print handoffs"],
                               questions=[dict(question, id="renamed")],
                               matched_answers=[dict(question="renamed", decision=handle, action="match",
                                                     why="Same handoff")],
                               revisions=[dict(before=handle, after="Print instead", why="The network is down",
                                               needs_choice=True)]))

    with closing(Run(tmp_path / "desk", tmp_path / "workers", "Save handoffs.", {}, planner, None)) as run:
        assert run.step() == "A"
        request = run.store.cursor().decision
        picks = [dict(groupId="q1", optionId="o1", text=note)]
        _, submitted = owner_cards.submit(run.store, request, None, "save", picks, None, ValueError)
        assert submitted
        groups = {g["id"]: g for g in _align3_offer(run)["ask"]["groups"]}
        assert set(groups) == {"q1", "size", "round"}
        assert "micro" not in {o["id"] for o in groups["size"]["options"]}
        run.user = lambda item: owner_cards.deliver(run.store, item)
        assert run.step() == "ALIGN"
        assert run.step() == "A"
        card = owner_card_views.offer(run.store, "desk", run.store.cursor().decision, _align3_offer(run))
        [choice] = [g for g in card["groups"] if g["id"] not in {"size", "round"}]
        assert [o["label"] for o in choice["options"]][1:] == ["Print instead", "Other"]
        assert "Save" in choice["options"][0]["label"]
        for text in ("Save", "Print instead", "The network is down"):
            assert text in str(card["changes"]) and text in str(card["passage"])
        assert any(note in line for line in card["turn"]["settled"])
        assert card["turn"]["inScope"] == ["Leads save handoffs"]
        assert _align3_reply(run, (choice["id"], "o1"), ("size", "medium"),
                             words="Use the shift log") == "ALIGN"
        assert run.step() == "A"
        card = owner_card_views.offer(run.store, "desk", run.store.cursor().decision, _align3_offer(run))
        assert [g["id"] for g in card["groups"]] == ["round"]
        assert [d["text"] for d in card["turn"]["decisions"] if d["status"] == "answered"] == ["Shift log"]
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN"
        assert run.step() == "A"
        assert _align3_reply(run, ("round", "review")) == "A"
        assert _align3_reply(run, ("round", "approve")) == "L2-STACK"
        assert run.step() == "L2-STACK"
        assert _align3_reply(run, ("q1", "o1", "Use the shared archive"), ("round", "approve")) == "L2-STACK"
        assert run.step() == "L2-STACK"
        replies = run.store.records("question")[-1][2]["facts"]["Earlier replies"]
        assert "Local files" in replies and "Use the shared archive" in replies


def _card_browser(tmp_path, initial, dispatch, steps, *, advertise_tools=True):
    """Use Edge as the app host. Forward the rendered resource's calls to the run's MCP server."""
    from seldon.shared import frontdoor, owner_card_views

    from threading import Timer

    fixture = tmp_path / "card.json"
    fixture.write_text(json.dumps(dict(html=owner_card_views.Views.html(), initial=initial,
                                       advertise=advertise_tools)), encoding="utf-8")
    script = """
const fs = require('node:fs'), assert = require('node:assert/strict'), file = process.argv[2];
const lines = require('node:readline').createInterface({input:process.stdin});
const replies = lines[Symbol.asyncIterator]();
let lastReply;
require(process.argv[1])('about:blank', async ({page, errors}) => {
  await page.exposeFunction('dispatch', async params => {
    console.log(JSON.stringify(params));
    lastReply = replies.next();
    return JSON.parse((await lastReply).value);
  });
  await page.evaluate(({html, initial, advertise}) => {
    const frame = document.createElement('iframe');
    window.addEventListener('message', async ({source, data}) => {
      const send = message => source.postMessage({jsonrpc: '2.0', ...message}, '*');
      if (data.method === 'ui/initialize') send({id:data.id, result:{
        hostCapabilities: advertise ? {serverTools:{}} : undefined, hostContext:{
        theme:"dark", displayMode:"inline", availableDisplayModes:["inline", "fullscreen"]}}});
      if (data.method === 'ui/open-link') {
        window.openedLink = data.params.url;
        send({id:data.id, result:{}});
      }
      if (data.method === 'ui/request-display-mode') {
        window.requestedMode = data.params.mode;
        send({id:data.id, error:{message:"Stay inline"}});
      }
      if (data.method === 'ui/notifications/initialized')
        send({method:'ui/notifications/tool-result', params:{structuredContent:initial}});
      if (data.method === 'tools/call') {
        window.calls = (window.calls || 0) + 1;
        if (window.holdRead && data.params.name === "state")
          await new Promise(resolve => { window.releaseRead = resolve; });
        const value = await window.dispatch(data.params);
        if (value) send({id:data.id, result:{structuredContent:value}});
        else send({id:data.id, error:{message:"Lost response"}});
      }
    });
    document.body.style.margin = '0';
    frame.style.cssText = 'width:100%;height:1800px;border:0';
    frame.srcdoc = html; document.body.append(frame);
  }, JSON.parse(fs.readFileSync(file, 'utf8')));
  const card = page.frameLocator('iframe'), frame = page.locator('iframe');
  const button = name => card.getByRole('button', {name, exact:typeof name === 'string'});
  const text = value => card.getByText(value, {exact:true}).filter({visible:true});
  async function capture(name) {
    for (const width of [390, 1200]) {
      await page.setViewportSize({width, height: 1000});
      const size = await card.locator('body').evaluate(el => [el.scrollWidth, el.getBoundingClientRect().height]);
      assert.ok(size[0] <= width, 'Horizontal overflow ' + size);
      await frame.evaluate((el, h) => {el.style.height = Math.ceil(h) + 'px'; window.scrollTo(0, 0);}, size[1]);
      await frame.screenshot({path: file + name + width + '.png'});
    }
  }
  await page.setViewportSize({width:390,height:844});
""" + steps + """
  assert.deepEqual(errors, []);
}).catch(error => { console.error(error); process.exitCode = 1; }).finally(async () => {
  // A refresh sent just before browser shutdown still owns a reply on the shared pipe.
  await lastReply;
  process.exit();
});
"""
    browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
    with subprocess.Popen(["node", "-e", script, str(browser), str(fixture)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as host:
        # A wait timeout alone cannot interrupt a blocked read from the widget.
        def timeout():
            nonlocal expired
            expired = True
            host.kill()

        expired = False
        guard = Timer(90, timeout)
        guard.start()
        try:
            for line in host.stdout:
                params = json.loads(line)
                reply = dispatch(params["name"], **params["arguments"])
                print(json.dumps(reply), file=host.stdin, flush=True)
            assert host.wait() == 0
        finally:
            guard.cancel()
            if host.poll() is None:
                host.kill()
            if expired:
                pytest.fail("Owner card browser did not finish within 90 seconds")


@pytest.mark.fast
def test_fresh_lead_chat_codes_when_widget_calls_are_refused(tmp_path, monkeypatch):
    """A read can succeed on a host that blocks writes. Failed reads alone miss dead buttons after refresh."""
    import asyncio
    from seldon.shared import frontdoor, providers

    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    app = frontdoor.server()
    initial = _align3_understanding(questions=[_align3_question(i) for i in range(1, 4)])
    initial.update(in_scope=["A shared queue", "Saved history"], uses=["Review a shift"])
    catalog = {"codex": dict(installed=True, signedIn=True, version="stub", hint="",
                             models={"gpt-6.1-terra": ["medium"]})}
    run = Run(tmp_path / "queue", tmp_path / "workers", "Check the shifts.",
              dict(ownerCards=True, providers=providers.roles(), providerCatalog=catalog),
              lambda _: json.dumps(dict(answer=initial)), lambda item: frontdoor.delivery(tmp_path / "queue", item))

    def call(name, **args):
        result = asyncio.run(app.call_tool(name, {"run": str(run.store.project), **args}))
        assert not result.is_error, result
        return result.structured_content or json.loads(result.content[0].text)

    try:
        assert run.step() == "A"
        call("models", choices=call("models")["recommended"])
        refused = []
        reads = 0

        def read_only(name, **args):
            nonlocal reads
            if name != "state":
                refused.append(name)
                return None
            reads += 1
            if reads == 2:
                call("card_layout", layout="four")  # The owner said "four cards" in chat.
            return call(name, **args)

        _card_browser(tmp_path, call("state"), read_only, """
  await page.setViewportSize({width:400, height:1000});
  await card.getByText("Build · Saved history", {exact:true}).waitFor({state:"attached"});
  assert.equal(await card.getByRole("button").count(), 0);
  await text("Say 1A").waitFor();
  await text("Say: four cards").waitFor();
  await text("Say: change models").waitFor();
  assert.equal(await card.locator("body").evaluate(el => el.scrollWidth), 400);
  await card.locator("main").screenshot({path:file + "read-only400.png"});
  await text("How should shift 2 close?").click();
  await text("Say 2B").waitFor();
  await text("Say: one card").waitFor();
  assert.ok(await text("Say 2B").isVisible());
  assert.equal(await card.getByRole("button").count(), 0);
""", advertise_tools=False)
        assert not refused
        state = call("state")
        first = state["currentRequest"]
        assert "mapView" not in state["card"] and "thread" not in state["living"]
        assert state["card"]["inScope"] == ["A shared queue"]
        assert call("state", request=first, full_spec=True)["card"]["turn"]["inScope"] == initial["in_scope"]
        _card_browser(tmp_path, state, lambda *a, **kw: None, """
  await page.waitForFunction(() => window.calls && window.requestedMode);
  assert.equal(await page.evaluate(() => window.requestedMode), "fullscreen");
  await text("Say 1A").waitFor();
  await text("Say 1 + words").waitFor();
  await card.locator("#outline > summary").waitFor();
  assert.ok(await card.locator("#branches").isHidden());
  await card.locator("#outline > summary").press("Enter");
  await card.locator("#outline[open] #branches").waitFor();
  assert.ok((await card.locator("#branches").innerText()).includes("Shift queue"));
  assert.equal(await card.locator("#outline details[open]").count(),0);
  assert.ok(await card.locator("#elapsed").isHidden());
  await card.locator("#run-details summary").press("Enter");
  assert.ok(await card.locator("#elapsed").isVisible());
  await text("How should shift 2 close?").click();
  await text("Say 2B").waitFor();
  assert.equal(await card.getByRole("button").count(), 0);
  await capture("chat");
  assert.equal(await page.evaluate(() => window.calls), 1);
""")
        assert call("state")["living"]["layout"] == "four"  # Chat fallback never overwrites another host’s choice.
        # A successful read can still be followed by a refused write. Keep the draft, never claim success.
        _card_browser(tmp_path, state, lambda name, **args: None if name == "answer" else call(name, **args), """
  await button("Change models").click();
  await button("Apply choices").waitFor();
  await button("One card").click();
  await card.getByRole("button", {name:"One card", pressed:true}).waitFor();
  await button(/Save/).first().click();
  await card.getByRole("textbox").fill("Keep the original date.");
  await button(/Send reply/).click();
  await card.getByText(/Check in chat whether/).waitFor();
  await card.getByText(/Your draft · Save · Keep the original date/).waitFor();
  await text("Say 1A").waitFor();
  assert.equal(await card.getByRole("button").count(), 0);
""")
        # Hold a normal refresh past another poll tick. An overlapping read would displace its result.
        _card_browser(tmp_path, state, call, """
  await button("Four cards").click();
  await card.getByRole("button", {name:"Four cards", pressed:true}).waitFor();
  await page.evaluate(() => { window.holdRead = true; });
  await page.waitForFunction(() => !!window.releaseRead);
  const calls = await page.evaluate(() => window.calls);
  await page.waitForTimeout(2500);
  assert.equal(await page.evaluate(() => window.calls), calls);
  await page.evaluate(() => { window.holdRead = false; window.releaseRead(); });
  await text("How should shift 1 close?").waitFor();
""")
        reply = dict(request=first, replyId="chat-1", words="1 + Save a copy instead.")
        assert call("answer", **reply)["status"] == "submitted"
        assert run.step() == "A"
        assert call("answer", **reply)["status"] == "recorded"
        assert call("answer", request=first, replyId="late", words="1A")["status"] == "stale"
        second = call("state")
        assert second["card"]["groups"][0]["question"] == "How should shift 2 close?"
        assert second["card"]["groups"][0]["options"][0]["code"] == "1A"
        assert call("answer", request=second["currentRequest"], replyId="chat-2",
                    words="1 a + Keep the original date.")["status"] == "submitted"
        assert run.step() == "ALIGN"
        assert [(p["group"], p["optionId"], p["text"]) for _, _, row in run.store.records("user_words")
                for p in row["picks"]] == [
            ("q1", "other", "Save a copy instead."), ("q2", "o1", "Keep the original date.")]
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_alignment_off_page_map_click(tmp_path, monkeypatch):
    """Only a browser can catch a gap that submits immediately or forgets picks across local browsing."""
    import asyncio

    from seldon.shared import frontdoor


    answer = _align3_understanding(questions=[_align3_question(i) for i in range(1, 6)])
    answer["map"]["tiles"] = [dict(id=f"step{i}", role="lead", moment="normal", surface="main",
                                   label=f"Review item {i}") for i in range(8)]
    answer["map"]["gaps"] = [dict(id="copy", role="lead", moment="normal", label="Closing",
                                  options=[], sameAs="q5")]
    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    app = frontdoor.server()
    product = tmp_path / "desk"

    def planner(q):
        if prior := q["facts"].get("Product understanding"):
            for gap in answer["map"]["gaps"]:
                gap["role"] = prior["walks"]["roles"][0]["id"]
        return json.dumps(dict(answer=answer))

    run = Run(product, tmp_path / "workers", "Check the shifts.", {"ownerCards": True},
              planner, lambda item: frontdoor.delivery(product, item))

    def call(name, **values):
        result = asyncio.run(app.call_tool(name, values))
        assert not result.is_error, result
        return result.structured_content

    try:
        assert run.step() == "A"
        state = call("state", run=str(product), request=run.store.cursor().decision)
        _card_browser(tmp_path, state, call, """
  await text("Map and ideas").click();
  await text("How should shift 1 close?").waitFor();
  assert.equal(await card.locator('fieldset [aria-pressed=true]').count(), 0);
  await card.locator('[data-map-id="tile:step7"]').click();
  await button("Correct this step").waitFor();
  await card.locator('[data-map-id="gap:copy"]').click();
  await text("How should shift 5 close?").waitFor();
  await card.getByRole('group', {name:"How should shift 5 close?",exact:true}).getByRole('button',{name:/Save/}).click();
  await text("How should shift 5 close?").click();
  await text("How should shift 1 close?").click();
  await button(/Send reply · 4 still open/).click();
  await card.getByText(/Submitted · waiting/).waitFor();
  assert.equal(await button(/Send reply/).isVisible(), false);
""")
        assert run.step() == "A"
        assert {g["id"] for g in _align3_offer(run)["ask"]["groups"]} == {"q1", "q2", "q3", "q4", "size", "round"}
        assert "Saved · Save" in _align3_offer(run)["ask"]["delta"]
        # The same gap comes back alone. A settled answer must not reopen under its map alias.
        answer.update(questions=[], person=[], matched_answers=[
            dict(question="gap:copy", decision="d1", action="match", why="Already saved.")])
        gap = answer["map"]["gaps"][0]
        answer["map"]["gaps"] = [gap, dict(gap, id="time", label="When do we close?", sameAs="")]
        assert _align3_reply(run, words="Keep the closing walk.") == "ALIGN"
        assert run.step() == "A"
        remaining = {g["id"] for g in _align3_offer(run)["ask"]["groups"]}
        assert {"q1", "gap:time"} <= remaining and remaining.isdisjoint({"q5", "gap:copy"})
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("status_process", [pytest.param(["-c", """
import sys
from pathlib import Path
from seldon.lead2.pages import status_server
# Stand in for a second network interface without exposing test data on the LAN.
status_server.lan_address = lambda: "127.0.0.2"
status_server.serve(Path(sys.argv[1]))
"""], id="second-interface")], indirect=True)
def test_fresh_lead_phone_status(tmp_path, monkeypatch, status_process):
    """Local-only journeys miss unusable phone links and accidental remote preview or registry writes."""
    import asyncio
    from http.client import HTTPConnection
    from urllib.error import HTTPError, URLError
    from urllib.parse import urljoin, urlsplit
    from urllib.request import ProxyHandler, Request, build_opener

    from seldon.shared import frontdoor, providers

    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_LAN", "1")
    catalog = {"codex": dict(installed=True, signedIn=True, version="stub", hint="",
                             models={"gpt-6.1-terra": ["medium"]})}
    app = frontdoor.server(lambda: dict(providers=providers.roles(), providerCatalog=catalog))
    project = str(tmp_path / "desk")
    catalog["codex"]["signedIn"] = False
    start = asyncio.run(app.call_tool("start", dict(folder=project, dream="Close each shift.")))
    local = start.structured_content["statusPage"]
    phone = start.structured_content["onYourPhone"]
    assert phone == local.replace("127.0.0.1", "127.0.0.2")
    for result in (start, asyncio.run(app.call_tool("state", dict(run=project)))):
        assert result.structured_content["onYourPhone"] == phone
        assert "On your phone" in result.content[0].text and phone in result.content[0].text

    def read(url, data=None, **headers):
        with build_opener(ProxyHandler({})).open(Request(url, data, headers), timeout=3) as response:
            return response.read().decode()

    for url in (local, phone):
        page = read(url)
        assert "On your phone" in page and f'href="{phone}"' in page
    assert json.loads(read(phone + "state.json"))["waiting"]["gate"] == "Model setup"
    assert 'href="proof"' in read(urljoin(phone, "walk"))
    key = urlsplit(phone).path.split("/")[1]
    for url, data, headers in (
        (phone.replace(key, "wrong"), None, {}),
        (phone, None, {"Host": urlsplit(local).netloc}),
        (urljoin(phone, "/register"), os.fsencode(project), {"X-Seldon-Key": key}),
        (urljoin(phone, "/register"), os.fsencode(project), {"X-Seldon-Key": key, "Host": urlsplit(local).netloc}),
        (phone + "walk-preview/build", b"", {}),
        (phone + "walk-preview/build/stop", b"", {}),
    ):
        with pytest.raises(HTTPError) as denied:
            read(url, data, **headers)
        assert denied.value.code == 404

    # The registration body can arrive in a later TCP segment than its headers.
    with closing(HTTPConnection(urlsplit(phone).netloc, timeout=3)) as client:
        client.putrequest("POST", "/register")
        client.putheader("X-Seldon-Key", key)
        client.putheader("Content-Length", str(len(os.fsencode(project))))
        client.endheaders()
        time.sleep(0.01)
        client.send(os.fsencode(project))
        with client.getresponse() as reply:
            assert reply.status == 404 and reply.read()

    monkeypatch.setenv("SELDON_LAN", "0")
    state = asyncio.run(app.call_tool("state", dict(run=project)))
    assert "onYourPhone" not in state.structured_content and phone not in read(local)
    with pytest.raises(URLError) as closed:
        read(phone)
    assert isinstance(closed.value.reason, ConnectionRefusedError)


def _first_product_card(project):
    from seldon.shared import frontdoor

    def planner(question):
        return json.dumps(dict(answer=_align3_understanding(questions=[_align3_question(2)])))

    with closing(Run.reopen(project, planner, None)) as run:
        assert run.step() == "A"
    return frontdoor.state(project)


@pytest.mark.fast
def test_fresh_lead_reconnect_links_and_note(tmp_path, monkeypatch, status_process):
    """A clean restart misses a different listener taking the address and a handle-only state read."""
    import asyncio
    import socket
    from urllib.parse import urlsplit
    from urllib.request import urlopen
    from seldon.shared import frontdoor, providers

    monkeypatch.setenv("SELDON_ON", "cards")
    project = str(tmp_path / "desk")
    catalog = {"codex": dict(installed=True, signedIn=True, version="stub", hint="",
                             models={"gpt-6.1-terra": ["medium"]})}
    app = frontdoor.server(lambda: dict(providers=providers.roles(), providerCatalog=catalog))

    def call(tool, **args):
        result = asyncio.run(app.call_tool(tool, args))
        assert not result.is_error, result
        return result.structured_content

    monkeypatch.setattr(frontdoor, "spawn", _first_product_card)
    first = call("start", folder=project, dream="Keep track of drafts.")
    status_process()
    # The first restart after upgrade reads the original two-column registry.
    import sqlite3
    from seldon.lead2.pages.status_page import registry_path

    with closing(sqlite3.connect(registry_path())) as registry:
        registry.execute("ALTER TABLE server DROP COLUMN moved")
    app = frontdoor.server()
    state = call("state", run=project)
    assert state["statusPage"] == first["statusPage"] and state["statusHome"] == first["statusHome"]
    assert not state.get("statusMoved")
    assert "restarted" in state["living"]["now"].lower()
    card = state["card"]
    status_process()
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", urlsplit(first["statusPage"]).port))
        moved = call("state", run=card["run"], request=card["request"])
        assert moved["statusPage"] != first["statusPage"]
        assert moved["statusPage"].startswith(moved["statusHome"])
        assert any("moved" in line.lower() for line in moved["card"]["notices"])
        with urlopen(moved["statusPage"] + "state.json", timeout=5) as response:
            assert json.load(response)["waiting"]["gate"] == card["gate"]
        note = call("note", run=card["run"], words=r"Use D:\Shared Files\s1 for drafts.")
        assert note["statusPage"] == moved["statusPage"] and "after" in note["message"]
        assert "planner" in note["message"] and "answer" in note["message"]
        refreshed = call("state", run=card["run"])["card"]
        queued, = refreshed["changes"]["Your notes since the last card"]
        assert queued["title"] == r"Use D:\Shared Files\s1 for drafts." and "answer" in queued["summary"]
    assert call("state", run=project)["statusPage"] == moved["statusPage"]


@pytest.mark.fast
def test_fresh_lead_background_wait(tmp_path, monkeypatch, status_process):
    """The host must be able to launch the wait from the very first working result.
    An open-card start cannot prove the command works before the first question.
    """
    import asyncio
    from contextlib import ExitStack

    from seldon.shared import frontdoor, providers

    project = tmp_path / "Owner's desk"
    monkeypatch.setenv("SELDON_ON", "cards")
    app = frontdoor.server(lambda: dict(providers=providers.roles()))

    def call(tool, **args):
        reply = asyncio.run(asyncio.wait_for(app.call_tool(tool, args), 10))
        assert not reply.is_error, reply
        if args.get("full_spec"):
            assert reply.structured_content["next"] in reply.content[0].text
        return reply.structured_content or json.loads(reply.content[0].text)

    def planner(question):
        return json.dumps(dict(answer=_align3_understanding(questions=[_align3_question(1)])))

    def start(folder):
        nonlocal run
        run = stack.enter_context(closing(Run.reopen(folder, planner, None)))
        return frontdoor.state(folder)

    def wait(*args):
        return subprocess.run([sys.executable, "-m", "seldon.shared.cli", "wait", str(project), *args],
                              text=True, capture_output=True, timeout=15)

    run = None
    with ExitStack() as stack:
        monkeypatch.setattr(frontdoor, "spawn", start)
        started = call("start", folder=str(project), dream="Close each shift.")
        page = started["statusPage"]
        progress = call("state", run=str(project), full_spec=True)
        assert started["status"] == "RUNNING" and started["next"] == progress["next"]
        assert "seldon wait" in started["next"] and "background" in started["next"]
        command = progress["next"].split("`")[1]
        shell = ["powershell.exe", "-NoProfile", "-Command"] if os.name == "nt" else ["sh", "-c"]
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        # No lease between turns used to wake the relay even though the planner still owes its draft.
        run.close()
        frontdoor.pause(project)
        assert frontdoor.state(project)["reason"]
        paused = wait("--timeout", "0")
        assert paused.returncode == 0 and "paused" in paused.stdout
        with closing(Run.reopen(project, planner, None)) as turn:
            from seldon.lead2.common import chat
            chat.set_paused(turn.store, False)
        with subprocess.Popen([*shell, command + " --timeout 20"], cwd=tmp_path, env=env,
                              stdout=subprocess.PIPE, text=True) as watcher:
            expired = wait("--timeout", "1")
            assert expired.returncode == 3 and "timeout" in expired.stdout and page in expired.stdout
            assert watcher.poll() is None
            start(project)
            assert run.step() == "A"
            line, _ = watcher.communicate(timeout=15)
            assert watcher.returncode == 0 and len(line.splitlines()) == 1
        card = call("state", run=str(project))["card"]
        assert "needs-owner" in line and card["request"] in line.split() and page in line
        receipt = call("answer", run=card["run"], request=card["request"], replyId="shift",
                       words="The lead closes the shift.")
        note = call("note", run=card["run"], words="Keep the audit.")
        assert command in receipt["next"] and command in note["next"]
    # Lease loss with a queued reply used to wait forever. A live controller could hide this.
    idle = wait("--timeout", "0")
    assert idle.returncode == 0 and "resume" in idle.stdout and "queued" in idle.stdout, idle.stdout
    assert call("stop", run=str(project))["status"] == "STOPPED"
    finished = wait()
    assert finished.returncode == 1 and "finished" in finished.stdout and page in finished.stdout


@pytest.mark.fast
def test_fresh_lead_mcp_update_keeps_first_card_and_refreshes_status(tmp_path, monkeypatch, status_process):
    """A CLI run misses the first card and a chat holding yesterday's tools and page.
    A controller that keeps stepping could hide an answer or state waiting for the next question.
    """
    import asyncio
    from contextlib import closing
    from urllib.request import urlopen

    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from seldon.lead2.pages import status_page
    from seldon.shared import frontdoor, owner_cards, providers

    source = Path(frontdoor.__file__).resolve().parents[1]
    package = tmp_path / "seldon"
    shutil.copytree(source, package, ignore=shutil.ignore_patterns("__pycache__"))
    project = tmp_path / "desk"
    catalog = {"codex": dict(installed=True, signedIn=True, version="stub", hint="",
                             models={"gpt-6.1-terra": ["medium"]})}
    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    with monkeypatch.context() as old:
        # Start a real listener with a visibly different projection.
        with (package / "lead2/pages/status_read.py").open("a") as release:
            release.write("\ndef status(store): return {'obsolete': True}\n")
        old.setenv("PYTHONPATH", str(tmp_path))
        version = subprocess.check_output([sys.executable, "-B", "-c",
            "from seldon.shared.version import code_version; print(code_version())"], text=True).strip()
        old.setattr(status_page, "code_version", lambda: version)
        old.setattr(frontdoor, "spawn", _first_product_card)
        app = frontdoor.server(lambda: dict(providers=providers.roles(), providerCatalog=catalog))
        start = asyncio.run(app.call_tool("start", dict(folder=str(project), dream="Close each shift.")))
        page = start.structured_content["statusPage"]
        with urlopen(page + "state.json", timeout=5) as response:
            assert json.load(response)["obsolete"]

    assert status_page.links(project)["statusPage"] == page

    def status():
        with urlopen(page + "state.json", timeout=5) as response:
            return json.load(response)

    assert status()["waiting"]["gate"] == "A"
    params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "seldon.shared.frontdoor", "mcp"],
                                  cwd=tmp_path, env={"SELDON_HOME": os.environ["SELDON_HOME"], "SELDON_ON": "cards,card-buttons"})

    async def journey():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            broken = tmp_path / "broken"
            frontdoor.side(broken).mkdir()
            (frontdoor.side(broken) / "state.sqlite3").write_bytes(b"private broken database")
            error = await client.call_tool("state", dict(run=str(broken)))
            message = error.content[0].text
            assert error.is_error and "state" in message and "retry" in message and "private" not in message
            first = await client.call_tool("state", dict(run=str(project)))
            for initial in (start, first):
                assert "seldon wait" in initial.content[0].text and "background" in initial.content[0].text
                assert initial.content[0].text.count(initial.structured_content["whenWorking"]) == 1
            card = first.structured_content["card"]
            assert card["kind"] == "map" and card == start.structured_content["card"]
            assert first.structured_content["living"]["offerModels"]
            assert any("gpt-6.1-terra" in line for line in card["notices"])
            assert card["request"] == start.structured_content["waitingFor"]["request"]
            with (package / "shared/owner_card_views.py").open("a") as release:
                release.write("\noriginal = describe\ndef describe(card, *, full=False):\n"
                              "    return 'Updated ' + original(card, full=full)\n")
            updated = await client.call_tool("state", dict(run=card["run"]))
            assert updated.content[0].text.startswith("Updated "), updated
            assert updated.structured_content["card"] == card
            assert "restarted after an update" in updated.structured_content["living"]["now"]

            def planner(question):
                return json.dumps(dict(answer=_align3_understanding(questions=[_align3_question(1)])))

            with closing(Run.reopen(project, planner, lambda item: frontdoor.delivery(project, item))) as run:
                # Do not advance the controller until chat has its receipt and can read status.
                async with asyncio.timeout(30):
                    reply = await client.call_tool("answer", dict(run=card["run"], request=card["request"],
                        replyId="revise", words="Close the first shift instead."))
                    saved = reply.structured_content
                    assert saved["status"] == "submitted" and saved["replyId"] == "revise"
                    assert "card" not in saved and owner_cards.pending(run.store, card["request"])
                    assert "queued" in saved["message"] and saved["message"] in reply.content[0].text
                    assert "seldon wait" in saved["next"] and "background" in reply.content[0].text
                    assert run.step() == "ALIGN" and len(run.store.records("provider_setup")) == 1
                    await client.send_ping()
                    progress = await client.call_tool("state", dict(run=card["run"]))
                    assert "card" not in progress.structured_content and "living" not in progress.structured_content
                    assert "planner" in progress.content[0].text and "background" in progress.content[0].text
                    assert progress.structured_content["statusPage"] == page
                    assert run.step() == "A"
            question = await client.call_tool("state", dict(run=str(project)))
            assert "How should shift 1 close?" in question.content[0].text
            assert question.structured_content["card"]["request"] != card["request"]
            recorded = await client.call_tool("state", dict(
                run=card["run"], request=card["request"], replyId="revise"))
            assert recorded.structured_content["statusPage"] == page
            assert recorded.structured_content["receipt"]["id"] == saved["id"]
            assert recorded.structured_content["receipt"]["status"] == "recorded"
            assert recorded.structured_content["receipt"]["receivedAt"] >= saved["submittedAt"]
            waiting = status()
            assert waiting["waiting"] and waiting["timeCost"]["activeStartedAt"] is None

    asyncio.run(journey())


@pytest.mark.fast
def test_fresh_lead_card_correction_survives_loss_and_follows_the_approved_story(tmp_path, monkeypatch, status_process):
    """Follow a mixed reply through loss and Lock. Separate stages miss buried answers and lost map steps."""
    import asyncio

    from seldon.lead2.pages import status_page
    from seldon.lead2.pages.status_read import status
    from seldon.lead2.planning import align_turn
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor, owner_cards


    product = tmp_path / "register"
    note = r"  Include the audit now. Export it later, then archive in C:\Team Files\s1. What am I missing?  "
    advice = ("Now, log who opens the audit so misuse is traceable. "
              "Later, test a restore before deleting originals or the archive could be unreadable.")
    condition = "Only if the reviewer can inspect history."
    quality = "Reopening a shift preserves every signed entry."
    initial = _align3_understanding(questions=[_align3_question(i) for i in range(1, 6)])
    initial.update(in_scope=["People can read the queue"], uses=["Review staffing using the queue"])
    initial["person"].append(dict(ref="reader", role="Reviewer"))
    initial["map"]["roles"].append(dict(id="reader", label="Reviewer"))
    initial["map"]["tiles"].append(dict(id="read", role="reader", moment="normal", label="Read queue", surface="main"))
    initial["map"]["moments"] = [dict(id="normal", label="Close the shift"), dict(id="setup", label="Open")]
    initial["map"]["tiles"].extend([
        dict(id="sign", role="lead", moment="setup", label="Open the register", surface="main"),
        dict(id="queue", role="reader", moment="setup", label="Find a shift", surface="main")])
    initial["map"]["surfaces"][0]["outcome"] = "Keep a signed record across shift changes."
    initial["map"]["gaps"] = [dict(id="close", role="lead", moment="normal", label="Closing", sameAs="q1", options=[])]
    initial["map"]["outOfScope"] = [dict(id="audit", label="Audit")]
    challenge = dict(kind="challenge", text="A printout can be lost.", evidence="Only paper survives closing.",
                     alternative="Keep a signed copy.", focus=["q1"], branches=[], cost="One signature.", payoff="")
    initial["turn"] = [challenge]

    def provider(question):
        facts = question["facts"]
        if question["kind"] == "LEAD2-SPEC":
            assert facts["Vision quality bar"] == [quality]
            assert "review history in the queue" in facts["Current proposal"]
            stories = [line.split("]", 1)[0][1:] for line in facts["Current proposal"].splitlines() if line.startswith("[s")]
            return json.dumps(dict(answer=dict(reason="Deliver the audit", build_order=[
                dict(outcome="Inspect history", stories=stories)])))
        if facts.get("Checking explicit Lock with planning note"):
            assert facts["Earlier replies"].count(condition) == 1
            answer = {**expansion(), "reason": "Include history inspection.",
                      "synthesis": [dict(initial["synthesis"][0], quality=[quality])], "note_effect": [dict(effect="change", why="Require signed history.")]}
        elif expanding(question):
            people = facts["Product understanding"]["walks"]["roles"]
            answer = {**expansion(), "ideas": [_align3_idea("history", people=[r["id"] for r in people])],
                      "ghosts": [dict(id="inspect-" + r["id"], role=r["id"], idea="history",
                                      moment="normal", label="Inspect history", scope="in") for r in people],
                      "turn": [dict(challenge, kind="propose", focus=["history"], text="Link signed changes.",
                                    payoff="One audit trail.", cost="Store immutable entries."),
                               dict(challenge, kind="what-if", text="One signature might change.", focus=["history"], branches=["What if a shift reopens?"])],
                      "readiness": [dict(ready=True, why="Both roles can review the audit.")]}
        elif "Product understanding" not in facts:
            answer = initial
        elif facts["Earlier replies"].endswith(note):
            [handle] = facts["Recorded product answers"]
            lead = facts["Product understanding"]["walks"]["roles"][0]["id"]
            answer = understanding(dict(reason="Include the audit now.", product_name="Queue", size="small",
                size_reason="One queue", questions=[dict(_align3_question(1), question="Who reads history?"),
                                                    _align3_question("renamed")],
                matched_answers=[dict(question="qrenamed", action="match", decision=handle, why="Same closing rule.")],
                concerns=[dict(question="q1", disposition="material", why="Controls visibility.")],
                turn=[dict(challenge, kind="reflect", focus=["lead"],
                           text="The audit moved into this release."),
                      dict(challenge, kind="reflect", focus=["export"], text="Export later."),
                      dict(challenge, kind="reflect", focus=["archive"], text="Archive afterwards."),
                      challenge],
                named=[dict(id="advice", kind="question", quote="What am I missing?", person="", reason=advice,
                            source=facts["Latest owner message ID"])],
                note_effect=[dict(effect="change", why="Audit now included.")],
                remove_map=[dict(collection="outOfScope", id="audit"), dict(collection="tiles", id="queue")],
                story=[dict(ref="audit", title="Audit", story="Read the shift audit.", surface="main"),
                       dict(ref="file", title="Export", story="Save a copy of the audit.", surface="main")],
                link=[dict(source="brief", targets=["audit", "file"])],
                placements=[dict(tile="lead", stories=["audit"], feature="Records", scope="in",
                                 confidence="decided", decision="unknown", why="Owner requested it."),
                            dict(tile="export", stories=["file"], feature="Records", scope="later",
                                 confidence="asked for", decision="", why="After the first release.")]),
                mapped=dict(surfaces=[], roles=[], moments=[], gaps=[], links=[], outOfScope=[],
                            tiles=[dict(id="export", role=lead, moment="growth",
                                        label="Export audit", surface="main")]))
        else:
            ids = facts["Open issue IDs by question"]
            answer = understanding(dict(reason="Only leads read history.", product_name="Queue", size="small",
                size_reason="One queue", matched_answers=[dict(question=key, action="answer", decision=ref,
                   why="Leads only." if key == "q1" else "Print.") for key, ref in ids.items()]),
                mapped=dict(surfaces=[], roles=[], moments=[], tiles=[], gaps=[], links=[], outOfScope=[]))
        return json.dumps(dict(answer=answer))

    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    app = frontdoor.server()

    def call(name, **values):
        result = asyncio.run(app.call_tool(name, {"run":str(product), **values}))
        assert not result.is_error, result
        return result.structured_content

    def current():
        return frontdoor.state(product)["waitingFor"]["ask"]

    run = Run(product, tmp_path / "workers", "Keep shifts accurate.", {"ownerCards": True}, provider, None)
    try:
        assert run.step() == "A"
        first = current()["turn"]
        assert first["owner"]["words"] == "Keep shifts accurate." and "q5" in first["remaining"]
        assert first["moves"][0]["evidence"] == challenge["evidence"]
        envelope = {}

        def lose_response(name, **values):
            nonlocal run
            result = call(name, **values)
            if name != "answer":
                return result
            assert not envelope and result["status"] == "submitted"
            envelope.update(values)
            pending = status(run.store)
            assert not pending["waiting"] and pending["frames"][-1]["activity"] == "Recording reply"
            run.close()
            run = Run.reopen(product, provider, lambda item: frontdoor.delivery(product, item))
            assert call("answer", **envelope)["status"] == "submitted"
            assert run.step() == "ALIGN" and run.step() == "A"
            return None

        _card_browser(tmp_path, call("state", request=first["request"]), lose_response, """
  await text("What we build").waitFor();
  await text("Review staffing using the queue").waitFor();
  await card.locator("#outline > summary").waitFor();
  assert.ok(await card.locator("#branches").isHidden());
  await card.locator("#outline > summary").press("Enter");
  await card.locator("#outline[open] #branches").waitFor();
  assert.ok((await card.locator("#branches").innerText()).includes("Shift queue"));
  assert.equal(await card.locator("#outline details[open]").count(),0);
  await card.locator("#outline > summary").press("Enter");
  await card.locator("#branches").waitFor({state:"hidden"});
  await text("How should shift 1 close?").waitFor();
  await text("Map and ideas").click();
  await text("Reviewer").waitFor();
  const gap = card.locator('[data-map-id="gap:close"]');
  const badge = gap.locator('small');
  assert.ok(await badge.isVisible());
  assert.match(await badge.innerText(),/open|unanswered|pending/i);
  await page.setViewportSize({width:430,height:844});
  assert.ok(await card.locator('html').evaluate(el=>el.scrollWidth<=el.clientWidth));
  await capture("first");
  await page.setViewportSize({width:390,height:844});
  await card.locator('[data-map-id="gap:close"]').click();
  await card.getByRole('group', {name:"How should shift 1 close?",exact:true}).getByRole('button',{name:/Save/}).click();
  await card.getByRole('textbox').fill(""" + json.dumps(note) + """);
  await button(/Send reply/).click();
  await text("You · Recorded").first().waitFor();
  await text("More").click();
  await card.getByText(/The audit moved into this release/).first().waitFor();
  await card.getByText(/log who opens the audit/).first().waitFor();
  await text("Map and ideas").click();
  await button(/Later · Export audit · .*New/).waitFor();
  assert.ok(await badge.isVisible());
  assert.match(await badge.innerText(),/\\b(answered|settled|resolved)\\b/i);
  const removed = card.locator('summary').filter({hasText:"Find a shift"});
  assert.ok(await removed.locator("s").isVisible());
  assert.match(await removed.innerText(),/drop/i);
  await text("Needs placement").waitFor();
  await card.locator(".sm-edge").filter({hasText:"Archive afterwards."}).waitFor();
  await card.locator('[data-map-id="gap:close"]').click();
  await card.locator('details[open]').getByText("How should shift 1 close?",{exact:true}).waitFor();
  await text("Full history").click();
  await text("More").click();
  await text("Who reads history?").waitFor();
  assert.equal(await card.locator("fieldset [aria-pressed=true]").count(), 0);
  await capture("correction");
""")
        # Checking stored words alone misses local view redaction and ID substitution.
        saved = call("answer", **envelope)
        assert saved["status"] == "recorded" and saved["owner"]["words"] == note
        assert call("state", full_spec=True)["card"]["turn"]["owner"]["words"] == note
        assert any(note in view["owner"] for view in status(run.store)["views"].values())
        assert call("answer", **{**envelope, "replyId": "late"})["status"] == "stale"
        assert len(run.store.records("user_words")) == 1
        corrected = current()
        turn, view = corrected["turn"], corrected["mapView"]
        assert turn["owner"]["words"] == note and [p["label"] for p in turn["owner"]["picks"]] == ["Save"]
        first_move, *rest = turn["moves"]
        assert first_move["kind"] == "answer" and first_move["text"] == advice
        assert [move["kind"] for move in rest] == ["reflect"] * 3
        [export] = [t for t in view["tiles"] if t["label"] == "Export audit"]
        assert export["ownerSource"] == turn["owner"]["receipt"] and export["scope"] == "later"
        assert view["counts"]["later"] == 1
        assert any(row["label"] == "Archive afterwards." and row["why"] for row in view["unplaced"])
        assert turn["noteEffect"]["why"] == "Audit now included."
        banner = status(run.store)["waiting"]["title"]
        assert banner == " ".join([turn["noteEffect"]["why"], corrected["groups"][0]["question"]])
        assert {g["id"] for g in turn["issues"]} == {"q1", "q2", "q3", "q4", "q5"}
        assert view["gaps"][0]["receipt"] == turn["owner"]["receipt"] and not view["gaps"][0]["group"]
        shown = asyncio.run(app.call_tool("state", dict(run=str(product), request=turn["request"], full_spec=True)))
        with monkeypatch.context() as plain:
            plain.delenv("SELDON_ON")
            plain.setattr("seldon.lead2.pages.status_page.links", lambda _: {})
            plain_state = asyncio.run(frontdoor.server().call_tool("state", dict(run=str(product), full_spec=True)))
            assert plain_state.structured_content["thread"][0]["words"] == note
            text = plain_state.content[0].text
            assert text == shown.content[0].text and note in text and "Audit now included." in text
            assert shown.structured_content["card"]["outline"] in text
            assert text.index(advice) < text.index("Audit now included.")
        card = shown.structured_content["card"]
        assert card["mapView"]["gaps"][0]["receipt"] == turn["owner"]["receipt"]
        assert any(g["question"] == "Who reads history?" for g in card["groups"])
        assert status(run.store)["frames"][-1]["alignment"] == turn["alignment"]
        assert view["tiles"][0]["confidence"] == "unresolved"
        assert [t["label"] for t in view["tiles"]][1] == "Read queue"
        assert {r["id"] for r in view["changes"] if r["change"] == "dropped"} == {"audit", "queue"}
        assert view["counts"]["in"] == 1
        assert _align3_reply(run, ("round", "confirm")) == "A"
        assert "Who reads history?" in current()["delta"]
        with monkeypatch.context() as plain:
            plain.delenv("SELDON_ON")
            plain.setattr("seldon.lead2.pages.status_page.links", lambda _: {})
            chat = frontdoor.server()
            result = asyncio.run(chat.call_tool("state", {"run": str(product)}))
            assert "Who reads history?" in result.content[0].text or "more open" in result.content[0].text
            response = asyncio.run(chat.call_tool("answer", dict(run=str(product), request=current()["turn"]["request"],
                                   replyId="words", words="Leads only. Print all other shifts.")))
            assert response.structured_content["receipt"]["status"] == "submitted"
            run.user = lambda item: frontdoor.delivery(product, item)
            assert run.step() == "ALIGN"
        assert run.step() == "A" and not current()["turn"]["issues"]
        assert _align3_reply(run, ("round", "confirm")) == "ALIGN" and run.step() == "A"
        draft = current()
        idea = draft["turn"]["moves"][0]["focus"][0]
        assert draft["turn"]["moves"][1]["branches"] == ["What if a shift reopens?"]
        assert draft["mapView"]["counts"]["ideas"] == draft["mapView"]["counts"]["in"] == 1
        def review_idea(name, **values):
            result = call(name, **values)
            if name == "answer":
                run.user = lambda item: frontdoor.delivery(product, item)
                assert run.step() == "A"
            return result

        shown = asyncio.run(app.call_tool("state", dict(run=str(product), request=draft["turn"]["request"], full_spec=True)))
        assert "Link signed changes." in shown.content[0].text and "What if a shift reopens?" in shown.content[0].text
        _card_browser(tmp_path, shown.structured_content, review_idea, """
  await text("Map and ideas").click();
  await text("In 1").waitFor();
  assert.equal(await button("Add").count(), 2);
  // The map must keep its reading order when one neighbor is grouped and the next is a ghost.
  const steps = card.getByRole("button", {name:/Shift lead · Close the shift/});
  assert.match(await steps.first().innerText(), /Keep a shared queue/);
  await capture("idea");
  await button("Add").first().click();
  await text("In 1").waitFor();
  await button("Review the vision").click();
  await card.locator(".full-plan > summary").press("Enter");
  await text("Map and ideas").click();
  await text("In 2").waitFor();
  assert.match(await steps.first().innerText(), /Keep a shared queue/);
  await card.locator(".exchange > .reply-actions .reply-actions button").waitFor();
  assert.equal(await button("Add").count(), 0);
  assert.equal(await text("W1").count(), 0);
""")
        review = current()["mapView"]
        assert review["counts"]["in"] == 2 and review["counts"]["ideas"] == 0
        [story] = [key for key, row in review["stories"].items() if len(row["steps"]) == 2]
        assert "wave" not in review["stories"][story]
        assert [row["id"] for row in review["changes"] if row["change"] == "included"] == [story]
        assert _align3_reply(run, ("round", "approve-note"), words=condition) == "ALIGN"
        assert run.step() == "A" and not SpecStore(run.store).pins()
        lock = current()["turn"]
        assert lock["quality"] == [quality] and lock["noteEffect"]["effect"] == "change"
        # A saved four-card view can advance to Plan before the Dream widget's first read returns.
        call("card_layout", layout="four")
        dream_card = call("state")
        approval = dict(request=lock["request"], replyId="lock", selections=[dict(groupId="round", optionId="approve")])
        assert call("answer", **approval)["status"] == "submitted"
        run.user = lambda request: owner_cards.deliver(run.store, request)
        assert run.step() == "L2-SPEC" and call("answer", **approval)["status"] == "recorded"
        assert run.step() == "L2-REVIEW"
        _card_browser(tmp_path, dream_card, call, """
  await text("Read-only").waitFor();
  assert.equal(await card.locator(".exchange > .reply-actions .reply-actions button").count(), 0);
  await button("One card").click();
  await card.getByRole("heading", {name:"Proposed plan"}).waitFor();
  await text("W1").first().waitFor();
  assert.equal(await card.locator(".exchange > .reply-actions .reply-actions button").count(), 0);
  await capture("plan");
""")
        one = call("state", request=lock["request"], replyId="lock", full_spec=True)
        assert one["living"]["layout"] == "one"
        call("card_layout", layout="four")
        archive = call("state", request=lock["request"], replyId="lock", full_spec=True)["living"]["history"]
        assert one["living"]["planMap"]["stories"][story]["wave"] == 1
        assert "wave" not in archive[0]["vision"]["mapView"]["stories"][story]
        assert archive[0]["receipt"] == one["receipt"] and "card" not in one
        assert quality in archive[0]["summary"] and "review history in the queue" in archive[0]["summary"]
        frame = status(run.store)["frames"][-1]
        plan = run.store.cursor().leadPlan
        mapped = align_turn.read(run.store, lock["request"], plan=plan, revision=frame["revision"])
        assert mapped["turn"]["locked"] and mapped["mapView"]["stories"][story]["wave"] == 1
        assert align_turn.read(run.store, turn["request"], plan=plan)["mapView"] == view
        before = run.store.records()
        url = status_page.links(product)["statusPage"]
        browser = Path(frontdoor.__file__).with_name("kit") / "browser.cjs"
        subprocess.run(["node", "-e", """
const assert = require("node:assert/strict");
require(process.argv[1])(process.argv[2], async ({page, errors}) => {
  page.setDefaultTimeout(5000);
  await page.locator("#timeline > summary").click();
  const live = await page.request.get(process.argv[2]+"state.json").then(r=>r.json());
  const slider = page.locator("#timeline input");
  const verify = async () => {
    const frame = live.frames[Number(await slider.inputValue())];
    const ids = live.stories[frame.revision].map(s=>s.id).sort();
    assert.deepEqual(await page.locator("#map [data-arc]").evaluateAll(rows=>rows.map(p=>p.dataset.arc).sort()),ids);
    assert.equal(await page.locator("#wavePlan li").count(),live.planWork[frame.plan]?.length || 0);
    const inputs = 'form,input:not([type=range],[type=search]),textarea,[contenteditable=true]';
    assert.equal(await page.locator(inputs).count(),0);
    const actions = page.getByRole('button',{name:/^(answer|send|submit|reply|approve|accept|reject)\\b/i});
    assert.equal(await actions.count(),0);
    const view = live.views[frame.view];
    if (view) {
      const scope = await page.locator("#scope").textContent();
      for (const text of [...view.scope,...view.changes,...view.settled]) assert.ok(scope.includes(text));
    }
  };
  await verify();
  await page.locator('[data-map=skeleton]').press("Enter");
  const outline = process.argv[3].split("\\n").slice(1).map(line=>
    line.split(/(?:├|└)─ /).at(-1).split("  (")[0]);
  const labels = await page.locator(".area b,.limb b,.leaf b").allTextContents();
  assert.deepEqual(labels,outline);
  let gap = false, settled = false, idea = false;
  await page.setViewportSize({width:430,height:960});
  for (const step of await page.locator("#timeline [data-step]").all()) {
    await step.press("Enter");
    await verify();
    const jump = async kind=>{
      await page.locator('[data-sk="depth:1"]').press("Enter");
      const button = page.locator('[data-sk="jump:'+kind+'"]');
      await button.press("Enter");
      assert.equal(await page.locator(".limb[aria-expanded=true]").count(),1);
      return page.locator("#map :focus");
    };
    if (!gap && await page.locator('[data-sk="jump:you"]').count()) {
      const target = await jump("you");
      assert.ok(await target.locator(".gap").isVisible());
      assert.equal(await target.getAttribute("data-id"),"lead");
      assert.ok(await page.locator('[data-kind=tile]').count());
      gap = true;
    }
    if (!settled && await page.locator('#map s').filter({hasText:"Find a shift"}).count()) {
      assert.ok(gap);
      assert.equal(await page.locator('[data-sk="jump:you"]').count(),0);
      await page.locator('[data-sk="depth:2"]').press("Enter");
      assert.equal(await page.locator('#map .gap').count(),0);
      assert.equal(await page.locator('#map [data-id=queue]').count(),0);
      assert.ok(await page.locator('#map').evaluate(el=>el.scrollWidth<=el.clientWidth));
      settled = true;
    }
    if (!idea && await page.locator('[data-sk="jump:ideas"]').count()) {
      assert.equal(await page.locator('.gap').count(),0);
      const target = await jump("ideas");
      assert.equal(await target.getAttribute("data-kind"),"idea");
      await jump("ideas");
      assert.equal(await target.getAttribute("data-kind"),"what-if");
      idea = true;
    }
  }
  assert.ok(gap && settled && idea);
  for (const width of [390,430,1440]) {
    await page.setViewportSize({width,height:960});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  assert.deepEqual(errors, []);
}).catch(error => {console.error(error); process.exitCode=1;});
""", str(browser), url, one["living"]["outline"]], check=True, timeout=90)
        assert run.store.records() == before
    finally:
        run.close()


@pytest.mark.fast
def test_fresh_lead_revises_priorities_and_exposes_indirect_access_in_chat(tmp_path):
    """Already declared access hides silent loss before B and after a priority-only edit."""
    from seldon.lead2.store import SpecStore
    from seldon.shared import owner_cards
    from seldon.shared.owner_card_views import compact, describe, offer
    from seldon.shared.providers import render_question

    request = "Make Preview a must. Confirm the review date."
    outstanding = "The review date still needs confirmation from the team."
    corrections = []
    printer = dict(id="printer", need="Print on the office printer.", supplier="Office",
                   owner_line="Lend us the printer for five minutes.", stand_in="Render a PDF.", deferred=False)

    def provider(question):
        kind, facts = question["kind"], question["facts"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else understanding(dict(
                reason="Publish entries", product_name="Publisher", size="big", size_reason="Multiple stages"))
        elif kind == "LEAD2-STACK":
            answer = dict(reason="Use local storage")
        elif "Rejected draft addresses" in facts:
            corrections.append(render_question(question)[0])
            answer = dict(changes=[dict(field="access", id="", value=printer)], correction_note="")
        elif kind == "REVIEW":
            answer = dict(reason="Check the plan", findings="Check all published entries.")
        elif "B condition" in facts:
            assert request == facts["B condition"]
            preview = facts["Proposed build order"][-1]["stories"][0]
            answer = dict(reason="Prioritize preview", story_edits=[
                dict(ref=preview, priority="must", defer=outstanding)])
        else:
            names = ["Draft", "Print", "Export", "Preview"]
            answer = dict(reason="Prepare a draft and proofs",
                          story=[dict(ref=name, story=name, core_job=False, core_job_why="A convenience.",
                                      nice=True, nice_why="Optional for launch.") for name in names],
                          build_order=[dict(outcome="Wave 4 — Preview", stories=["Preview"], after=["Export"]),
                                       dict(outcome="Wave 1: Draft version 2", stories=["Draft"]),
                                       dict(outcome="Wave 3 · Export", stories=["Export"], after=["Print"]),
                                       dict(outcome="Wave 2. Print", stories=["Print"],
                                            access=["$printer", "printer"], after=["Draft"])])
        return json.dumps(answer)

    def reply(option):
        ref = run.store.cursor().decision
        run.user = lambda _: dict(request=ref, replyId=ref, selections=[dict(groupId="round", optionId=option)])

    def card():
        ref = run.store.cursor().decision
        return offer(run.store, "publisher", ref, run.store.read(ref))

    def say(words):
        ref = run.store.cursor().decision
        owner_cards.submit(run.store, ref, words, ref, None, None, ValueError)
        run.user = lambda item: owner_cards.deliver(run.store, item)
        return run.step()

    with closing(Run(tmp_path / "product", tmp_path / "workers", "Prepare entries.", {}, provider, None)) as run:
        assert run.step() == "A"
        approve_alignment(run, reply)
        assert run.step() == run.step() == "L2-STACK"
        reply("approve")
        assert run.step() == "L2-SPEC" and run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        initial = card()
        correction, = corrections
        assert "Wave 2" in correction and "printer" in correction and "answer.access" in correction
        assert '"value": null' not in correction
        assert "printer: Print on the office printer." in initial["proposal"]
        for n, title in enumerate(["Draft version 2", "Print", "Export", "Preview"], 1):
            assert f"Wave {n} · {title} ·" in initial["overview"]
        export = re.search(r"Export · nice · (\d+)M", describe(compact(initial)))[1]
        assert say(f"5B + {export}S") == "B"
        assert say(request) == "L2-SPEC" and run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        revised = card()
        assert len(corrections) == 1
        assert "printer: Print on the office printer." in revised["proposal"]
        assert [line.strip() for line in revised["proposal"].splitlines()
                if "External checks" in line] == ["External checks · printer"]
        text = describe(compact(revised))
        assert outstanding in text and "Preview · must" in text
        result = revised["approval"]["notes"]["rows"][0]["result"]
        assert "Preview is now a must" in result and "part 4" in result and outstanding in result
        assert len(revised["notices"]) == 2
        assert all(dependency in text for dependency in revised["notices"])
        [access] = initial["approval"]["access"]
        assert access["summary"] in text and access["text"] not in text
        assert access["summary"] == printer["owner_line"] and printer["need"] in access["text"]
        assert "5B +" in text
        for title, letter in (("Print", "M"), ("Draft", "S")):
            code = re.search(rf"{title} · nice · (\d+)M", text)[1] + letter
            assert say("5B + " + code) == "B"
            assert not run.store.cursor().B
        assert "6A Approve" in describe(compact(card()))
        assert say("6A") == "L2-READY"
        spec = SpecStore(run.store)
        graph = spec.snapshot(spec.pins()["B"]).graph
        assert {r["story"]: r["priority"] for r in graph.nodes.values() if r["kind"] == "story"} == {
            "Preview": "must", "Print": "must", "Draft": "should", "Export": "should"}


@pytest.mark.fast
def test_fresh_lead_reviewer_returns_evidence(tmp_path):
    """A scripted in-process walk misses an unprepared directory in the native review process."""
    from seldon.shared import providers
    from seldon.lead2.build import build_brief
    from seldon.shared.schema import TEXT, obj

    native = tmp_path / "review.py"
    native.write_text("""
import json, os, sys
from pathlib import Path
report = Path(os.environ["SELDON_EVIDENCE_DIR"]) / "inspection.txt"
report.write_text(Path("question.json").read_text())
print(json.dumps(dict(type="assistant.message", data=dict(content=json.dumps(dict(file=str(report)))))))
""")
    setup = dict(providers=providers.roles("copilot"), copilotCommand=[sys.executable, str(native)])
    provider = providers.Provider(tmp_path / "calls", setup)
    for label in ("first review", "second opinion"):
        question = build_brief.question("REVIEW", obj(file=TEXT), label)
        answer, _ = provider.invoke(question, lambda _: None)
        report = Path(json.loads(answer)["file"])
        assert json.loads(report.read_text())["prompt"] == label
        if label == "first review":
            first = report
    assert json.loads(first.read_text())["prompt"] == "first review"


@pytest.mark.fast
@pytest.mark.parametrize("case", ["qa-now", "ready", "same-duty", "missing-recovery", "rig-and-sheet", "compacted"])
def test_fresh_lead_held_scale_and_audit(tmp_path, monkeypatch, case):
    """A met-only build misses an unfinished audit turning into an owner task or hiding a real duty."""
    from shared.stock_journey import audit_journey

    audit_journey(tmp_path, monkeypatch, case)
    if case == "compacted":
        # A small run hides a pause reply that echoes the entire walk and its open decision.
        import asyncio
        from seldon.shared import frontdoor

        app = frontdoor.server()
        args = {"run": str(tmp_path / "counter")}
        reply = asyncio.run(app.call_tool("pause", args))
        size = len(reply.model_dump_json(by_alias=True, exclude_none=True).encode())
        assert not reply.is_error and size < 2000
        receipt = reply.structured_content or json.loads(reply.content[0].text)
        full = asyncio.run(app.call_tool("state", dict(args, full_spec=True)))
        detail = full.structured_content or json.loads(full.content[0].text)
        assert detail["releaseNotes"]["checksRun"] == 342 and detail["waitingFor"]["gate"] == "C"
        assert receipt["status"] == "PAUSED" and receipt["controller"] == "idle"
        assert receipt["next"] == detail["next"] and receipt["statusPage"] == detail["statusPage"]


@pytest.mark.fast
def test_fresh_lead_stock_delivery(tmp_path, monkeypatch):
    """QA must reuse approved scope and walk the chosen build after partial work and a faulty CLI.

    A mixed note must distinguish retained terms from proposals. New edits alone missed false failures.
    """
    from shared.stock_journey import journey
    from seldon.lead2.store import SpecStore

    journey(tmp_path, monkeypatch)

    # Earlier rounds never reused a walk handle or supplied the same citations for two new checks.
    citations = "af01234:notes/a.md; bf43210:notes/b.md"
    def refine(q):
        facts = q["facts"]
        assert "Rejected draft addresses" not in facts, q["prompt"]
        handles = facts["Spec ID by displayed handle"]
        walk = next(k for k in handles if k.startswith("w"))
        # IDs are random. The displayed draft may list its own new promise first.
        promise = next(k for k in handles if k.startswith("v") and handles[k] in original.graph.nodes)
        packing = facts["Proposed build order"][-1]["stories"][0]
        weight = dict(ref=walk, action="Pack", result="Weight after calibration", not_met_if="Uncalibrated")
        revised = dict(ref=promise, action="Check quantity", result="Count before packing", not_met_if="Missing")
        reply = json.dumps(dict(reason="Retain counts until calibration",
            check=[dict(ref=citations, action=action, expected="Count unchanged") for action in ("Weigh", "Repack")]
                  + [dict(ref="counter", action=action, expected="Retained") for action in ("Seal", "Seal", "Read")],
            promise=[weight, dict(weight, ref="$" + walk), revised, dict(revised, ref=handles[promise])],
            walk=[dict(ref=walk, scenario="Check the scale", interruption="Resume")],
            story_edits=[dict(ref=packing, acceptance=[walk])]))
        return reply[:-2] + "}" + reply[-2:]  # An extra brace before the closing array.

    with closing(Run.reopen(tmp_path / "stock", refine, None)) as run:
        spec = SpecStore(run.store)
        original = spec.snapshot()
        run.step()
        offer = _align3_offer(run)
        assert offer["gate"] == "scope" and spec.snapshot() == original
        graph = spec.snapshot(offer["subject"]["lead2_revision"]).graph
        checks = [n["action"] for n in graph.nodes.values() if n["kind"] == "check" and n.get("evidence") == citations]
        assert sorted(checks) == ["Repack", "Weigh"]
        assert sorted(n["action"] for n in graph.nodes.values() if n.get("expected") == "Retained") == ["Read", "Seal"]
        weight, = [k for k, n in graph.nodes.items() if n.get("result") == "Weight after calibration"]
        assert weight not in original.graph.nodes
        assert any(b == weight and graph.nodes[a]["kind"] == "story" for a, b in graph.links)
        for field, value, kind in (("result", "Count before packing", "promise"),
                                   ("scenario", "Check the scale", "walk")):
            key, = [k for k, n in graph.nodes.items() if n.get(field) == value]
            assert original.graph.nodes[key]["kind"] == kind
        correction = "Link the weight to packing."
        assert _align3_reply(run, ("round", "revise"), words=correction) == "L2-SPEC"

    # A corrected format can still leave an unusable edit. A successful repair never tests
    # restart while an offer is outstanding, or whether skip actually returns to the same release.
    import asyncio
    from dataclasses import replace
    from seldon.shared import frontdoor

    project = tmp_path / "stock"
    app = frontdoor.server(lambda: {})

    def call(tool, **kwargs):
        result = asyncio.run(app.call_tool(tool, dict(run=str(project), **kwargs)))
        assert not result.is_error, result
        return result.structured_content

    class Stuck:
        calls = 0

        def invoke(self, q, started):
            self.calls += 1
            assert self.calls <= 6, "Planner continued without an owner decision"
            receipt = tmp_path / f"draft-{self.calls}"
            receipt.mkdir()
            (receipt / "result.json").write_text(json.dumps(
                dict(seconds=4, freshPlusOutputTokens=250, cleanupVerified=True)))
            started(receipt)
            if "Draft links" in q["facts"]:
                assert "missing-weight" in q["prompt"]
                return json.dumps(dict(changes=[], correction_note="")), None
            story = q["facts"]["Proposed build order"][-1]["stories"][0]
            link = dict(source=story, targets=["missing-weight"])
            return json.dumps(dict(reason="Link weight", link=[link])), None

    stuck = Stuck()
    def drive():
        with closing(Run.reopen(project, stuck, lambda item: frontdoor.delivery(project, item))) as run:
            end = run.run()
            assert not end.failure, end.failure
            assert SpecStore(run.store).snapshot() == original
        return call("state")["card"]

    card = drive()
    assert card["gate"] == "Repeated work"
    message = " ".join(card["notices"])
    assert "missing-weight" not in message
    assert "missing-weight" in call("state", full_spec=True)["card"]["proposal"]
    from seldon.shared.owner_card_views import compact, describe

    assert correction in message and correction in describe(compact(card))
    assert drive()["request"] == card["request"] and stuck.calls == 4

    # Replay the old controller's auto-reopen between displaying a card and receiving the click.
    with frontdoor.opened(project) as store, store.transaction():
        store.record("lead2_correction_reopened", {"request": card["request"]})
        store.cursor(replace(store.cursor(), decision=None))
    renewed = drive()
    assert renewed["request"] != card["request"] and stuck.calls == 5
    reply = dict(request=card["request"], replyId="late-skip",
                 selections=[dict(groupId="round", optionId="skip")])
    saved = call("answer", **reply)
    assert saved["status"] == "submitted" and saved["request"] == renewed["request"]
    assert drive()["gate"] == "C" and stuck.calls == 5
    recorded = call("answer", **reply)
    assert recorded["status"] == "recorded" and recorded["id"] == saved["id"]
    stale = call("answer", request=card["request"], replyId="too-late", words="1A")
    assert stale["status"] == "stale" and "moved on" in stale["message"]
    assert call("state")["card"]["gate"] == "C"


@pytest.mark.fast
@pytest.mark.parametrize("case", ["baseline", "one", "combined", "three", "conflict", "death", "cycle", "unknown",
                                  "off", "loss", "correct", "reject", "late", "missing", "contract",
                                  "helper", "repairs", "stalled"])
def test_fresh_lead_concurrent_build(tmp_path, monkeypatch, case):
    """Serial journeys miss sibling loss, conflicting edits and unsafe splits before integrated QA."""
    from shared.concurrent_journey import journey

    journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["contract", "steer", "exception"])
def test_fresh_lead_contract_crossing(tmp_path, monkeypatch, case):
    """Distinct-time checks miss a dropped ID. Require a reviewed collision before the ordering-only successor."""
    from shared.crossing_journey import journey

    journey(tmp_path, monkeypatch, case == "steer", before_digest=case == "exception")


@pytest.mark.fast
@pytest.mark.parametrize("fault", ["ignored", "wrong-file"])
def test_fresh_lead_ignored_crossing(tmp_path, monkeypatch, fault):
    """A control-only crossing can exit zero on data loss. Exercise W3 independently of the builder script."""
    from shared.crossing_journey import journey

    journey(tmp_path, monkeypatch, False, fault)


@pytest.mark.fast
@pytest.mark.parametrize("message,restart", [
    ("Request exceeds the model's prompt budget after reserving output", True),
    ("Context length exceeded", True),
    ("connection reset", False),
    ("service temporarily unavailable", False),
], ids=["budget", "context", "reset", "unavailable"])
def test_fresh_lead_reopens_large_work(tmp_path, message, restart):
    """A budget refusal alone misses discarding a valid builder session on early transport errors."""
    from shared.work_context_journey import journey

    journey(tmp_path, message, restart)


@pytest.mark.fast
@pytest.mark.parametrize("concurrent", [False, True])
def test_fresh_lead_owner_hold_survives_restart(tmp_path, monkeypatch, concurrent):
    """The planner once acknowledged the hold but left the trial and its walk active."""
    import asyncio

    from shared.w3_fixture import Walker
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    product = tmp_path / "journal"
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    server = frontdoor.server()
    monkeypatch.setenv("SELDON_CONCURRENT", "2" if concurrent else "0")
    jobs = ["Save counts", "Try reminders", "Print badges", "Compare months"]
    updates = "Hold the trial, drop badges, leave month comparisons out of this release."
    release = "Go ahead with the reminder trial now."
    builds, walks = [], []
    resume = {}

    def note(text):
        response = asyncio.run(server.call_tool("note", dict(run=str(product), words=text)))
        assert response.structured_content["saved"]

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        if kind == "LEAD2-ALIGN":
            result = expansion() if expanding(q) else understanding(dict(
                reason="Track counts", product_name="Journal", size="small", size_reason="One view"))
        elif kind == "REVIEW":
            result = dict(reason="Reviewed", findings="Ready")
        elif kind == "LEAD2-SPEC" and not builds:
            result = dict(reason="Journal", story=[dict(ref="log", story="Keep a journal",
                          core_job=True, core_job_why="Main task", nice=False, nice_why="")],
                          promise=[], walk=[], link=[])
            result["story"].append(dict(ref="trial", story="Reminder trial", core_job=False,
                                        core_job_why="Optional experiment", nice=True, nice_why="Optional"))
            for i, name in enumerate(jobs):
                p, w = f"job{i}", f"walk{i}"
                result["promise"].append(dict(ref=p, action="Open journal", result=name, not_met_if="Absent"))
                result["walk"].append(dict(ref=w, scenario=name, interruption="Reopen"))
                owner = "trial" if i == 1 else "log"
                result["link"].extend([dict(source=owner, targets=[p]), dict(source=p, targets=[w])])
            # The count is also checked by the trial. Holding the trial must keep this walk.
            result["link"].append(dict(source="job1", targets=["walk0"]))
            if concurrent:
                result["beads"] = [
                    dict(id="counts", outcomes=["log", "trial", "job0", "job1", "job2"],
                         area="", after=[]),
                    dict(id="months", outcomes=["job3"], area="", after=["counts"])]
        elif "Rejected draft addresses" in facts:
            assert "owner request ID" in q["prompt"] and not resume.get("corrected")
            address, = facts["Rejected draft addresses"]["story_edits"]
            result = dict(changes=[dict(field="story_edits", id=address, value=resume.copy())],
                          correction_note="")
            resume["corrected"] = True
        elif kind == "LEAD2-SPEC":
            handles = {json.loads(body)["result"]: ref for ref, body in
                       re.findall(r"^\[(v[^\]]+)\] (.+)$", facts["Current proposal"], re.M)}
            messages = {v: k for k, v in facts["Owner notes"].items()}
            if release in messages:
                edits = [dict(request=messages[release], ref=handles[jobs[1]], timing="resume")]
            elif len(messages) == 1:
                return json.dumps(dict(reason="Two trials", which_promise=[handles[jobs[i]] for i in (1, 3)]))
            else:
                assert jobs[1] in messages
                edits = [dict(request=messages[updates], ref=handles[jobs[i]], **change) for i, change in
                         enumerate((dict(timing="hold"), dict(remove=True), dict(timing="later")), 1)]
            result = dict(reason="Apply the note", story_edits=edits)
            if release in messages:
                resume.update(edits[0])
                edits[0]["request"] = "missing"
        elif kind == "WORK":
            if concurrent:
                assert facts["Mission"]["bead"] == "counts"
            tests = str(facts["Test these yourself before you return done"])
            assert jobs[0] in tests
            if not builds:
                # A note during WORK must reach planning before another build or walk starts.
                note(updates)
            else:
                assert jobs[2] not in tests and jobs[3] not in tests
                assert (jobs[1] in tests) == (len(builds) > 1)
                assert ("Reminder trial" in facts["Remaining outcomes"].values()) == (len(builds) > 1)
            builds.append(set(facts["Remaining outcomes"]))
            cwd = Path(q["execution"]["cwd"])
            (cwd / "journal.txt").write_text("15")
            (cwd / "TRY.md").write_text("Read journal.txt")
            result = dict(outcome="done", summary="Save count", acknowledged=True,
                          outcomes=met(facts, "Read journal.txt") if len(builds) == 2 else [])
            if concurrent:
                (cwd / "check.py").write_text("assert open('journal.txt').read() == '15'")
                result["check_file"] = "check.py"
        elif kind == "LEAD2-W3":
            walker = Walker(q)
            walks.append({step["promise"] for step in walker.steps.values()})
            note(release)
            result = walker.save()
        else:
            raise AssertionError(kind)
        return json.dumps(result)

    with closing(Run(product, tmp_path / "work", "Keep a journal", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        approve = ("round", "approve")
        assert _align3_reply(run, approve) == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_reply(run, approve) == "L2-READY"
        spec = SpecStore(run.store)
        before = spec.snapshot()
        ids = {node["result"]: k for k, node in before.graph.nodes.items() if node["kind"] == "promise"}
        count, trial, badge, month = (ids[name] for name in jobs)
        run.step()
        assert trial in builds[0]
        run.step()
        choice, = _align3_offer(run)["ask"]["groups"]
        assert {o["label"] for o in choice["options"]} == {jobs[1], jobs[3]}
        _align3_reply(run, ("round", trial))
        run.step()
        card = _align3_offer(run)
        assert card["gate"] == "scope" and len(builds) == 1 and not walks and spec.snapshot() == before
        assert "On hold, waiting for your go-ahead" in card["ask"]["proposal"]
        assert "Not in this release" in card["ask"]["proposal"]
        _align3_reply(run, approve)
    with closing(Run.reopen(product, provider, None)) as run:
        graph = SpecStore(run.store).snapshot().graph
        assert badge not in graph.nodes
        assert graph.nodes[trial]["timing"] == "hold" and graph.nodes[month]["timing"] == "later"
        for _ in range(8):
            run.step()
            if walks:
                break
        assert walks == [{count}]
        assert count in builds[1] and not builds[1].intersection({trial, badge, month})
        for _ in range(4):
            run.step()
            if run.store.cursor().decision:
                break
        assert "Back in active delivery" in _align3_offer(run)["ask"]["proposal"]
        _align3_reply(run, approve)
        run.step()
        assert resume["corrected"] and trial in builds[-1] and not builds[-1].intersection({badge, month})


@pytest.mark.fast
@pytest.mark.parametrize("legacy", [False, True])
def test_fresh_lead_reviews_owner_words_until_success(tmp_path, monkeypatch, legacy):
    """SPEC reading a note, an unresolved review and a rejected edit used to lose owner intent."""
    import asyncio

    from seldon.shared import frontdoor
    from seldon.shared.providers import render_question

    product = tmp_path / "journal"
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    app = frontdoor.server()
    messages = [f"Keep entry {n} exactly as entered — including  spaces." for n in range(20)]
    extra = "Paper copies can wait for later."
    later = "Keep the archive offline. " + extra
    reviews, corrected = [], []
    title = "Read saved entries"
    correction = "Let me download a copy of my journal."
    download, saved = "Download my journal", "A local copy contains every entry"

    def note(words):
        response = asyncio.run(app.call_tool("note", dict(run=str(product), words=words)))
        assert response.structured_content["saved"]

    def provider(q):
        kind, facts = q["kind"], q["facts"]
        notes = facts.get("Owner notes", {})
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else _align3_understanding()
        elif "B condition" in facts:
            assert facts["B condition"] == correction
            rows = [dict(ref="copy", story=download, acceptance=["$file"], priority="should",
                         decision="Include the original spacing"),
                    dict(ref="file", action="Download", result=saved)]
            if not legacy:
                old, = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
                rows.append(dict(ref=old, remove=True))
            answer = dict(reason="Allow downloads", story_edits=rows[::-1] if legacy else rows,
                          scope_changes=[dict(sentence=correction, refs=["$file", "copy"])])
            from seldon.lead2.planning.planner_check import check

            invalid = dict(answer, story_edits=[*rows[:2], dict(ref="absent", priority="nice")])
            issue, = check(invalid, q)
            assert issue.partition(":")[0] == "answer.story_edits[2]" and "absent" in issue
        elif kind == "LEAD2-SPEC":
            assert list(notes.values()) == ([later] if reviews else messages)
            answer = dict(reason="One journal", later_ideas=[extra] if reviews else [])
            if not reviews:
                answer.update(story=[dict(ref="log", story=title, core_job=True,
                                          core_job_why="Essential", nice=False, nice_why="")],
                              promise=[dict(ref="keep", action="Reopen", result="Text saved",
                                            not_met_if="Missing")],
                              link=[dict(source="log", targets=["keep"])])
        else:
            assert kind == "REVIEW"
            if saved in facts.get("Current proposal", ""):
                proposal = facts["Current proposal"].splitlines()
                story, promise = [next(line[1:].split("]")[0] for line in proposal if text in line)
                                  for text in (download, saved)]
                assert correction in str(facts["Earlier replies"])
                return json.dumps(dict(reason="Cover the download", findings="Include a check",
                    story_edits=[dict(ref=story, acceptance=[promise],
                                      decision="Include downloads at launch")],
                    build_order=[dict(outcome="Journal",
                                      stories=[story, *facts["Proposed build order"][0]["stories"]])],
                    check=[dict(ref="all", action="Download", expected=saved)],
                    link=[dict(source=promise, targets=["all"])],
                    scope_changes=[dict(sentence=correction, refs=[story, promise])]))
            expected = [later] if corrected else [] if legacy else messages
            assert list(notes.values()) == expected
            assert all(text in render_question(q)[0] for text in expected)
            if addresses := facts.get("Rejected draft addresses"):
                assert len(reviews) == 2 and not corrected
                corrected.append(True)
                # Apply the offered repair address. A field-only error used to delete the first, valid edit.
                example = next(json.loads(line[line.index("{"):]) for line in
                               q["renderContext"]["coaching"].splitlines() if '{"changes":' in line)
                answer = dict(changes=example["changes"], correction_note="")
            else:
                reviews.append(list(notes))
                story, = facts["Proposed build order"][0]["stories"]
                promise, = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
                answer = dict(reason="Checked the notes", findings="Reviewed")
                if len(reviews) == 1:
                    answer.update(unresolved_issue="Check spacing on reopen", finding_id="spacing",
                                  story_edits=[dict(ref=story, story=title, decision=title),
                                               dict(ref=promise, wave=1, result="Keep all characters")])
                elif len(reviews) == 2:
                    assert "Keep all characters" in facts["Current proposal"]
                    answer.update(verified=["spacing"], story_edits=[
                        dict(ref=story, decision="Preserve spacing"), dict(ref=promise, wave=2)])
                    note(later)
                else:
                    assert title in facts["Current proposal"] and "Preserve spacing" in facts["Current proposal"]
        return json.dumps(answer)

    with closing(Run(product, tmp_path / "work", "Save my journal", {}, provider, None)) as run:
        _align3_enter_expand(run)
        _align3_reply(run, ("round", "review"))
        assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
        for message in messages:
            note(message)
        assert run.step() == "L2-REVIEW"
        if legacy:
            # Older reviewers received only unread notes. SPEC had already applied these.
            from seldon.lead2.common import inbox

            modern = inbox.unreviewed
            monkeypatch.setattr(inbox, "unreviewed", inbox.unread)
        assert run.step() == "L2-REVIEW"
    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "B"
        if legacy:
            monkeypatch.setattr(inbox, "unreviewed", modern)
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_offer(run)["gate"] == "B"
        assert "Preserve spacing" in _align3_offer(run)["ask"]["proposal"]
        first = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
        assert first.count(extra) == 1
        assert corrected and reviews[0] == reviews[1] and len(reviews[2]) == 1

        from seldon.lead2.store import SpecStore

        spec = SpecStore(run.store)
        before = spec.snapshot()
        assert _align3_reply(run, words=correction) == "L2-SPEC"
        assert run.step() == "L2-REVIEW"
        assert "B" not in spec.pins() and spec.snapshot().revision > before.revision
        proposed = spec.snapshot().graph
        story, = [k for k, node in proposed.nodes.items() if download in node.get("story", "")]
        assert "Include the original spacing" in proposed.nodes[story]["story"]
        promise, = [k for k, node in proposed.nodes.items() if node.get("result") == saved]
        assert proposed.nodes[story]["priority"] == "should" and (story, promise) in proposed.links
        origins = proposed.follow(promise, upstream=True)
        assert correction in {proposed.nodes[key].get("words") for key in origins}
        assert run.step() == "B"
        run.step()
        plan = _align3_offer(run)
        assert plan["gate"] == "B" and "B" not in spec.pins()
        from seldon.shared import frontdoor
        summary = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
        assert correction in summary and summary.count(extra) == 1
        delivery = run.store.read(plan["subject"]["plan"])
        assert delivery["later_ideas"] == [extra] and extra not in str(delivery["build_order"])
        assert extra not in str([n for n in proposed.nodes.values() if n["kind"] in {"story", "promise"}])
        assert "Include downloads at launch" in str(plan["ask"]["changes"])
        graph = spec.snapshot().graph
        assert any(graph.nodes[k].get("expected") == saved for k in graph.follow(promise))
        if not legacy:
            from seldon.shared import owner_cards

            text = "Include the dates in the download."
            ref = run.store.cursor().decision
            owner_cards.submit(run.store, ref, None, ref, [
                dict(groupId="round", optionId="revise", text=text)], None, ValueError)
            run.user = lambda item: owner_cards.deliver(run.store, item)
            assert run.step() == "L2-SPEC"
            change = run.store.read(run.store.cursor().requestedChange)
            assert run.store.read(change["userWords"])["words"] == text
            assert "B" not in spec.pins()
