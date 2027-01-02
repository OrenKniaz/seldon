"""C9/C14/C15: thin acceptance through actual worker processes, Git and final reviews."""

import json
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


from shared.align_fixture import approve_alignment, expanding, expansion, understanding, met, project_records, last_words, roles as plan_roles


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
    secret.write_text("private-token-739")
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
    chosen = project / "examples"
    chosen.mkdir()
    (chosen / "sample.csv").write_text("count,shift")
    (project / ".gitignore").write_text("*.cache\nexamples/\n")
    (project / "draft.cache").write_text("ignored")
    (project / "draft.md").write_text("selected")
    handoff = dict(dream="Keep the shift board count and export it at closing.", quotes=quotes,
                   sources=[dict(path=str(missing)), dict(path=str(secret)),
                            dict(path=str(example), why="Previous form"),
                            dict(path=str(guide), why="Two\ndestinations", url=address),
                            dict(url=address.replace("://", "://guest:sample@")), dict(path=str(project)),
                            dict(path=str(chosen), why="Export sample")])
    server = frontdoor.server(lambda: {})
    monkeypatch.setattr(frontdoor, "spawn", frontdoor.state)
    args = dict(folder=str(project), existing=True, handoff=handoff)
    started = asyncio.run(server.call_tool("start", args))
    assert not started.is_error, started
    notices = (started.structured_content or json.loads(started.content[0].text))["sourceNotices"]
    for file in (missing, secret, media):
        assert any(file.name in line for line in notices) and file.name in started.content[0].text
    assert "sample@" not in str(started) and "private-token-739" not in str(started)
    form.unlink()
    guide.write_text("New destinations")

    def planner(question):
        facts = project_records(question)
        prompt = render_question(question)[0]
        assert facts["Macro dream"] == handoff["dream"]
        assert all(quote in str(facts["conversation"]) for quote in quotes)
        root = Path(question["execution"]["inspectProject"])
        for name in ("src/auth/login.py", "tokens.css"):
            assert (root / name).read_text() == name
        assert any(item.get("why") == "Export sample" and "path" in item for item in facts["Sources"]), (
            "The folder explicitly chosen in chat never reached the planner")
        old, choices, code, sample = [row for row in facts["Sources"] if "path" in row]
        address_only, = [row for row in facts["Sources"] if "url" in row and "path" not in row]
        assert address_only["url"] == address and address_only["status"] and not address_only["why"]
        assert "sample@" not in prompt and address in str(facts["Sources"])
        assert "private-token-739" not in prompt and not list(root.rglob(secret.name))
        large, = [row for row in facts["Sources"] if row.get("originalPath") == str(media)]
        assert large["bytes"] == media.stat().st_size and large["status"] and "path" not in large
        folder = Path(old["path"])
        assert folder.is_relative_to(root)
        path = folder / "props/keys-and-props.md"
        assert (folder / "inside" / path.name).read_bytes() == path.read_bytes()
        assert {f.name for f in folder.rglob("*") if f.is_file()} == {path.name}
        repo = Path(code["path"])
        assert (repo / "board.cjs").is_file() and (repo / "draft.md").is_file()
        assert not (repo / chosen.name).exists()
        assert (Path(sample["path"]) / "sample.csv").read_text() == "count,shift"
        assert not (repo / "draft.cache").exists() and not (repo / ".git").exists()
        assert choices["why"].splitlines() == [" ".join(handoff["sources"][3]["why"].splitlines())]
        assert all(item["why"] == " ".join((source.get("why") or "").split()) and Path(item["path"]).is_relative_to(root)
                   for item, source in zip((old, choices, code, sample), (handoff["sources"][i] for i in (2, 3, 5, 6))))
        assert path.read_text() not in prompt
        fields = json.loads(path.read_text())
        options = Path(choices["path"]).read_text().splitlines()
        assert choices["url"] == address and options[0] not in prompt
        if question["kind"] == "LEAD2-EXISTING-PROJECT":
            return json.dumps(dict(macro_paths=["PLAN.md"], working=["Board"], in_progress=[], decisions=[]))
        for line in last_words(facts).splitlines():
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
    assert "private-token-739" not in str(response)
    assert quotes[1].split(" = ")[1] in card["notices"]
    assert set(notices) <= set(card["notices"])
    assert ask["turn"]["owner"]["words"].splitlines() == quotes
    assert ask["turn"]["unlinked"] == 1 and "unlinked" not in card
    assert all(line not in card["outline"] for line in quotes)

    bare = tmp_path / "bare"
    asyncio.run(server.call_tool("start", dict(folder=str(bare), dream=quotes[0])))

    def single(question):
        assert last_words(project_records(question)) == quotes[0]
        assert not {"Sources", "Macro dream"}.intersection(project_records(question))
        return json.dumps(understanding(dict(reason=quotes[0], product_name="Board",
                                             size="small", size_reason="One count")))
    with closing(Run.reopen(bare, single, None)) as run:
        run.step()
    assert frontdoor.state(bare)["waitingFor"]


