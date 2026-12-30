"""C6/C9/C20. Draw stories against one offered revision. Never edit the plan."""

from collections import defaultdict

from seldon.lead2.common import chat, inbox
from seldon.lead2.store import SpecStore
from seldon.shared.answers import Mismatch
from seldon.shared.schema import OPTION, REFS, TEXT, array, obj

from . import align_turn


STRING = {"type": "string"}
STEP = obj(when=TEXT, chapter=STRING, uses=REFS, say=TEXT, app=TEXT, to=STRING, tell=STRING,
           set=array(obj(hold=TEXT, value=TEXT)), ifs=array(obj(q=TEXT, answer=STRING, gap=STRING)),
           **{"from": STRING})
LINK = obj(to=TEXT, many={"type": "boolean"}, says=TEXT, open=STRING, **{"from": TEXT})
CAST = array(obj(id=TEXT, name=TEXT, role=TEXT))
STORY = obj(people=CAST, steps=array(STEP, 1))
MOMENTS = array(obj(feature=TEXT, chapter=STRING, person=TEXT, say=TEXT))
EXTRAS = array(obj(note=TEXT, title=TEXT, people=CAST, steps=array(STEP, 1)))
GAPS = array(obj(id=TEXT, quote=TEXT, question=TEXT, options=array(OPTION)))
FEATURES = "Features by ID (users, part, scope, behaviour)"


def preview_schema(large):
    first = STORY if large else obj(**STORY["properties"], moments=MOMENTS)
    return obj(reason=TEXT, holds=array(obj(id=TEXT, name=TEXT, remembers=TEXT, belongs=STRING)),
               links=array(LINK), a_to_z=first, joining_later=STORY, extras=EXTRAS, gaps=GAPS,
               areas=array(obj(label=TEXT, parts=REFS)))


MOMENT_GUIDE = """For each remaining feature, give one moment in its natural A to Z chapter.
Use the exact chapter title and person ID. In say, use the person's name and at most 11 plain
words for a concrete action. Use each remaining feature ID exactly once."""

PAIR = """Show how the plan works, without screens. Include everyone in these two stories:
A to Z: start empty and reach the real goal, however many steps it takes.
Play the main line only. Include everyone in A to Z. Give each chapter a distinct title.
Joining later: open or import that same work months later. Find one item among many, handle
changes and parallel edits where relevant. For solo use, return after a long break or on a new device.
Name what the app keeps in plain words, explaining unfamiliar terms in remembers. Aim for 8 holds.
Include indirect ownership through parents. Name both things in each link sentence.
belongs = parent ID, "alone" if independent, "" if unknown. Links mean used to make (many for plural).
Group supplied part IDs once each into up to six areas, otherwise []."""

GUIDE = """Extras: one per owner note explicitly asking to see another story. Cite its note ID.
Show only planned behaviour. Keep illustrative details distinct from decisions.
Use short chapters of 2–3 steps for long stories. Give people names and supplied IDs. Use realistic
counts and physical actions. Set opening values, then update every affected value, including parent
totals and pending actions when completed. List the feature IDs used
per step. Empty string for no person, notification, chapter or reference.
Try two what-ifs by combining rules at the same step. Walk through the actions as another person
or an outsider. What could they do that only someone else should be able to do? What does the step
rely on that nobody supplied, such as equipment on site? Check the whole plan and the owner's
answers first. Answer settled cases. Never invent a need or reopen an exclusion.
Leave delegated choices with the person responsible.
For each genuinely open choice quote the closest plan text verbatim and ask only what it leaves
undecided. Reference its gap ID in gap (answer empty) or link open. Skip earlier questions.
Keep at most two real gaps, most consequential first. Give each two options with consequences, your pick first.
The card marks your pick. Write only the action in label and the consequence in means.
Aim for plain words: title 5, chapter/when 3, role 2, say 12, app 7, value 4, tell 6, q 10,
answer/question 12, remembers 8. Explain your choices in reason."""


def parts(tree):
    return {f"part{i}": part for i, part in enumerate(p for a in tree for p in a["parts"])}


def regroup(tree, areas):
    if not areas:
        return tree
    items = parts(tree)
    keys = [key for area in areas for key in area["parts"]]
    if len(areas) > 6 or len(keys) != len(items) or set(keys) != items.keys():
        return tree
    return [dict(id=f"area{i}", label=a["label"], change="", parts=[items[k] for k in a["parts"]])
            for i, a in enumerate(areas) if a["parts"]]


