"""C6/C8: offer, revise and bind the owner's choice of product look."""

import re

from seldon.shared import desktop, rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.schema import obj
from seldon.lead2.common import chat
from seldon.shared.states import advance
from seldon.lead2.store import SpecStore
from .prompts import SCREENS


def _mock_options(answer, screens):
    shared = answer.get("screen_css", "")
    legacy = answer.get("mock_content", "").strip()
    if not screens and not legacy:
        return {}
    options = {}
    for row in answer.get("mockups", []):
        ref, css = row["id"].strip(), row["css"].strip()
        if not css or ref in {"", "choose", "other", "unclear"}:
            continue
        if screens:
            # Variable values cannot open a new rule or alter the shared HTML.
            declarations = re.sub(r"[{}<>]", "", css)
            style = f"<style>:root{{{declarations}}}{shared}</style>"
            options[ref] = {**row, "screens": [
                {**screen, "html": style + screen["html"] if screen["html"] else ""}
                for screen in screens
            ]}
        else:
            options[ref] = {**row, "html": f"<style>{css}</style>{legacy}"}
    return options


def prepare_screens(store, source, answer, align, graph, references):
    draft = answer.get("screens", [])
    if not draft and not answer.get("mockups"):
        return []
    surfaces = align.get("map", {}).get("surfaces") or [{"id": "main", "label": "Main screen"}]
    by_surface = {row["id"]: {} for row in surfaces}
    single_surface = surfaces[0]["id"] if len(surfaces) == 1 else ""
    handles = {ref: handle for handle, ref in references.items()}
    for ref, node in graph.nodes.items():
        if node["kind"] == "story":
            target = node.get("surface") or single_surface
            if target in by_surface:
                by_surface[target][ref] = node["story"]
    drawn = {}
    for row in draft:
        ref, html = row["id"].strip(), row["html"].strip()
        if ref not in by_surface or len(html) < 48 or not re.search(r"<[a-zA-Z][^>]*>", html):
            continue
        valid = by_surface[ref]
        stories = list(dict.fromkeys(
            references.get(key.strip().lstrip("$"), key.strip().lstrip("$")) for key in row["stories"]))
        if set(stories) <= valid.keys() and (stories or not valid):
            drawn.setdefault(ref, {"html": html, "stories": stories})
    missing = [row for row in surfaces if row["id"] not in drawn]
    if missing:
        if "correction_note" not in answer:
            lines = ["Draw only these missing or unusable key screens, using their exact surface IDs:"]
            for row in missing:
                lines.append(f"- {row['id']} · {row['label']} · {row.get('outcome', '')}")
                lines.extend(f"  - {handles.get(ref, ref)} · {story}"
                             for ref, story in by_surface[row["id"]].items())
            raise Mismatch("screens", "\n".join(lines))
        store.record("lead2_missing_screens", {"source": source, "surfaces": [row["id"] for row in missing]})
    return [{**row, **drawn.get(row["id"], {"html": "", "stories": []})} for row in surfaces]


def repair_screens(original, reason, draft):
    question = {**original,
                "prompt": reason + "\nReturn only those screens. If you cannot draw one, omit it.",
                "facts": {"Owner's words": "", "Shared CSS": draft["screen_css"]},
                "schema": obj(answer=obj(screens=SCREENS, correction_note={"type": "string"})),
                "renderContext": {"lead2": True}}
    return question, lambda patch: {**draft, "screens": draft["screens"] + patch["screens"],
                                    "correction_note": patch.get("correction_note") or ""}


def _look_reply(store):
    rows = store.records("lead2_look_reply")
    if rows and (ref := rows[-1][0]) == store.records("transition")[-1][2]["cause"]:
        return {**rows[-1][2], "ref": ref}


def _picked_mock(answer, rows):
    pick = answer.get("pick", {})
    return next(
        (
            row
            for row in rows
            if row["id"] == pick.get("id", "").strip()
            and not row["screen_missing"]
            and pick["reason"].strip()
        ),
        None,
    )


def _approve_look(store, revision, approval, name, label, reason="", screens=()):
    if not desktop.approve_mock(store.cursor().scratch, name):
        return False
    store.record("lead2_approved_mock", {"source": approval, "label": label, "reason": reason, "screens": screens})
    SpecStore(store).apply(
        dict(
            revision=revision,
            reason="Record the approved look",
            mode="substantive",
            edits=[
                dict(
                    op="add",
                    name=None,
                    node=dict(
                        kind="design", decision=label, words=label, reason=reason or "Visual direction"
                    ),
                )
            ],
        ),
        author="owner",
    )
    advance(store, "planned", approval, review=None)
    return True


def resolve_look(store, cursor, revision, source, answer, screens, answer_ref=None):
    mocks = _mock_options(answer, screens)
    if mocks:
        names, galleries = desktop.save_mocks(cursor.scratch, source, mocks)
        options = chat.options(
            *((ref, row["label"], row["means"]) for ref, row in mocks.items()),
            ("choose", "You choose", "Seldon picks the look as your decision."),
        )
        chat.request(
            store,
            "Mockups",
            revision,
            [chat.group("mockup", "Which look should we build?", options)],
            proposal="Compare the screens on the status page. Pick one or use Other to mix them.",
            summary=answer["reason"],
            mock_files=names,
            mock_answer=answer_ref or source,
            mock_screens=galleries,
        )
        return True
    if look := _look_reply(store):
        row = _picked_mock(answer, look["mocks"])
        if look["choice"] == "choose" and row and _approve_look(
            store, revision, look["approval"], row["file"], row["label"],
            answer["pick"]["reason"].strip(), row.get("screen_files", ())
        ):
            return True
        original = store.read(store.read(look["approval"])["request"])
        options = chat.options(*((item["id"], item["label"], item["means"])
                                 for item in desktop.shown_mocks(cursor.scratch, original)
                                 if not item["screen_missing"]))
        if not options:
            options = chat.options(("redraw", "Redraw the looks", "Make a new set of previews."))
        request = chat.request(
            store, "Mockups", revision, [chat.group("mockup", "Which look should we build?", options)],
            proposal="I couldn't apply that choice. Pick a saved look or use Other to describe a change.",
            summary="The look is still open.", **{key: value for key, value in original["subject"].items()
                                                if key.startswith("mock_")})
        rule_hits.hit(store, "mock-choice-unavailable", look["ref"], 1, "ask-owner", source, request=request)
        return True
    return False