@pytest.mark.fast
@pytest.mark.parametrize("pages", [False, "edited", "private"])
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
@pytest.mark.parametrize(("with_access", "pages"), [
    (False, False), (True, False), ("shared", False), (False, "identity")])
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
    broken = "Link the export to the totals."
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
        kind, facts, execution = question["kind"], project_records(question), question["execution"]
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
            if "Draft links" in facts:
                assert "missing-total" in question["prompt"]
                return dict(changes=[], correction_note="")
            if "Release change" in facts:
                request = last_words(facts)
                if request == broken:
                    return dict(reason=broken, link=[dict(source="s1", targets=["missing-total"])])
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
            if not origin and ledger.is_file():
                # Reopening a failed board cannot prove recovery. Preserve the failure and its feature links.
                assert board == walked[-2]
                assert fix == "rounds" or all(s["phase"] == "recovery" for s in walker.steps.values())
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
        session = None
        expired = False
        check_before_offer = False
        pending_guide = None

        def invoke(self, question, _started):
            operation = question["kind"]
            session = question["execution"].get("session")
            if operation == "LEAD2-W3" and refine and len(builds) == 1:
                from seldon.shared.walk_activity import WalkStalled

                if not self.pending_guide:
                    self.pending_guide = answer(question)
                    raise WalkStalled(dict(walkStall=dict(limit="silence", reason="Lost final answer"),
                                           cleanupVerified=True), tmp_path, "board-tester")
                assert session == "board-tester", "The saved walk lost its tester before the final answer"
                return json.dumps(self.pending_guide), session
            if operation in {"LEAD2-ALIGN", "LEAD2-SPEC", "LEAD2-STACK"}:
                facts = question["facts"]
                if refine and extra == last_words(project_records(question)) and "Release change" in facts:
                    if not self.expired:
                        assert session == self.session and session
                        reply, = [r for r in facts["Since last turn"].values() if r.get("owner") == extra]
                        assert reply["approved"] is False and reply["effect"]
                        self.expired = True
                        raise ResumeUnavailable("Expired", False, True)
                    assert not session
                    rows = [r for _, r in facts["Saved conversation in order"]]
                    assert rows[-1]["owner"] == extra and not rows[-1]["approved"]
                    shown = dict(facts["Saved conversation in order"])[rows[-1]["card"]]
                    assert shown["card"] == "scope" and layout in str(shown["shown"])
                    assert layout in facts["Current plan"]["Current proposal"]
                    self.session = "replacement"
                else:
                    assert session == self.session
                    self.session = session or "first"
                return json.dumps(answer(question)), self.session
            if operation == "REVIEW":
                assert not session
                if extra in str(question["facts"].get("Raw owner replies")) and label_result in question["facts"]["Current proposal"]:
                    self.reviewed = True
                if "Exact instructions" in question["facts"]:
                    review = question["facts"]
                    advice = review["Planner direction"]
                    if self.check_before_offer:
                        assert frontdoor.state(product)["waitingFor"] is None
                        self.check_before_offer = False
                    directed = not review["Changes"] or offline in advice["reason"]
                    reason = advice["reason"] if directed else "Choose whether to change the export and count layout."
                    if not directed:
                        reason += " " + " ".join(row["sentence"] for row in advice["scope_changes"])
                    return json.dumps(dict(disposition="directed" if directed else "ask", findings=[],
                                           reason=reason, condition_promises=[])), None
            if question["kind"] == "WORK":
                if len(builds) == 1 and question["execution"]["session"]:
                    raise ResumeUnavailable("The previous writer's session expired", False, True)
                result = answer(question)
                result.setdefault("outcomes", met(project_records(question), "Read board.html"))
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
        if fix or item["gate"] == "Repeated work":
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
        # Only the owner journey needs a second edit to prove the changes accumulate.
        edits = list(polish) if origin == "ACCEPTED" else list(polish)[:1]
        for index, request in enumerate(edits):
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
        assert len(builds) == 1 + len(edits) and len(walked) == 1 + 2 * len(edits)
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
        assert "tryIt" in state["releaseNotes"], "The tester's answer after silence never reached the owner"
        assert state["releaseNotes"]["mainStoryProven"] and not state["releaseNotes"]["recommendAccept"]
        step, = state["releaseNotes"]["tryIt"]["steps"]
        assert step["action"] == provider.pending_guide["tryIt"]["steps"][0]["action"]
        assert first["ask"]["groups"][0]["default"] is None and state["outcome"] is None
        assert any(row["id"] == "w3:label" and row["fixable"] and not row["repair"]
                   for row in state["releaseNotes"]["items"])
    if not with_access:
        public("answer", request=address, replyId="change-note", selections=[
            dict(groupId="round", optionId="change", text=change if pages else amend)])
        assert drive().state == "L2-SPEC"
        proposed = frontdoor.state(product, full_spec=True)["waitingFor"]
        if not pages:
            ask = proposed["ask"]
            note, = ask["changes"]["Your notes since the last card"]
            assert note["title"] == amend and any(mixed in line for line in ask["notices"])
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
    if refine:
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
    else:
        address = frontdoor.state(product)["releaseApproval"]
    # Access journeys follow the grant into the changed build. Exercise discarding a
    # scoped draft and a stale approval on the ordinary and missing-identity paths.
    if not with_access:
        assert drive().state == "ACCEPTED"
        provider.check_before_offer = refine
        send(address, "keep-trial", words=change)
        assert drive().state == "L2-SPEC"
        discarded = frontdoor.state(str(product))["waitingFor"]["request"]
        if refine:
            send(discarded, "drop-export", option="revise", words=withdraw)
            assert drive().state == "L2-SPEC"
            reduced = frontdoor.state(product, full_spec=True)["waitingFor"]
            with closing(Run.reopen(product, None, None)) as run:
                graph = SpecStore(run.store).snapshot(reduced["subject"]["lead2_revision"]).graph
                assert changed_result not in {row.get("result") for row in graph.nodes.values()}
                assert layout in {row.get("result") for row in graph.nodes.values()}
            send(reduced["request"], "style-only", option="revise", words=next(iter(polish)))
            assert drive().state == "L2-SPEC"
            reduced = frontdoor.state(product, full_spec=True)["waitingFor"]
            assert layout in reduced["ask"]["proposal"] and changed_result not in reduced["ask"]["proposal"]
            # A failed refinement must still let the owner return to the accepted build.
            discarded = reduced["request"]
            send(discarded, "link-total", option="revise", words=broken)
            assert drive().state == "L2-SPEC"
            stuck = frontdoor.state(product)["waitingFor"]
            assert stuck["gate"] == "Repeated work" and broken in str(stuck["ask"])
            receipt = send(stuck["request"], "skip-edit", option="skip")["receipt"]
            assert receipt["status"] == "submitted", ("The owner could not skip the stalled edit", receipt)
        else:
            send(discarded, "keep-v1", option="keep")
        assert drive().state == "ACCEPTED"
        assert frontdoor.state(str(product))["releaseApproval"] == address

    send(address, "same-owner-reply", words=change)
    assert drive().state == "L2-SPEC"
    offer = frontdoor.state(str(product))["waitingFor"]
    full_offer = frontdoor.state(product, full_spec=True)["waitingFor"]
    assert offer["request"] == full_offer["request"] and offer["subject"] == full_offer["subject"]
    assert "projectPages" not in offer["ask"]
    if not with_access:
        assert send(address, "same-owner-reply", words=change)["replyReceipt"]
        assert send(discarded, "stale-choice", option="approve")["waitingFor"] == offer
        assert drive().state == "L2-SPEC"
    assert len(builds) == 1 and retained_result in full_offer["ask"]["proposal"]
    assert changed_result in full_offer["ask"]["proposal"]
    assert f"New link to {changed_result} · Wave 1" in str(full_offer["ask"]["changes"])
    with closing(Run.reopen(product, None, None)) as run:
        spec = SpecStore(run.store)
        assert spec.snapshot().revision == first["subject"]["lead2_revision"]
        assert run.store.cursor().candidate == first["subject"]["candidate"]
        assert len(spec.proposals()) == (5 if refine else 1 if with_access else 3)
    if refine:
        send(offer["request"], "add-label", option="revise", words=extra)
        assert drive().state == "L2-SPEC"
        offer = frontdoor.state(product, full_spec=True)["waitingFor"]
        assert provider.reviewed
        for result in (layout, changed_result, label_result):
            assert result in offer["ask"]["proposal"]
    if with_access:
        gitwork.git(product, "switch", "seldon/wave-1")
    send(offer["request"], "approve-change", option="approve", words=rule if refine else None)
    if refine:
        assert drive().state == "C"
        with closing(Run.reopen(product, None, None)) as run:
            assert any(node.get("action") == offline for node in SpecStore(run.store).snapshot().graph.nodes.values())
            assert not any(row["gate"] == "scope" and offline in row["ask"]["proposal"]
                           for _, _, row in run.store.records("decision_request"))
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
            "sys.stdin.read()\n"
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


