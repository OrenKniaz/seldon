"""C8/C20. One optional illustration per offered plan, outside the controller lease."""

from subprocess import TimeoutExpired

from seldon.lead2.common import chat
from seldon.shared import inference
from seldon.shared.owner_card_text import clean

from .story_preview import RECORD, bind, brief, check_ownership, place_moments, regroup, remaining


def target(item):
    subject = item["subject"]
    if subject.get("alignStage") == "lock" or item["gate"] == "B":
        return subject["lead2_revision"], subject.get("plan")


def saved(store):
    return {(row["revision"], row["plan"]): row for _, _, row in store.records(RECORD)}


def _begin(store, key):
    cursor = store.cursor()
    if cursor.failure or chat.manually_paused(store) or not cursor.decision:
        return
    if target(store.read(cursor.decision)) != key:
        return
    revision, plan = key
    request = store.read(cursor.A)["request"] if plan else cursor.decision
    if "alignment" not in store.read(request)["subject"]:
        return
    last = saved(store).get(key, {})
    retry = last.get("state") == "drawing"
    notes = {ref: row["words"] for ref, _, row in store.records("owner_note")}
    if retry and last.get("retry"):
        store.record(RECORD, dict(last, state="failed", seen=list(notes),
                                  error="Drawing interrupted twice"))
        return
    prior = last if last.get("walks") else {}
    pending = {ref: words for ref, words in notes.items() if ref not in last.get("seen", [])}
    if last and not retry and (not prior or not pending):
        return
    pin = dict(revision=revision, plan=plan, request=request, offer=cursor.decision, retry=retry)
    store.record(RECORD, {**prior, **pin, "state": "drawing"})
    return pin, notes, pending, prior


def draw(store, provider):
    # A new controller can start while a previous offer is still being drawn.
    decision = store.cursor().decision
    if not decision or not (key := target(store.read(decision))):
        return
    try:
        lease = store.claim_preview(*key)
    except ValueError:
        return
    with lease:
        # Also pick up notes arriving during a call without redrawing the existing stories.
        while True:
            with store.transaction():
                job = _begin(store, key)
                if not job:
                    # Release before the next note can be saved.
                    lease.close()
                    return
                pin, notes, pending, prior = job
            result = dict(state="failed")
            try:
                question, refs = brief(store, pin["request"], *key, pending, prior)
                source, answer = inference.call(store, provider, question, check=check_ownership(),
                                                binding=pin)
                result = dict(source=source, **bind(answer, *refs))
                first = answer.get("a_to_z")
                if first and "moments" not in first and (more := remaining(question, first)):
                    ref, moments = inference.call(store, provider, more, retries=0,
                                                  binding=dict(pin, drawing=source))
                    result["momentSource"] = ref
                    place_moments(result["walks"][0], moments["moments"], refs[1])
            except (ValueError, RuntimeError, OSError, TimeoutExpired) as error:
                result["error"] = str(error)
            finally:
                store.record(RECORD, {**prior, **pin, **result, "seen": list(notes)})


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
    ask["groups"].extend(row.get("groups", []))
    if row["state"] == "drawing":
        notice = "Drawing a story on the Map page. You can decide now or check back for questions."
    elif row["state"] == "ready":
        notice = "Play a story on the Map page. Story questions are optional."
        if row["more"]:
            notice += f" + {row['more']} more on the page."
    else:
        notice = "The story couldn't be drawn. You can still decide."
    ask["storyState"] = row["state"]
    ask["moreQuestions"] = row.get("more", 0)
    ask["notices"] = [*ask.get("notices", []), notice]
