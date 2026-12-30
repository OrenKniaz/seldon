"""C8/C20. One optional illustration per offered plan, outside the controller lease."""

from subprocess import TimeoutExpired

from seldon.lead2.common import chat
from seldon.shared import inference
from seldon.shared.owner_card_text import clean

from .story_preview import RECORD, bind, brief, check_ownership, regroup


def target(item):
    subject = item["subject"]
    if subject.get("alignStage") == "lock" or item["gate"] == "B":
        return subject["lead2_revision"], subject.get("plan")


def saved(store):
    return {(row["revision"], row["plan"]): row for _, _, row in store.records(RECORD)}


def draw(store, provider):
    # The gateway has already returned control to the owner. Never write the cursor here.
    with store.transaction():
        cursor = store.cursor()
        if not cursor.decision or cursor.failure or chat.manually_paused(store):
            return
        item = store.read(cursor.decision)
        key = target(item)
        if not key or key in saved(store):
            return
        revision, plan = key
        request = store.read(cursor.A)["request"] if plan else cursor.decision
        if "alignment" not in store.read(request)["subject"]:
            return
        pin = dict(revision=revision, plan=plan, request=request, offer=cursor.decision)
        store.record(RECORD, dict(pin, state="drawing"))
    result = dict(state="failed")
    try:
        question, refs = brief(store, request, revision, plan)
        source, answer = inference.call(store, provider, question, check=check_ownership(), binding=pin)
        result = dict(source=source, **bind(answer, *refs))
    except (ValueError, RuntimeError, OSError, TimeoutExpired) as error:
        result["error"] = str(error)
    finally:
        store.record(RECORD, dict(pin, **result))


def attach(store, views, locks):
    previews = saved(store)
    for key, view in views.items():
        mapped = view["map"]
        row = previews.get((mapped["revision"], mapped["plan"]))
        if not row or not mapped["plan"] and key not in locks:
            continue
        mapped["tree"] = regroup(mapped["tree"], clean(row.get("areas", []), store))
        mapped["preview"] = clean({k: row[k] for k in ("state", "walks", "holds", "links") if k in row},
                                  store)


def include_questions(store, item):
    if not (key := target(item)) or not (row := saved(store).get(key)):
        return
    ask = item["ask"]
    if row["state"] == "drawing":
        notice = "Drawing a story on the Map page. You can decide now or check back for questions."
    elif row["state"] == "ready":
        ask["groups"].extend(row["groups"])
        notice = "Play a story on the Map page. Story questions are optional."
        if row["more"]:
            notice += f" + {row['more']} more on the page."
    else:
        notice = "The story couldn't be drawn. You can still decide."
    ask["storyState"] = row["state"]
    ask["notices"] = [*ask.get("notices", []), notice]