RECORDED_WORK = json.loads(Path(__file__).with_name("recorded_work.json").read_bytes())["answer"]


@pytest.mark.fast
@pytest.mark.parametrize("name,events,expected", [
    ("claude", [dict(type="result", subtype="success", structured_output=RECORDED_WORK,
                     usage=dict(input_tokens=4, cache_creation_input_tokens=21,
                                cache_read_input_tokens=70, output_tokens=9))], (25, 70, 9, False)),
    ("copilot", [dict(type="assistant.message", data=dict(outputTokens=7, toolRequests=[{}])),
                 dict(type="tool.execution_complete", data=dict(toolTelemetry=dict(metrics=dict(context_current_tokens=81)))),
                 dict(type="assistant.message", data=dict(outputTokens=11, content=json.dumps(RECORDED_WORK))),
                 dict(type="session.usage_checkpoint", data=dict(promptCacheBreakState=[
                     dict(lastActiveModel="selected", models={"selected": dict(prompt_tokens=98, cache_read=72)})]))],
     (26, 72, 18, True)),
    ("copilot", [dict(type="tool.execution_complete", data=dict(toolTelemetry=dict(metrics=dict(context_current_tokens=81.2))))] * 2
                + [dict(type="assistant.message", data=dict(outputTokens=11, content=json.dumps(RECORDED_WORK)))],
     (81, 0, 11, True)),
])
def test_fresh_lead_provider_usage_reaches_status(tmp_path, name, events, expected):
    """Codex totals miss Claude cache writes and Copilot streams with only partial counters."""
    from seldon.lead2.build import build_brief
    from seldon.lead2.build.plain import WORK
    from seldon.lead2.pages.status_read import status
    from seldon.shared import inference, providers

    native = tmp_path / "native.py"
    native.write_text("print(" + repr("\n".join(map(json.dumps, events))) + ")", encoding="utf-8")
    setup = {"providers": providers.roles(name), name + "Command": [sys.executable, str(native)]}
    provider = providers.Provider(tmp_path / "calls", setup)
    with closing(Run(tmp_path / "product", tmp_path / "workers", "Build the tool.", setup, provider, None)) as run:
        question = build_brief.question("WORK", WORK, "Build the tool.")
        question["execution"]["cwd"] = str(run.project)
        _, answer = inference.call(run.store, provider, question, normalise=build_brief.normalise)
        assert answer["outcome"] == "done" and answer["summary"] == RECORDED_WORK["summary"]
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
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=REPLY))))
print(json.dumps(dict(type='turn.completed', usage=usage)))
""".replace("REPLY", repr(json.dumps(RECORDED_WORK))), encoding="utf-8")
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
            assert answer["outcome"] == "done" and answer["summary"] == RECORDED_WORK["summary"]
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
    lost_ticket = "Replace a lost ticket?"
    extra = "Show me the day the van breaks."
    by_phone = "Allow phone renewals"
    parts = [dict(id=f"desk{i}", label=f"Desk {i}", outcome=f"Process loan {i}") for i in range(12)]
    size = 145 if losses == 1 else 12
    tasks = [dict(ref=f"loan{i}", title=f"Loan {i:03}", story=f"Process loan {i:03}",
                  surface=parts[i % len(parts)]["id"]) for i in range(size)]
    remaining = []
    users = {"staff": "Librarian", "reader": "Borrower"}
    loans = [t["ref"] for t in tasks]
    shared = "Scan the library card"
    first = understanding(dict(reason="Manage loans", product_name="Loan desk", size="small",
        size_reason="Local log", person=[dict(ref=k, role=v) for k, v in users.items()], story=tasks,
        link=[dict(source="brief", targets=loans), dict(source="reader", targets=loans[:1]),
              dict(source="staff", targets=loans[1:])],
        placements=[dict(tile=key, stories=refs, feature="", scope="in", confidence="asked for",
                         decision="", why="Check borrowing rights.")
                    for key, refs in [("scan", loans[:2]), ("verify", loans[1:2])]]),
        mapped=dict(surfaces=parts, roles=[dict(id=k, label=v) for k, v in users.items()],
                    moments=[], links=[], gaps=[], outOfScope=[], tiles=[
                        dict(id="scan", role="staff", moment="normal", surface="desk0", label=shared),
                        dict(id="verify", role="staff", moment="normal", surface="desk1", label="Check balance")]))
    answers = []
    mode = "ready"

    def planner(question):
        facts, kind = project_records(question), question["kind"]
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else first
        elif kind == "LEAD2-SPEC":
            if "B condition" in facts:
                answers.append(last_words(facts))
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
                rows = [dict(feature=key, person=facts["People"][0]["id"], chapter="Close", say="Jo files the receipt.")
                        for key in remaining[-1]]
                if len(remaining) > 1:
                    rows[-1] = rows[0]
                return json.dumps(dict(answer=dict(reason="Closing time", moments=rows)))
            who, = [key for key, role in facts["People"].items() if role == users["staff"]]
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
                answer["gaps"].append(dict(answer["gaps"][1], id="lost", question=lost_ticket))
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
    features = [(t["title"], t["story"], users[k]) for t, k in zip(tasks, ("reader", "staff"))]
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
  await press('[data-sk="depth:3"]');
  const [features, shared] = JSON.parse(process.argv[5]);
  for (const [title, description, person] of features) {
    const leaf = page.locator('.leaf[data-kind=story]').filter({hasText:title});
    const people = await leaf.locator('.faces i').evaluateAll(rows=>rows.map(r=>r.ariaLabel));
    assert.deepEqual([(await leaf.innerText()).includes(description),people], [true,[person]], title);
  }
  assert.equal(await page.locator('.leaf:visible').filter({hasText:shared}).count(),1);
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
""", str(browser), frontdoor.display(product)["statusPage"], renew, walk["title"],
        json.dumps([features, shared])], check=True, timeout=60)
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
    # A partial demo choice must leave the map's unanswered question actionable on this card.
    assert [(g["id"], g["question"]) for g in waiting()["ask"]["groups"]
            if g["id"].startswith("day:")] == [(optional["id"], lost_ticket)]
    direction = "Print a replacement at the desk"
    reply("other", optional["id"], text=direction)
    assert any(direction in words for words in answers)
    assert waiting()["gate"] == "B" and page()["preview"]["state"] == "failed"
    with closing(Run.reopen(product, planner, None)) as run:
        assert _align3_reply(run, ("round", "approve")) == "L2-READY"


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
        decision, = [row["handle"] for row in project_records(q)["Alignment"]["choices"].values()]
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
        direction = last_words(project_records(question))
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
        prior = project_records(question)["Alignment"].get("ideas")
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
def test_fresh_lead_first_demo_and_cumulative_repair(tmp_path, monkeypatch, status_process):
    """A final-only journey misses a repeated K1, forgotten acceptance and a later restart regression."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=False)


@pytest.mark.fast
def test_fresh_lead_walk_frame_fix(tmp_path, monkeypatch, status_process):
    """A final release may offer bulk fixes. A mid-build frame must also work without that action."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=True)