def brief(store, request, revision, plan, notes, prior):
    mapped = align_turn.read(store, request, plan=plan, revision=revision)
    turn, view = mapped["turn"], mapped["mapView"]
    graph = SpecStore(store, readonly=True).snapshot(revision).graph
    people = {f"p{i}": ref for i, ref in enumerate(
        key for key, node in graph.nodes.items() if node["kind"] == "person")}
    roles = {ref: key for key, ref in people.items()}
    actors = defaultdict(list)
    for source, target in graph.links:
        if source in roles:
            actors[target].append(roles[source])
    stories = {graph.story_keys[ref]: ref for ref in view["stories"]}
    tree = view["tree"]
    homes = {child["id"]: part["label"] for part in parts(tree).values()
             for child in part["children"] if child["kind"] == "story"}
    groups = {}
    if len(parts(tree)) > 6 and (len(tree) > 6 or not all(a["id"] and a["label"] for a in tree)):
        groups = {key: part["label"] for key, part in parts(tree).items()}
    asked = [g["question"] for _, _, row in store.records("decision_request")
             for g in row["ask"].get("groups", []) if g["id"].startswith(("q", "gap:", "day:"))]
    for _, _, row in store.records(RECORD):
        asked.extend(h["open"] for h in row.get("holds", []) if h.get("open"))
        asked.extend(link["open"] for link in row.get("links", []) if link["open"])
        asked.extend(case["gap"] for walk in row.get("walks", []) for step in walk["steps"]
                     for case in step["ifs"] if case["gap"])
    facts = {
        "Purpose": turn["ambition"], "Scope": turn["inScope"],
        "Outside scope": view["outOfScope"], "Deferred": turn["deferred"], "Quality": turn["quality"],
        "People": {key: graph.nodes[ref]["role"] for key, ref in people.items()},
        FEATURES: {
            key: [actors[ref], homes.get(ref, ""), s["scope"], s["story"]]
            for key, ref in stories.items() if (s := view["stories"][ref])},
        "Owner directions": [n["words"] for n in graph.nodes.values() if n["kind"] == "dream"],
        "Required outcomes": [[n["action"], n["result"], n["not_met_if"]]
                              for n in graph.nodes.values() if n["kind"] == "promise"],
        "Checks": [[n["action"], n["expected"]] for n in graph.nodes.values() if n["kind"] == "check"],
        "Contracts": [n["contract"] for n in graph.nodes.values() if n["kind"] == "interface"],
        "Parts to group": groups,
    }
    settled = list(turn["agreed"])
    settled.extend(n["decision"] + " · " + n["words"] for n in graph.nodes.values() if n.get("owner_choice"))
    if plan:
        row = store.read(plan)
        facts["builds"] = [w["outcome"] for w in row["build_order"]]
        facts["Deferred"] = [*facts["Deferred"], *row.get("later_ideas", [])]
        settled.extend(row.get("choices", []))
        for _, _, look in reversed(store.records("lead2_approved_mock")):
            offer = store.read(store.read(look["source"])["request"])
            if offer["subject"]["lead2_revision"] < revision:
                asked.extend(g["question"] for g in offer["ask"]["groups"] if g["id"] == "mockup")
                settled.append("Approved visual direction · " + look["label"])
                break
    # Draft alternatives and settled answers are context, never evidence of an open choice.
    evidence = tuple(plan_text(facts))
    facts["Design context (may include unchosen alternatives)"] = [
        dict(decision=n["decision"], words=n.get("words", ""))
        for n in graph.nodes.values() if n["kind"] == "design" and not n.get("owner_choice")]
    facts["Settled"] = list(dict.fromkeys(settled))
    facts["Earlier questions, do not repeat"] = list(dict.fromkeys(asked))
    facts[inbox.INPUT] = notes
    large = len(stories) > 24
    prompt, schema = PAIR, preview_schema(large)
    if not large:
        prompt += "\nRemaining features are those not used in A to Z steps. " + MOMENT_GUIDE
    if prior:
        facts["Existing holds"] = prior["holds"]
        facts["Examples so far"] = [s["say"] for s in prior["walks"][0]["steps"]]
        prompt = "Use existing holds for extras. Return empty lists if none requested."
        schema = obj(reason=TEXT, extras=EXTRAS, gaps=GAPS)
    question = dict(kind="LEAD2-PREVIEW", prompt=prompt + "\n" + GUIDE,
                    facts=facts, schema=obj(answer=schema),
                    execution={}, renderContext={}, examples=[dict(when="<moment>", say="<person and action>",
                    app="<visible result>", set=[dict(hold="<id>", value="<updated value>")])])
    return question, (people, stories, homes, tree, asked, evidence, notes, prior)


def remaining(question, walk):
    played = {key for step in walk["steps"] for key in step["uses"]}
    features = {k: v for k, v in question["facts"][FEATURES].items() if k not in played}
    if not features:
        return
    facts = {"A to Z": [[step["chapter"], step["say"]] for step in walk["steps"]],
             "People": walk["people"], "Remaining features": features}
    return dict(kind="LEAD2-PREVIEW", prompt=MOMENT_GUIDE, facts=facts, execution={}, renderContext={},
                schema=obj(answer=obj(reason=TEXT, moments=MOMENTS)),
                examples=[dict(feature="<feature ID>", chapter="<chapter>", person="<person ID>",
                               say="<person and action>")])


