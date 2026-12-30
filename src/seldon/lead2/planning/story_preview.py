"""C6/C9/C20. Draw an example day against one offered revision. Never edit the plan."""

from collections import defaultdict

from seldon.lead2.common import chat
from seldon.lead2.store import SpecStore
from seldon.shared.answers import Mismatch
from seldon.shared.schema import OPTION, REFS, TEXT, array, obj

from . import align_turn


STRING = {"type": "string"}
STEP = obj(when=TEXT, chapter=STRING, uses=REFS, say=TEXT, app=TEXT, to=STRING, tell=STRING,
           set=array(obj(hold=TEXT, value=TEXT)), ifs=array(obj(q=TEXT, answer=STRING, gap=STRING)),
           **{"from": STRING})
LINK = obj(to=TEXT, many={"type": "boolean"}, says=TEXT, open=STRING, **{"from": TEXT})
DAY = obj(reason=TEXT, holds=array(obj(id=TEXT, name=TEXT, remembers=TEXT, belongs=STRING)), links=array(LINK),
          walks=array(obj(title=TEXT, people=array(obj(id=TEXT, name=TEXT, role=TEXT)),
                          steps=array(STEP, 1)), 1),
          gaps=array(obj(id=TEXT, question=TEXT, options=array(OPTION))),
          areas=array(obj(label=TEXT, parts=REFS)))

GUIDE = """What would an ordinary busy day with this plan be like? Show behaviour, no screens.
Write a walk for each main user after months of use. Give people example names and their supplied
IDs. Follow a goal end to end, including the first use and returning to existing work. Show others
joining or working in parallel where relevant. Aim for 5–8 steps, with plausible counts, a backlog
and repeated work. Cover a longer goal in chapters.
For a long day, give each stretch a short chapter name. Otherwise use an empty chapter.
List all supplied small story handles each step uses, or [] if none. From and to are people IDs. Empty string means no match,
an automatic action or no notification. Show opening values, then only what changes. Keep totals
consistent and identify the item in each value. Include the physical work around each action.
Aim for 8 holds or fewer. Use the owner's terms or explain unfamiliar names in remembers.
Set belongs to the ID of the containing thing, "alone" if independent, or "" if undecided.
Use links for what is used to make what, not ownership. Set many for a plural target.
Try two what-ifs per step. Explore doing it by hand, choosing among many, interruptions and tomorrow.
Answer only from an actual decision. Otherwise leave answer empty and reference a gap ID. Question
assumed quantities too, using open on links. Leave unused references empty. Keep examples distinct
from commitments. Never reopen settled choices or repeat earlier questions even in different words.
Before listing a gap, check scope, owner words, agreements and outcomes. If decided, answer it.
List distinct new gaps once in importance order, reusing IDs across steps and links. For the top
three give two concrete options each, recommendation first with consequences. Use [] for the rest.
Aim for short plain words. Title 5 words, when 3, role 2, say 12, app 7, value 4, tell 6, q 10,
answer or question 12, remembers 8. Explain in reason why these are the important choices.
If parts to group are supplied, place each part ID once in up to six named areas. Otherwise areas []."""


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


def brief(store, request, revision, plan):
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
        "Purpose": turn["ambition"], "Scope": turn["inScope"], "Settled": turn["agreed"],
        "Earlier questions, do not repeat": list(dict.fromkeys(asked)),
        "People": {key: graph.nodes[ref]["role"] for key, ref in people.items()},
        "Stories by ID (users, part, scope, behaviour)": {
            key: [actors[ref], homes.get(ref, ""), s["scope"], s["story"]]
            for key, ref in stories.items() if (s := view["stories"][ref])},
        "Owner directions": [n["words"] for n in graph.nodes.values() if n["kind"] == "dream"],
        "Agreements": [n["decision"] for n in graph.nodes.values() if n["kind"] == "design"],
        "Required outcomes": [n["result"] for n in graph.nodes.values() if n["kind"] == "promise"],
        "Parts to group": groups,
    }
    if plan:
        row = store.read(plan)
        facts.update(choices=row.get("choices", []), builds=[w["outcome"] for w in row["build_order"]])
    question = dict(kind="LEAD2-PREVIEW", prompt=GUIDE, facts=facts, schema=obj(answer=DAY),
                    execution={}, renderContext={}, examples=[dict(when="Closing", say="Jo checks 18 returns.",
                    app="Flags two overdue loans", set=[dict(hold="loans", value="2 late")])])
    return question, (people, stories, homes, tree, asked)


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
        if not asked and (missing := unplaced(answer)):
            asked = True
            names = ", ".join(h["name"] for h in missing)
            raise Mismatch("holds", f"What owns these, or does each stand alone? {names}. "
                           "Set belongs to its parent ID, alone, or leave empty if genuinely undecided.")

    return check


def bind(answer, people, stories, homes, tree, asked):
    holds = {h["id"]: dict(h) for h in answer["holds"]}
    seen = {q.strip().casefold() for q in asked}
    gaps = {g["id"]: g for g in answer["gaps"] if g["question"].strip().casefold() not in seen}
    used = set()

    def gap(key):
        if key in gaps:
            used.add(key)
            return gaps[key]["question"]

    links = [{**link, "open": gap(link["open"])} for link in answer["links"]
             if link["from"] in holds and link["to"] in holds]
    walks = []
    for walk in answer["walks"]:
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
        walks.append(dict(title=walk["title"], people=list(cast.values()), steps=steps))
    groups = []
    count = 0
    for h in unplaced(answer):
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
            groups.append(chat.group(f"day:{key}", title, options))
    areas = answer["areas"] if len(parts(tree)) > 6 else []
    return dict(state="ready", holds=list(holds.values()), links=links, walks=walks,
                areas=areas if regroup(tree, areas) is not tree else [], groups=groups,
                more=count - len(groups))


RECORD = "lead2_story_preview"