@pytest.mark.fast
def test_fresh_lead_walk_takes_a_reason_once(tmp_path, monkeypatch, status_process):
    """A tester who already tried and said why was sent back for as long as the list kept shrinking."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=False, reason="A later delivery builds this.")


@pytest.mark.fast
def test_fresh_lead_walk_checks_what_a_stranger_noticed(tmp_path, monkeypatch, status_process):
    """A tester with the plan in hand read a frozen screen and a lost message as proof that it worked."""
    _notes_delivery(tmp_path, monkeypatch, frame_fix=False, reason="A later delivery builds this.", look=True)


@pytest.mark.fast
def test_fresh_lead_second_look_before_the_tester(tmp_path, monkeypatch, status_process):
    """A working build went straight to its tester. What hurts its people only showed after release."""
    monkeypatch.setenv("SELDON_ON", "second-look")
    _notes_delivery(tmp_path, monkeypatch, frame_fix=False, second=True)


# A page that stands still and then drops its message. The tester ends its browser without closing it.
SHOWN = """const browser = require(process.argv[1]);
browser('data:text/html,<button onclick="for(let t=Date.now();Date.now()-t<1600;);this.textContent=String()">Save</button>',
  async ({page}) => {
    await page.waitForTimeout(1200);
    await page.getByRole('button').click();
    await page.waitForTimeout(1500);
    process.exit(0);
  });"""


def _notes_delivery(tmp_path, monkeypatch, frame_fix, reason="", look=False, second=False):
    import asyncio
    from contextlib import closing
    from shared.w3_fixture import Walker
    from seldon.lead2.common import inbox
    from seldon.lead2.pages import walk_page
    from seldon.lead2.pages.status_read import status
    from seldon.shared import desktop, frontdoor, owner_card_views, processes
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
    builds, walks, seconds = [], [], []
    recipe = "python notes.py save hello && python notes.py read"
    stack = "Use Python for the command line."
    departure = "Used a shell script in place of Python for a quicker prototype."
    unchecked = []
    confirmation = "Saving a note gives no confirmation."
    vanished = "The button label disappears after saving."
    owner_question = "Should a saved note show its author?"
    followups = []
    calls = []
    change = "Let me print a copy before sharing."
    heard = []
    condition = "Only on this computer."
    limits = "Use the test receiver only."

    def launch(folder, *args):
        return subprocess.check_output([sys.executable, "notes.py", *args], cwd=folder, text=True).strip()

    def answer(question):
        kind, facts, execution = question["kind"], project_records(question), question["execution"]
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
                reply = next(row for row in reversed(facts["conversation"].values()) if "owner" in row)
                assert reply["owner"] == condition and change in [c["text"] for c in reply["choices"]]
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
            return (dict(disposition="ask", findings=[], reason="A paper copy may require a printer; confirm the local method.",
                         condition_promises=[]) if "Exact instructions" in facts
                    else dict(reason="Check both deliveries", findings="Ready."))
        if kind == "LEAD2-ACCESS-CHANGE":
            assert facts["Proposed need"] == "Connect a receiver"
            decisions = list(facts["Owner decisions"].values())
            pin = run.store.read(run.store.cursor().B)
            assert facts["Owner decisions"][pin["request"]] == {"answer": run.store.read(pin["userWords"])["words"]}
            assert all("approved_waves" not in row for row in decisions)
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
            if "secondLook" in execution:
                assert "Save notes first, then share" in prompt and (folder / "notes.sh").exists()
                seconds.append(base)
                saving, = [key for key, label in facts["Plan references"].items() if label == "Note survives"]
                if len(seconds) == 1:
                    assert not execution["session"], "The builder judged its own work"
                    (folder / "HELP.md").write_text("Save, then read.")
                    return dict(outcome="done", launch_recipe="sh notes.sh", outcomes=[
                        dict(id=saving, status="not_yet", progress="Help is half written", advanced=True)])
                raise AssertionError("A second look started twice")
            if second and seconds and not (folder / "notes.py").exists() and "Only a shell entry point" not in assignment:
                # It broke something and said so. The same thread finishes before any tester starts.
                assert execution["session"] == "notes-writer" and "Help is half written" in assignment
                return dict(outcome="done", outcomes=met(facts, "sh notes.sh"), launch_recipe="sh notes.sh")
            if seconds:
                assert seconds[0] in assignment, "The repair cannot compare with the build before the second look"
            assert set(facts["Product features"]) == set(demos)
            assert all(demo in assignment for demo in demos)
            if not builds:
                # The first wave is built with the finished product in view.
                whole = (context / "product.json").read_text(encoding="utf-8")
                assert failures[1] in whole and demos[1] in whole
                assert "Authors save and share notes" not in assignment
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
        if kind == "LEAD2-LOOK":
            assert question["images"] and "hello" not in str(question), "The stranger saw more than pictures"
            return dict(findings=[dict(where="Strip 1", expected="Saved", happened="The message vanished")])
        assert kind == "LEAD2-W3"
        walker = Walker(question)
        heard.append(walker.checklist.get("Owner asked for", {}))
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
        if "The message vanished" in str(facts):
            assert execution.get("session") == "note-tester", "The remarks reached a tester who never walked"
            assert "stood completely still" in str(facts), "The standstill the page measured was lost"
            assert not execution["runtimeEnvironment"]["SELDON_LOOK_DIR"]
            walker.ledger = json.loads((walker.target / "findings/findings.json").read_bytes())
            walker.record("message", list(walker.nodes), observed="", expected="Saved", failure=vanished)
            walker.ledger["findings"][-1].update(severity="Minor", mustFix=False)
            return walker.save()
        if (walker.target / "findings/confirmation.txt").is_file():
            assert execution.get("session") == "note-tester", "The open checks lost their tester session"
            walker.ledger = json.loads((walker.target / "findings/findings.json").read_bytes())
            followups.append(sorted(step["phase"] for step in walker.steps.values()))
            if len(followups) == 1:
                assert followups[-1] == ["ordinary", "recovery"], "A minor fault took the place of proof"
                walker.record("read", list(walker.nodes), observed=launch(walker.product, "read"), expected="hello")
                if reason:
                    walker.ledger["notTried"].append(dict(reason=reason, evidenceIds=[
                        key for key, step in walker.steps.items() if step["phase"] == "recovery"]))
                if look:
                    helper = Path(execution["runtimeEnvironment"]["SELDON_WALK_KIT"]) / "browser.cjs"
                    shown = processes.execute([desktop.NODE, "-e", SHOWN, str(helper)], walker.target, timeout=60,
                                              env=desktop.environment(execution["runtimeEnvironment"]))
                    assert shown["exitCode"] == 0, shown["stderr"]
            else:
                assert not reason, "The tester was sent back for a step it had already explained"
                assert len(followups) == 2, "The tester kept repeating a check without progress"
                assert followups[-1] == ["recovery"], "A verified read was assigned again"
            return walker.save()
        if len(unchecked) == 1:
            unchecked.append(facts["Candidate"])
            if frame_fix:
                # A tester who makes the command pass has not verified the delivered build.
                (walker.product / "notes.py").write_text("print('Saved')")
            else:
                walker.ledger["ownerQuestions"].append(dict(question=owner_question))
            walker.record("confirmation", list(walker.nodes), observed=launch(walker.product, "save", "hello"),
                          expected="Saved", failure=confirmation)
            if not frame_fix:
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
        if len(builds) == 3:
            # Only the first request is proven. The second walk left it out, so it had to come back.
            printed = next(key for key, words in heard[-1].items() if change in words)
            walker.ledger["positiveProofClaims"][0]["rechecked"].append(printed)
            walker.save()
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
            if question["kind"] == "LEAD2-W3":
                return json.dumps(answer(question)), "note-tester"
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
        if second:
            walked = run.store.read(row.decision)["subject"]["candidate"]
            assert gitwork.git(product, "rev-parse", walked + "^") == seconds[0]
            assert gitwork.git(product, "show", walked + ":HELP.md") == "Save, then read."
            assert calls[calls.index("WORK"):][:4] == ["WORK"] * 3 + ["LEAD2-W3"], calls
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
        if second:
            assert len(builds) == len(seconds) == 1, "A repair started another second look"
            return
        assert interrupted["gate"] == "Walk decision" and interrupted["groups"][0]["recommended"] == "rewalk"
        assert "unverified" in interrupted["notices"][0] and "evidence ledger" in interrupted["notices"][0]
    send(row.decision, "rewalk")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        row = run.run()
        assert not row.failure, run.store.records("lead2_fault")
        faults = compact(run)
        if frame_fix:
            proof = status(run.store)["proof"]
            assert proof["candidate"] == unchecked[-1] and not proof["checks"]
            assert faults["groups"][0]["recommended"] == "rewalk"
        else:
            # An owner decision belongs on the card, outside the repair selection.
            assert len(followups) == (1 if reason else 2), "The tester stopped with local checks still open"
            check, = status(run.store)["proof"]["checks"].values()
            assert check["status"] == "partly evidenced" and check["receipt"]
            assert owner_question in owner_card_views.short_description(faults)
            assert faults["groups"][0]["recommended"] == "revise"
            assert faults["fixable"] == ["w3:confirmation", *(["w3:message"] if look else [])]
            described = owner_card_views.short_description(faults)
            assert confirmation in described and (not look or vanished in described)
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
        assert calls == ["LEAD2-SPEC", "REVIEW"], run.store.records("lead2_fault")
        proposal = frontdoor.state(product, full_spec=True)["waitingFor"]
        assert proposal["gate"] == "scope" and "Paper copy" in proposal["ask"]["proposal"]
        # The owner once got only the reviewer's worries, and no word of what they would get.
        brief = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
        assert brief.index("What you get") < brief.index("Saving. Changed · Save and reopen a note") < brief.index("Why you are asked")
        assert "confirm the local method" in brief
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
        assert not heard[0] and change in str(heard[-1]) and condition in str(heard[-1]), \
            "The tester walked the next build without hearing what the owner had asked for"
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
        open_words = str(inbox.asked(run.store, run.store.cursor().decision))
        assert change not in open_words, "A request the tester had proven came back"
        assert limits in open_words, "A request no tester had proven disappeared"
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
    calls.clear()
    send(row.decision, "approve")
    with closing(Run.reopen(product, Provider(), owner)) as run:
        assert run.run().state == "ACCEPTED"
    with closing(Run.reopen(product, Provider(), owner)) as run:
        assert run.run().state == "ACCEPTED" and run.store.cursor().candidate == walks[-1]
    assert not calls


@pytest.mark.fast
@pytest.mark.parametrize("case", ["reverse", "alias", "full"])
def test_fresh_lead_reconciles_two_notes_on_one_promise(tmp_path, case):
    """Separate-note journeys miss a last writer dropping a requirement and its receipt."""
    import asyncio
    from seldon.lead2.store import SpecStore
    from seldon.shared import frontdoor

    product = tmp_path / "meter"
    first, second, joint = "Show filename", "Show units", "Show filename and units"
    promise = dict(action="Reopen", result="Show reading", not_met_if="Missing reading")
    full = dict(result=first, action="Reopen file", not_met_if="Missing units")
    rows, corrections = [], []
    handle = None

    def provider(q):
        nonlocal handle
        facts = project_records(q)
        if q["kind"] == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else understanding(dict(
                reason="Read saved data", product_name="Meter", size="small", size_reason="One view"))
        elif q["kind"] == "REVIEW":
            answer = (dict(disposition="directed", findings=[], reason="Show the filename and units",
                           condition_promises=[]) if "Exact instructions" in facts
                      else dict(reason="Reviewed", findings="Ready"))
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
        assert spec.snapshot() == before
        run.step()
        assert not run.store.cursor().decision and spec.snapshot().revision == before.revision + 1
        graph = spec.snapshot().graph
        receipts = [row for _, _, row in run.store.records("owner_note_effect") if row["after"] == spec.snapshot().revision]
        assert len(corrections) == 1
        assert {r["words"] for r in receipts if any(joint == value for _, _, value in r["edits"])} == {first, second}
        assert {graph.nodes[b]["result"] for a, b in graph.links if graph.nodes[a]["kind"] == "story"} == {
            joint, "source", "units"}
        saved = next(node for node in graph.nodes.values() if node.get("result") == joint)
        assert saved["action"] == "Reopen file" and saved["not_met_if"] == "Missing units"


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
            kind, facts = q["kind"], project_records(q)
            prompt = render_question(q)[0]
            notes = facts.get("Owner notes", {})
            if kind == "LEAD2-ALIGN" and not expanding(q):
                if not notes:
                    call("note", words=idea)
                    answer = understanding(dict(reason="Initial draft", product_name="Desk",
                                                size="small", size_reason="One desk"))
                elif urgent not in prompt:
                    assert idea in prompt and "Initial draft" in str(facts["conversation"])
                    assert call("note", words=urgent, now=True).structured_content["saved"]
                    answer = understanding(dict(reason="Obsolete audience", product_name="Desk",
                                                size="small", size_reason="One desk"))
                else:
                    assert idea not in prompt and "Obsolete audience" not in prompt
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
                if "Exact instructions" in facts:
                    directed = not facts["Changes"]
                    answer = dict(disposition="directed" if directed else "ask", findings=[], condition_promises=[],
                                  reason=facts["Planner direction"]["reason"] if directed else "Choose the recipient.")
                else:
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
            return json.dumps(answer), "desk" if "plannerDir" in q["execution"] else None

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
        details = frontdoor.state(product, full_spec=True)["waitingFor"]["ask"]["changes"]
        assert all(line in str(details) for line in [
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
        facts = project_records(call)
        if expanding(call):
            return json.dumps(expansion())
        if call["kind"] == "LEAD2-STACK":
            archive = dict(question="Where do records live?", recommended="Local files",
                           recommended_means="Available offline", alternative="Hosted", alternative_means="Shared")
            return json.dumps(dict(reason="Keep a local copy", questions=[] if any("stack" in row.get("planner", {}) for row in facts["conversation"].values()) else [archive],
                                   stack=[dict(ref="store", decision="Files", reason="Offline", words="Save handoffs")]))
        if "ambition" not in facts["Alignment"]:
            return json.dumps(initial)
        choice = list(facts["Alignment"]["choices"].values())[-1]
        handle, saved = choice["handle"], str(choice)
        if "Use the shift log" in facts["Earlier replies"]:
            return json.dumps(dict(initial, questions=[], map=dict(initial["map"], gaps=[], roles=[], tiles=[]),
                                   in_scope=["Leads use the shift log"],
                                   revisions=[dict(before=handle, after="Shift log", why="Owner correction",
                                                   needs_choice=False)]))
        assert "Save" in saved and "Keep a record." in saved and note in saved
        assert not facts["Alignment"]["issues"]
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
        replies = project_records(run.store.records("question")[-1][2])["Earlier replies"]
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
        send({id:data.id, error:{message:"Stay inline"}});
      }
      if (data.method === 'ui/notifications/initialized')
        send({method:'ui/notifications/tool-result', params:{structuredContent:initial}});
      if (data.method === 'tools/call') {
        const value = await window.dispatch(data.params);
        if (value) send({id:data.id, result:{structuredContent:value}});
        else send({id:data.id, error:{message:"Lost response"}});
      }
    });
    document.body.style.margin = '0';
    frame.style.cssText = 'width:100%;height:1800px;border:0';
    frame.srcdoc = html; document.body.append(frame);
  }, JSON.parse(fs.readFileSync(file, 'utf8')));
  const card = page.frameLocator('iframe');
  const button = name => card.getByRole('button', {name, exact:typeof name === 'string'});
  const text = value => card.getByText(value, {exact:true}).filter({visible:true});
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
        facts = project_records(question)
        if question["kind"] == "LEAD2-SPEC":
            assert facts["Alignment"]["quality"] == [quality]
            assert "review history in the queue" in facts["Current proposal"]
            stories = [line.split("]", 1)[0][1:] for line in facts["Current proposal"].splitlines() if line.startswith("[s")]
            return json.dumps(dict(answer=dict(reason="Deliver the audit", build_order=[
                dict(outcome="Inspect history", stories=stories)])))
        if facts["Alignment"].get("pendingLock"):
            assert last_words(facts) == condition
            answer = {**expansion(), "reason": "Include history inspection.",
                      "synthesis": [dict(initial["synthesis"][0], quality=[quality])], "note_effect": [dict(effect="change", why="Require signed history.")]}
        elif expanding(question):
            people = plan_roles(facts)
            answer = {**expansion(), "ideas": [_align3_idea("history", people=[r["id"] for r in people])],
                      "ghosts": [dict(id="inspect-" + r["id"], role=r["id"], idea="history",
                                      moment="normal", label="Inspect history", scope="in") for r in people],
                      "turn": [dict(challenge, kind="propose", focus=["history"], text="Link signed changes.",
                                    payoff="One audit trail.", cost="Store immutable entries."),
                               dict(challenge, kind="what-if", text="One signature might change.", focus=["history"], branches=["What if a shift reopens?"])],
                      "readiness": [dict(ready=True, why="Both roles can review the audit.")]}
        elif "ambition" not in facts["Alignment"]:
            answer = initial
        elif last_words(facts) == note:
            [handle] = [r["handle"] for r in facts["Alignment"]["choices"].values()]
            roles = plan_roles(facts)
            lead = next(r["id"] for r in roles if r["label"] == "Shift lead")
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
                            source=facts["Handles"][facts["Alignment"]["replySource"]])],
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
            ids = {g["id"]: g["issueId"] for g in facts["Alignment"]["issues"]}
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
  // Wait for the full map. The initial compact outline is replaced on refresh.
  await card.locator("#branches details").first().waitFor({state:"attached"});
  assert.ok(await card.locator("#branches").isHidden());
  await card.locator("#outline > summary").press("Enter");
  await card.locator("#outline[open] #branches").waitFor();
  assert.ok((await card.locator("#branches").innerText()).includes("Shift queue"));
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
""")
        # Checking stored words alone misses local view redaction and ID substitution.
        saved = call("answer", **envelope)
        assert saved["status"] == "recorded" and saved["owner"]["picks"][0]["text"] == note
        assert call("state", full_spec=True)["card"]["turn"]["owner"]["picks"][0]["text"] == note
        assert any(note in view["owner"] for view in status(run.store)["views"].values())
        assert call("answer", **{**envelope, "replyId": "late"})["status"] == "stale"
        assert len(run.store.records("user_words")) == 1
        corrected = current()
        turn, view = corrected["turn"], corrected["mapView"]
        assert [(p["label"], p["text"]) for p in turn["owner"]["picks"]] == [("Save", note)]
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
            assert plain_state.structured_content["thread"][0]["picks"][0]["text"] == note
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
        approval = dict(request=lock["request"], replyId="lock", selections=[dict(groupId="round", optionId="approve")])
        assert call("answer", **approval)["status"] == "submitted"
        run.user = lambda request: owner_cards.deliver(run.store, request)
        assert run.step() == "L2-SPEC" and call("answer", **approval)["status"] == "recorded"
        assert run.step() == "L2-REVIEW"
        one = call("state", request=lock["request"], replyId="lock", full_spec=True)
        assert one["living"]["planMap"]["stories"][story]["wave"] == 1
        frame = status(run.store)["frames"][-1]
        plan = run.store.cursor().leadPlan
        mapped = align_turn.read(run.store, lock["request"], plan=plan, revision=frame["revision"])
        assert mapped["turn"]["locked"] and mapped["mapView"]["stories"][story]["wave"] == 1
        assert align_turn.read(run.store, turn["request"], plan=plan)["mapView"] == view
    finally:
        run.close()