def place_moments(walk, rows, stories):
    cast = {p["id"] for p in walk["people"]}
    chapters = {}
    available = set(stories.values())
    for index, step in enumerate(walk["steps"]):
        chapters.setdefault(step["chapter"], index)
        available.difference_update(step["uses"])
    moments = []
    for row in rows:
        ref = stories.get(row["feature"])
        chapter = chapters.get(row["chapter"])
        if (ref in available and chapter is not None and row["person"] in cast
                and 0 < len(row["say"].split()) <= 11):
            moments.append(dict(row, feature=ref, chapter=chapter))
            available.remove(ref)
    walk.update(moments=moments, missing=sorted(available))


def plan_text(value):
    if isinstance(value, str):
        yield " ".join(value.split())
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from plan_text(item)


def unplaced(answer):
    known = {h["id"] for h in answer["holds"]}
    connected = {key for link in answer["links"]
                 if link["from"] in known and link["to"] in known for key in (link["from"], link["to"])}
    return [h for h in answer["holds"] if h["id"] not in connected and h["belongs"] != "alone"
            and (h["belongs"] not in known or h["belongs"] == h["id"])]


def check_ownership():
    asked = False

    def check(answer):
        nonlocal asked
        if "holds" in answer and not asked and (missing := unplaced(answer)):
            asked = True
            names = ", ".join(h["name"] for h in missing)
            raise Mismatch("holds", f"What owns these, or does each stand alone? {names}. "
                           "Set belongs to its parent ID, alone, or leave empty if genuinely undecided.")

    return check


def bind(answer, people, stories, homes, tree, asked, evidence, notes, prior):
    holds = {h["id"]: dict(h) for h in (prior or answer)["holds"]}
    seen = {q.strip().casefold() for q in asked}
    gaps = {g["id"]: g for g in answer["gaps"] if g["question"].strip().casefold() not in seen
            and (quote := " ".join(g["quote"].split())) and any(quote in text for text in evidence)}
    used = set()

    def gap(key):
        if key in gaps:
            used.add(key)
            return gaps[key]["question"]

    links = prior["links"] if prior else [
        {**link, "open": gap(link["open"])} for link in answer["links"]
        if link["from"] in holds and link["to"] in holds]
    walks = list(prior["walks"]) if prior else []
    incoming = [] if prior else [("A to Z", answer["a_to_z"]), ("Joining later", answer["joining_later"])]
    requested = set(notes)
    for extra in answer["extras"]:
        if extra["note"] in requested:
            requested.remove(extra["note"])
            incoming.append((extra["title"], extra))
    for title, walk in incoming:
        cast = {p["id"]: {**p, "person": people.get(p["id"])} for p in walk["people"]}
        steps = []
        for step in walk["steps"]:
            uses = list(dict.fromkeys(stories[key] for key in step["uses"] if key in stories))
            changes = {v["hold"]: v["value"] for v in step["set"] if v["hold"] in holds}
            cases = []
            for case in step["ifs"]:
                missing = gap(case["gap"])
                if missing or case["answer"]:
                    cases.append(dict(q=case["q"], gap=missing, answer=None if missing else case["answer"]))
            actors = {key: step[key] if step[key] in cast else None for key in ("from", "to")}
            part = next((homes[ref] for ref in uses if ref in homes), "")
            steps.append(dict(step, **actors, uses=uses, part=part, set=changes, ifs=cases))
        walks.append(dict(title=title, people=list(cast.values()), steps=steps))
    if not prior:
        place_moments(walks[0], answer["a_to_z"].get("moments", []), stories)
    groups = list(prior["groups"]) if prior else []
    count = len(groups) + prior["more"] if prior else 0
    for h in unplaced(answer) if not prior else []:
        title = f"What does {h['name']} belong to?"
        if title.casefold() not in seen:
            seen.add(title.casefold())
            holds[h["id"]]["open"] = title
            count += 1
    for key, row in gaps.items():
        title = row["question"].strip()
        if key not in used or title.casefold() in seen:
            continue
        seen.add(title.casefold())
        count += 1
        options = [dict(id=f"o{i}", **o) for i, o in enumerate(row["options"], 1)]
        if len(options) >= 2 and len(groups) < 3:
            group = f"day:{next(iter(notes))}:{key}" if prior else f"day:{key}"
            groups.append(chat.group(group, title, options))
    areas = (prior or answer)["areas"] if len(parts(tree)) > 6 else []
    return dict(state="ready", holds=list(holds.values()), links=links, walks=walks,
                areas=areas if regroup(tree, areas) is not tree else [], groups=groups,
                more=count - len(groups))


RECORD = "lead2_story_preview"
