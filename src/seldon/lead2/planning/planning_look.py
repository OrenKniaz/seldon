"""C6/C8: offer, revise and bind the owner's choice of product look."""

import re

from seldon.shared import desktop, rule_hits
from seldon.shared.answers import Mismatch
from seldon.shared.schema import TEXT, array, choice, obj
from seldon.lead2.common import chat
from seldon.shared.states import advance
from seldon.lead2.store import SpecStore
from .prompts import LOOK_GUIDE, MOCKUPS, SCREENS


def _directions(answer):
    return {row["id"].strip(): row for row in answer.get("mockups", [])
            if row["id"].strip() not in {"", "choose", "other", "unclear", "clarify", "redraw"}}


def _mock_options(answer, screens):
    shared = answer.get("screen_css", "")
    legacy = answer.get("mock_content", "").strip()
    options = {}
    for ref, row in _directions(answer).items():
        css = row["css"].strip()
        if not screens:
            if legacy:
                options[ref] = {**row, "html": f"<style>{css}</style>{legacy}"}
            continue
        if "{" not in css:  # Saved variable-only directions.
            css = f":root{{{css}}}"
        style = f"<style>{shared}{css}</style>"
        pages = []
        for screen in screens:
            html = screen.get("drawings", {}).get(ref, screen.get("html", ""))
            pages.append({**screen, "html": style + html if html else ""})
        if any(page["html"] for page in pages):
            options[ref] = {**row, "screens": pages}
    return options


def prepare_screens(store, source, answer, align, graph, references):
    draft = answer.get("screens", [])
    directions = _directions(answer)
    if not draft and not directions and not (_look_reply(store) and "mockups" in answer):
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
        ref = row["id"].strip()
        if ref not in by_surface:
            continue
        valid = by_surface[ref]
        stories = list(dict.fromkeys(
            references.get(key.strip().lstrip("$"), key.strip().lstrip("$")) for key in row["stories"]))
        stories = [key for key in stories if key in valid]
        if valid and not stories:
            continue
        for drawing in row["drawings"]:
            look, html = drawing["look"].strip(), drawing["html"].strip()
            if look and re.search(r"<[a-zA-Z][^>]*>", html):
                screen = drawn.setdefault(ref, dict(width=row["width"], height=row["height"],
                                                    stories=stories, drawings={}))
                screen["drawings"].setdefault(look, html)
    missing = {ref: sorted(directions.keys() - drawn.get(ref, {}).get("drawings", {}).keys())
               for ref in by_surface}
    missing = {ref: ids for ref, ids in missing.items() if ids or ref not in drawn}
    if missing or not directions:
        if "correction_note" not in answer:
            lines = ["Complete only missing drawings. Keep the exact surface and look IDs."]
            if not directions:
                lines.append("Supply the missing mockups for the drawings. Include their layout CSS.")
            for row in surfaces:
                ref = row["id"]
                if ref in missing:
                    lines.append(f"- {ref} · {row['label']} · looks {missing[ref] or 'all'}")
                    if ref not in drawn:
                        lines.extend(f"  - {handles.get(key, key)} · {story}"
                                     for key, story in by_surface[ref].items())
            field = "drawings" if directions and drawn.keys() == by_surface.keys() else "screens"
            raise Mismatch(field, "\n".join(lines))
        store.record("lead2_missing_screens", {"source": source, "surfaces": list(missing)})
    return [{**row, **drawn.get(row["id"], {"drawings": {}, "stories": []})} for row in surfaces]


def repair_screens(original, reason, draft, field):
    directions = _directions(draft)
    fields = {} if directions else {"mockups": MOCKUPS}
    facts = {"Owner's words": original["facts"].get("Owner's words", ""),
             "Shared CSS": draft["screen_css"], "Directions": list(directions.values()),
             "Owner's look reply": original["facts"].get("Owner's look reply", "")}
    if field == "drawings":
        # The planner already placed these screens. Only the missing compositions are open.
        rows = draft["screens"]
        facts["Existing screens"] = rows
        ids = original["renderContext"]["answerCheck"]["surfaces"] or ["main"]
        drawing = obj(surface=choice(*ids), look=choice(*directions), html=TEXT)
        question = {**original, "facts": facts, "renderContext": {"lead2": True},
                    "prompt": reason + "\nFor each listed pair draw the same job, values and state as its "
                    "existing screen at its given size. Change the composition to fit the target direction. "
                    "Use its CSS, static HTML and inline SVG. Return one fragment per pair.",
                    "schema": obj(answer=obj(drawings=array(drawing)))}

        def complete(patch):
            screens = [{**row, "drawings": row["drawings"] + [
                {"look": d["look"], "html": d["html"]} for d in patch["drawings"]
                if d["surface"] == row["id"].strip()]} for row in rows]
            return {**draft, "screens": screens, "correction_note": ""}

        return question, complete
    if not directions:
        facts["Drawings needing directions"] = draft["screens"]
    question = {**original, "prompt": LOOK_GUIDE + "\n" + reason, "facts": facts,
                "schema": obj(answer=obj(**fields, screens=SCREENS, correction_note={"type": "string"})),
                "renderContext": {"lead2": True}}
    return question, lambda patch: {**draft, **patch, "screens": draft["screens"] + patch["screens"],
                                    "correction_note": patch.get("correction_note") or ""}