@pytest.mark.fast
@pytest.mark.parametrize("case", ["combined", "conflict", "death", "loss", "late", "contract", "stalled"])
def test_fresh_lead_concurrent_build(tmp_path, monkeypatch, case):
    """Serial journeys miss sibling loss, conflicting edits and unsafe splits before integrated QA."""
    from shared.concurrent_journey import journey

    journey(tmp_path, monkeypatch, case)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["steer", "exception"])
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
    ("connection reset", False),
], ids=["budget", "reset"])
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
        kind, facts = q["kind"], project_records(q)
        if kind == "LEAD2-ALIGN":
            result = expansion() if expanding(q) else understanding(dict(
                reason="Track counts", product_name="Journal", size="small", size_reason="One view"))
        elif kind == "REVIEW":
            result = (dict(disposition="directed", findings=[], reason="Apply the explicit hold, drop or resume",
                           condition_promises=[]) if "Exact instructions" in facts
                      else dict(reason="Reviewed", findings="Ready"))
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
            assert not walks, "The tester went again before the owner's note reached planning"
            walks.append({step["promise"] for step in walker.steps.values()})
            walker.record("read", list(walker.nodes), observed=(walker.product / "journal.txt").read_text(),
                          expected="15")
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
        assert spec.snapshot() == before
        run.step()
        assert not run.store.cursor().decision and len(builds) == 1 and not walks
    with closing(Run.reopen(product, provider, None)) as run:
        graph = SpecStore(run.store).snapshot().graph
        assert badge not in graph.nodes
        assert graph.nodes[trial]["timing"] == "hold" and graph.nodes[month]["timing"] == "later"
        for _ in range(8):
            run.step()
            if walks:
                break
        assert walks == [{count}]
        # The owner intervened before reopening. Keep the reading and yield the next turn to planning.
        notes = frontdoor.state(product).get("releaseNotes")
        assert notes and notes["requiredPromises"][count]["status"] == "partly evidenced", (
            "An extra tester turn held back the reading when the owner intervened")
        assert count in builds[1] and not builds[1].intersection({trial, badge, month})
        for _ in range(8):
            run.step()
            if len(builds) > 2:
                break
        assert not any(row["gate"] == "scope" for _, _, row in run.store.records("decision_request"))
        assert resume["corrected"] and trial in builds[-1] and not builds[-1].intersection({badge, month})


