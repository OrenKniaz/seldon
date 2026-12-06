"""C6/C8: offer, revise and bind the owner's choice of product look."""

from seldon.shared import desktop, rule_hits
from seldon.lead2.common import chat
from seldon.shared.states import advance
from seldon.lead2.store import SpecStore


def _mock_options(answer):
    content = answer.get("mock_content", "").strip()
    if not content:
        return {}
    return {
        row["id"].strip(): {**row, "html": f"<style>{row['css']}</style>{content}"}
        for row in answer.get("mockups", [])
        if row["css"].strip() and row["id"].strip() not in {"", "choose", "other", "unclear"}
    }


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


def _approve_look(store, revision, approval, name, label, reason=""):
    if not desktop.approve_mock(store.cursor().scratch, name):
        return False
    store.record("lead2_approved_mock", {"source": approval, "label": label, "reason": reason})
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


def resolve_look(store, cursor, revision, source, answer):
    mocks = _mock_options(answer)
    if mocks:
        names = desktop.save_mocks(cursor.scratch, source, mocks)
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
            mock_answer=source,
        )
        return True
    if look := _look_reply(store):
        row = _picked_mock(answer, look["mocks"])
        if not (
            look["choice"] == "choose"
            and row
            and _approve_look(
                store, revision, look["approval"], row["file"], row["label"], answer["pick"]["reason"].strip()
            )
        ):
            advance(store, "revise", look["ref"])
            rule_hits.hit(store, "mock-choice-unavailable", look["ref"], 1, "redraw-mockups", source)
        return True
    return False