def _look_reply(store):
    rows = store.records("lead2_look_reply")
    if rows and (ref := rows[-1][0]) == store.records("transition")[-1][2]["cause"]:
        return {**rows[-1][2], "ref": ref}


def _approve_look(store, revision, approval, name, label, reason="", screens=(), words=""):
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
                        kind="design", decision="Approved look · " + label,
                        words="\n".join(filter(None, (label, words))), owner_choice=True,
                        reason=reason or "Visual direction"
                    ),
                )
            ],
        ),
        author="owner",
    )
    advance(store, "planned", approval, review=None)
    return True


def _offer(store, revision, rows, summary, *, check_in=False, **subject):
    options = chat.options(*((ref, row["label"], row["means"]) for ref, row in rows.items()))
    options.append(dict(id="redraw", label="Keep exploring" if check_in else "Show me different ones",
                        means="Draw new directions. Add a note or use Other to describe changes.", note=True))
    if rows:
        options.extend(chat.options(("choose", "You choose", "Seldon picks a shown look for you.")))
    question = ("Keep exploring or pick the closest look?" if check_in else "Which look should we build?")
    return chat.request(store, "Mockups", revision, [chat.group("mockup", question, options)],
                        proposal=question if check_in else "Compare the screens on the status page.",
                        summary=summary, **subject)


def answer_look(store, cursor, item, approval, choice, words, direction=None):
    subject = item["subject"]
    revision = subject["lead2_revision"]
    key = choice.get("optionId")
    name = subject["mock_files"].get(key)
    if name and not words:
        original = store.read(store.read(approval)["userWords"])["verbatim"] if direction else ""
        if _approve_look(store, revision, approval, name, choice["label"],
                         reason=direction["reason"] if direction else "",
                         screens=subject.get("mock_screens", {}).get(key, ()), words=original):
            return
    mocks = desktop.shown_mocks(cursor.scratch, item)
    redos = subject.get("mock_redos", 0)
    if key != "choose" and not name:
        if note := subject.get("mock_note"):
            words = "\n".join((note, words))
        elif redos == 2:
            _offer(store, revision, {m["id"]: m for m in mocks}, "Three requests for changes.",
                   check_in=True, mock_note=words, mock_redos=0, mock_files=subject["mock_files"],
                   mock_answer=subject.get("mock_answer"), mock_screens=subject.get("mock_screens", {}))
            return
        else:
            redos += 1
    source = subject.get("mock_answer")
    design = store.read(source).get("answer", {}) if source else {}
    look = store.record("lead2_look_reply", dict(
        approval=approval, choice=key or "other", words=words, redos=redos,
        mocks=[{k: v for k, v in row.items() if k not in {"html", "screens"}} for row in mocks],
        design={k: design[k] for k in ("screens", "screen_css", "mock_content", "mockups") if k in design}))
    advance(store, "revise", look)


def resolve_look(store, cursor, revision, source, answer, screens, answer_ref=None):
    mocks = _mock_options(answer, screens)
    look = _look_reply(store)
    if look:
        pick = answer.get("pick", {})
        key, reason = pick.get("id", "").strip(), pick.get("reason", "").strip()
        selected = look["choice"]
        shown = {m["id"]: m for m in look["mocks"]}
        permitted = bool(reason) and (selected == "choose" and key in shown or look["words"].strip()
                                      and (selected == "other" or selected == key and key in shown))
    if mocks:
        names, galleries = desktop.save_mocks(cursor.scratch, source, mocks)
        if (look and permitted and key in mocks
                and all(row["file"] for row in galleries.get(key, ()))
                and _approve_look(store, revision, look["approval"], names[key], mocks[key]["label"],
                                  reason, galleries.get(key, ()), look["words"])):
            return True
        _offer(store, revision, mocks, answer["reason"], mock_files=names, mock_answer=answer_ref or source,
               mock_screens=galleries, mock_redos=look.get("redos", 0) if look else 0)
        return True
    if look:
        row = shown.get(key)
        if (permitted and selected == "choose" and not look["words"] and not row["screen_missing"]
                and _approve_look(store, revision, look["approval"], row["file"], row["label"],
                                  reason, row.get("screen_files", ()))):
            return True
        original = store.read(store.read(look["approval"])["request"])
        saved = {m["id"]: m for m in desktop.shown_mocks(cursor.scratch, original) if not m["screen_missing"]}
        subject = original["subject"]
        request = _offer(store, revision, saved, "No new preview yet. Try again or pick a saved look.",
                         mock_redos=look.get("redos", 0), mock_files=subject["mock_files"],
                         mock_answer=subject.get("mock_answer"), mock_screens=subject.get("mock_screens", {}))
        rule_hits.hit(store, "mock-choice-unavailable", look["ref"], 1, "ask-owner", source, request=request)
        return True
    return False