@pytest.mark.fast
@pytest.mark.parametrize("legacy", [False, True], ids=["current", "older-review"])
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
        kind, facts = q["kind"], project_records(q)
        notes = facts.get("Owner notes", {})
        if kind == "LEAD2-PLAN-DIRECTION":
            assert facts["Owner's words"] == correction
            return json.dumps(dict(option="revise", reason="Add the requested download."))
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(q) else _align3_understanding()
        elif "B condition" in facts:
            assert last_words(facts) == correction
            rows = [dict(ref="copy", story=download, acceptance=["$file"], priority="should",
                         decision="Include the original spacing"),
                    dict(ref="file", action="Download", result=saved)]
            old, = re.findall(r"^\[(v[^\]]+)\]", facts["Current proposal"], re.M)
            rows.append(dict(ref=old, remove=True))
            answer = dict(reason="Allow downloads", story_edits=rows,
                          scope_changes=[dict(sentence=correction, refs=["$file", "copy"])])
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
            expected = [later] if corrected else ([] if legacy else messages)
            assert list(notes.values()) == expected, "Reopened review must receive only outstanding owner notes"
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

    with monkeypatch.context() as previous:
        if legacy:
            # Older reviews received only unread notes, without IDs for notes already applied.
            from seldon.lead2.common import inbox

            previous.setattr(inbox, "unreviewed", inbox.unread)
        with closing(Run(product, tmp_path / "work", "Save my journal", {}, provider, None)) as run:
            _align3_enter_expand(run)
            _align3_reply(run, ("round", "review"))
            assert _align3_reply(run, ("round", "approve")) == "L2-SPEC"
            for message in messages:
                note(message)
            assert run.step() == run.step() == "L2-REVIEW"
        with closing(Run.reopen(product, provider, None)) as run:
            assert run.step() == "B"

    with closing(Run.reopen(product, provider, None)) as run:
        assert run.step() == "L2-SPEC"
        assert run.step() == "L2-REVIEW" and run.step() == run.step() == "B"
        assert _align3_offer(run)["gate"] == "B"
        assert "Preserve spacing" in _align3_offer(run)["ask"]["proposal"]
        first = frontdoor.state(product)["waitingFor"]["ask"]["proposal"]
        assert first.count(extra) == 1
        assert corrected and reviews[0] == reviews[1] and len(reviews[2]) == 1
        if legacy:
            return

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


@pytest.mark.fast
def test_fresh_lead_revises_priorities_and_exposes_indirect_access_in_chat(tmp_path):
    """Already declared access hides silent loss before B and after a priority-only edit."""
    from seldon.shared import owner_cards
    from seldon.shared.owner_card_views import compact, describe, offer

    request = "Make Preview a must. Confirm the review date."
    outstanding = "The review date still needs confirmation from the team."
    printer = dict(id="printer", need="Print on the office printer.", supplier="Office",
                   owner_line="Lend us the printer for five minutes.", stand_in="Render a PDF.", deferred=False)

    def provider(question):
        kind, facts = question["kind"], project_records(question)
        if kind == "LEAD2-PLAN-DIRECTION":
            return json.dumps(dict(option="revise", reason="Change priority and confirm the review date."))
        if kind == "LEAD2-ALIGN":
            answer = expansion() if expanding(question) else understanding(dict(
                reason="Publish entries", product_name="Publisher", size="big", size_reason="Multiple stages"))
        elif kind == "LEAD2-STACK":
            answer = dict(reason="Use local storage")
        elif "Rejected draft addresses" in facts:
            assert "printer" in question["prompt"]
            answer = dict(changes=[dict(field="access", id="", value=printer)], correction_note="")
        elif kind == "REVIEW":
            answer = dict(reason="Check the plan", findings="Check all published entries.")
        elif "B condition" in facts:
            assert request == last_words(facts)
            preview = facts["Proposed build order"][-1]["stories"][0]
            answer = dict(reason="Prioritize preview", story_edits=[
                dict(ref=preview, priority="must", defer=outstanding)])
        else:
            names = ["Draft", "Print", "Export", "Preview"]
            answer = dict(reason="Prepare a draft and proofs",
                          story=[dict(ref=name, story=name, core_job=False, core_job_why="A convenience.",
                                      nice=True, nice_why="Optional for launch.") for name in names],
                          build_order=[dict(outcome="Preview", stories=["Preview"], after=["Export"]),
                                       dict(outcome="Draft", stories=["Draft"]),
                                       dict(outcome="Export", stories=["Export"], after=["Print"]),
                                       dict(outcome="Print", stories=["Print"],
                                            access=["$printer"], after=["Draft"])])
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
        assert printer["need"] in card()["proposal"], "The build needs a printer but the owner wasn't told"
        assert say(request) == "L2-SPEC" and run.step() == "L2-REVIEW"
        assert run.step() == run.step() == "B"
        revised = describe(compact(card()))
        assert outstanding in revised and "Preview · must" in revised
        assert printer["owner_line"] in revised, "Changing priorities hid an outstanding access request"


@pytest.mark.fast
def test_refused_card_write_keeps_the_draft_for_chat(tmp_path, monkeypatch):
    import asyncio
    from seldon.shared import frontdoor

    monkeypatch.setenv("SELDON_ON", "cards,card-buttons")
    monkeypatch.setenv("SELDON_HOME", str(tmp_path / "settings"))
    app = frontdoor.server()
    project = tmp_path / "queue"
    initial = _align3_understanding(questions=[_align3_question(i) for i in (1, 2, 3)])

    def call(name, **args):
        result = asyncio.run(app.call_tool(name, {"run": str(project), **args}))
        assert not result.is_error, result
        return result.structured_content or json.loads(result.content[0].text)

    with closing(Run(project, tmp_path / "workers", "Check the shifts.", dict(ownerCards=True),
                     lambda _: json.dumps(dict(answer=initial)), lambda item: frontdoor.delivery(project, item))) as run:
        assert run.step() == "A"
        state = call("state")
        _card_browser(tmp_path, state, lambda name, **args: None if name == "answer" else call(name, **args), '''
  await button(/Save/).first().click();
  await card.getByRole("textbox").fill("Keep the original date.");
  await button(/Send reply/).click();
  await card.getByText(/Check in chat whether/).waitFor();
  await text("Say 1A").waitFor();
  assert.ok(await card.getByText(/Save.*Keep the original date/).isVisible(),
            "A refused write lost the choice and the owner's draft");
  assert.equal(await card.getByRole("button").count(), 0);
''')
        reply = dict(request=state["currentRequest"], replyId="chat", words="1 a + Keep the original date.")
        assert call("answer", **reply)["status"] == "submitted"
        assert run.step() == "ALIGN"
        assert call("answer", **reply)["status"] == "recorded"
        assert [(p["group"], p["optionId"], p["text"]) for _, _, row in run.store.records("user_words")
                for p in row["picks"]] == [("q1", "o1", "Keep the original date.")]
