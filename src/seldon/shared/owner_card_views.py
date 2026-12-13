"""C29: project bound offers, living state, and MCP app resources."""

import os
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, unquote

from seldon.lead2.common import chat
from seldon.lead2.common.views import scope_text
from seldon.lead2.pages.walk_page import shot
from seldon.lead2.planning import align_turn
from seldon.lead2.store import SpecStore
from seldon.lead2.walk.engine import release_proposal

from .store import state_path
from . import card_run, model_settings
from .owner_card_text import clean, titled
from .owner_cards import bound, mock, receipt, release, submission
from .states import TERMINAL

URI = "ui://seldon/owner-card-v1"
MIME = "text/html;profile=mcp-app"
PREVIEW = "seldon-preview://mock"
FRAME = "seldon-preview://walk"
BOTH = {"ui": {"visibility": ["model", "app"]}}
MODEL = {"ui": {"visibility": ["model"]}}
PRESENTER = {"ui": {**BOTH["ui"], "resourceUri": URI}}


def offer(store, run, request, item):
    ask, subject, gate = item["ask"], item["subject"], item["gate"]
    kinds = {"B": "plan", "C": "release", "Walk decision": "release", "Mockups": "mockups"}
    kind = ("models" if ask.get("modelSetup") else
            "map" if "alignment" in subject else kinds.get(gate, "questions"))
    groups = [{"id": g["id"], "question": clean(g["question"], store), "recommended": g["default"],
               "options": [{"id": o["id"], "label": clean(o["label"], store),
                            "means": clean(o["means"], store),
                            "estimated": o.get("estimated", False),
                            **{key: o[key] for key in ("note",) if key in o}}
                           for o in g["options"]]
               + ([] if any(o["id"] == "other" for o in g["options"]) else
                  [{"id": "other", "label": "Other", "means": "Your own words"}])} for g in ask["groups"]]
    fields = ("lead2_revision", "plan", "candidate", "walk", "release")
    value = {"version": 1, "run": run, "request": request, "gate": gate, "kind": kind,
             "subject": {key: subject[key] for key in fields if key in subject},
             "proposal": clean(ask.get("proposal", ""), store), "delta": clean(ask.get("delta", ""), store),
             "groups": groups,
             "retained": [{"groupId": row.get("group", row.get("groupId")), "optionId": row["optionId"],
                           **{key: clean(row[key], store) for key in ("label", "text") if row.get(key)}}
                          for row in ask.get("retained", [])]}
    citations = {}
    if kind == "release" and (notes := release(store, subject)):
        value["proposal"] = clean(release_proposal(store, store.read(subject["walk"]), notes), store)
        value["fixable"] = [row["id"] for row in notes["items"] if row["fixable"]]
        citations = {row["id"]: row["citation"] for row in notes["works"]}
    if frames := ask.get("frames"):
        value["frames"] = [{**clean(row, store),
                            "citation": clean(citations.get(row["observation"], row["observation"]), store),
                            "uri": f"{FRAME}/{run}/{request}/{quote(row['id'], safe='')}"}
                           for row in frames]
    for key in ("overview", "priorities", "changes"):
        if ask.get(key):
            value[key] = clean(ask[key], store)
    if prices := ask.get("prices"):
        graph = SpecStore(store, readonly=True).snapshot(subject["lead2_revision"]).graph
        order = store.read(subject["plan"])["build_order"]
        value["prices"] = [{"id": ref, "title": clean(graph.nodes[ref]["story"], store),
                            "delivery": clean(delivery["outcome"], store), **clean(prices[ref], store)}
                           for delivery in order for ref in delivery["stories"]
                           if ref in prices and ref in graph.nodes]
    if kind == "map":
        frame = ({key: ask[key] for key in ("turn", "mapView")} if "turn" in ask
                 else align_turn.read(store, request))
        value.update(clean(frame, store))
        value["overview"] = scope_text(value["turn"])
        value["passage"] = passage(value["turn"])
        value.pop("proposal")
        value.pop("delta")
    if kind == "mockups":
        value["previews"] = {key: (f"{PREVIEW}/{run}/{request}/{quote(key, safe='')}"
                                   if mock(store, item, key) else None)
                             for key in subject["mock_files"]}
        for key, screens in subject.get("mock_screens", {}).items():
            base = f"{PREVIEW}/{run}/{request}/{quote(key, safe='')}"
            value["previews"][key] = [
                {"id": row["id"], "label": clean(row["label"], store),
                 "uri": f"{base}/{quote(row['id'], safe='')}" if row["file"] else None}
                for row in screens
            ]
    if kind == "models":
        setup = store.read(store.cursor().kickoff)["setup"]
        value["modelSetup"] = model_settings.view(store, setup.get("providerCatalog"), refresh=True)
    if gate in {"A", "Stack", "scope", "B", "Review choices"}:
        return titled(value, store, subject.get("lead2_revision"))
    return value


STAGES = {"understand": "Understand", "expand": "Expand", "lock": "Align", "reopen": "Revisit Understand"}


def passage(turn):
    lines = []
    for move in turn["moves"]:
        kind = move["kind"]
        label = {"answer": "Answer", "reflect": "I understood", "propose": "My proposal",
                 "what-if": "What if…", "challenge": "One concern"}[kind]
        lines.append((label, move["text"]))
        if kind == "propose":
            lines.extend([("Benefit", move["payoff"]), ("Cost", move["cost"])])
        if kind == "what-if":
            lines.extend(("", branch) for branch in move["branches"])
        if kind == "challenge":
            lines.extend([("Evidence", move["evidence"]), ("Instead", move["alternative"]), ("Cost", move["cost"])])
    if turn.get("noteEffect"):
        lines.append(("Your note", turn["noteEffect"]["why"]))
    lines.append(("Why" if lines else STAGES[turn["stage"]], turn["reason"]))
    return [(label, text) for label, text in lines if text]


def owner_line(owner):
    parts = []
    for pick in owner["picks"]:
        if pick["group"] == "round" and pick["optionId"] == "other":
            continue
        label = pick["text"] or pick["label"]
        if pick["group"].startswith("idea:"):
            label = pick["question"] + " · " + label
        parts.append(label)
    return " · ".join(filter(None, [*parts, owner["words"]]))


def acknowledgement(receipt):
    if receipt["status"] != "recorded":
        return {"submitted": "Waiting for Seldon to record your reply.",
                "rejected": "That reply was not applied. Review the current choices.",
                "occupied": "Another reply is being recorded. Check state.",
                "stale": "The offer changed. Check state before replying."}[receipt["status"]]
    line = owner_line(receipt["owner"]) if "owner" in receipt else ""
    return " · ".join(filter(None, ["You", "Recorded", line, "Check state for the next step."]))


def conversation(card):
    turn, mapped = card["turn"], card["mapView"]
    lines = ["Seldon · " + STAGES[turn["stage"]], card["overview"]]
    lines.extend(" · ".join(filter(None, pair)) for pair in card["passage"])
    if turn["owner"]["words"]:
        lines.append("You · " + turn["owner"]["words"])
    lines.append(f"Round {turn['round']} · {len(turn['issues'])} open · {len(turn['settled'])} settled")
    lines.append(" · ".join(f"{k.title()} ({len(turn[k])})" for k in ("agreed", "deferred", "open")))
    if not turn["previous"]:
        for role in mapped["roles"]:
            steps = [t["label"] for m in mapped["moments"] for t in mapped["tiles"]
                     if t["role"] == role["id"] and t["moment"] == m["id"]
                     and t["scope"] not in {"later", "out"} and not t.get("pending")]
            if steps:
                lines.append(role["label"] + " · " + " → ".join(steps))
    if turn["stage"] == "lock":
        lines.extend([turn["ambition"], *turn["quality"]])
    lines.extend(turn["outstanding"])
    if not turn["previous"] or turn["stage"] == "lock":
        lines.extend("Out · " + row["label"] for row in mapped["outOfScope"])
        lines.extend(t["scope"].title() + " · " + t["label"] for t in mapped["tiles"]
                     if t["scope"] in {"later", "out"} and not t.get("pending"))
    for g in card["groups"]:
        if g["id"] in turn["visible"]:
            lines.append(g["question"])
            for o in g["options"]:
                if o["id"] != "other":
                    pick = " (my pick)" if o["id"] == g["recommended"] else ""
                    lines.append(f"- {o['label']}{pick} — {o['means']}")
        elif g["id"] == "size" and not turn["previous"]:
            lines.append(f"Estimated {turn['size']['value']} · {turn['size']['reason']}. You can change it.")
    if turn["remaining"]:
        lines.append(f"{len(turn['remaining'])} more open. Ask to see them all.")
    actions = next(g["options"] for g in card["groups"] if g["id"] == "round")
    required = turn["stage"] == "understand" and any(g["id"] in turn["required"] for g in turn["issues"])
    if required:
        lines.append("Send a partial reply, or answer the open questions to confirm and expand.")
    else:
        lines.append(" · ".join(o["label"] for o in actions))
    lines.append("Pick an option or tell me what to change. Blank choices stay unanswered.")
    return "\n".join(filter(None, lines))


def describe(card):
    if "turn" in card:
        return conversation(card)
    if card["kind"] == "models":
        choices = card["modelSetup"]["recommended"]
        return "\n".join([card["delta"], *(f"{role.title()} · {r['provider']} · {r['model']} · {r['effort']}"
                                          for role, r in choices.items()), "Use these models or change them?"])
    lines = [card["gate"], card.get("overview", ""), card["proposal"], card["delta"]]
    for heading, rows in card.get("changes", {}).items():
        lines.extend([heading, *(f"- {row['title']} · {row['text']}" for row in rows)])
    for group in card["groups"]:
        lines.append(group["question"])
        lines.extend(f"- {row['label']}{' · Recommended' if row['id'] == group['recommended'] else ''} — "
                     f"{'Estimate · ' if row.get('estimated') else ''}{row['means']}"
                     for row in group["options"])
    if priorities := card.get("priorities"):
        lines += ["Story | Priority | Reason", "--- | --- | ---",
                  *(f"{row['story']} | {row['priority'].capitalize()} | {row['reason']}"
                    for row in priorities)]
    for price in card.get("prices", []):
        lines.append(f"- {price['title']} · {'Estimate · ' if price['estimated'] else ''}{price['text']}")
    return "\n".join(filter(None, lines))


class Views:
    """Map the chat's local run address to an opaque app handle for this MCP session."""

    def __init__(self, app, opened, refusal):
        self.paths = {}
        self.opened, self.refusal = opened, refusal
        app.resource(URI, mime_type=MIME)(self.html)
        app.resource(f"{PREVIEW}/{{run}}/{{request}}/{{option}}", mime_type="text/html")(self.preview)
        app.resource(f"{PREVIEW}/{{run}}/{{request}}/{{option}}/{{surface}}",
                     mime_type="text/html")(self.screen)
        app.resource(f"{FRAME}/{{run}}/{{request}}/{{frame}}", mime_type="image/png")(self.frame)

    @staticmethod
    def html():
        root = Path(__file__).parent
        html = (root / "owner_card.html").read_text(encoding="utf-8")
        for marker, name in (("tokens", "owner_card_tokens.css"), ("map", "story_map.js"),
                             ("views", "owner_card_views.js")):
            html = html.replace(f"/* owner card {marker} */", (root / name).read_text(encoding="utf-8"))
        return html

    def path(self, run):
        if run.startswith("run-"):
            path = self.paths.get(run)
            if not path or self.handle(path) != run:
                raise self.refusal("Reopen the current offer using state in chat.")
            return path
        return run

    @staticmethod
    def handle(path):
        db = state_path(path)
        try:
            inode = db.stat().st_ino
        except FileNotFoundError:
            inode = 0
        return "run-" + sha256(os.fsencode(path) + str(inode).encode()).hexdigest()

    def state(self, run, request, reply_id):
        path = Path(self.path(run)).resolve()
        with self.opened(path, readonly=True) as store:
            handle = self.handle(path)
            self.paths[handle] = str(path)
            store.db.execute("BEGIN")
            cursor = store.cursor()
            current = cursor.decision if cursor.state not in TERMINAL else None
            current = current or next(iter(chat.background_requests(store)), None)
            target = request or current
            entry = submission(store, target, reply_id) if target else None
            result = {"state": cursor.state, "currentRequest": current}
            fresh = store.read(cursor.kickoff).get("mode") == chat.MODE
            if fresh:
                offers = [(ref, row) for ref, _, row in store.records("decision_request")]
                item = store.read(current) if current else {}
                glance = clean(card_run.glance(store, handle, item, offers), store)
                glance["offerModels"] = item.get("gate") != "Model setup" and bool(
                    store.records("provider_setup"))
                if glance["layout"] == "four":
                    glance["history"] = history(store, offers, current, glance["slot"])
                if item.get("subject", {}).get("alignStage") or glance["stage"] == 1:
                    thread = card_run.thread(store, offers)
                    for row in thread:
                        row["passage"] = passage(row)
                    glance["thread"] = clean(thread, store)
                if glance["stage"] == 1 and cursor.leadPlan:
                    spec = SpecStore(store, readonly=True)
                    if pin := spec.pins().get("A"):
                        ref = store.read(spec.decision("A", pin))["request"]
                        if "alignment" in store.read(ref)["subject"]:
                            revision = item.get("subject", {}).get("lead2_revision") or spec.snapshot().revision
                            frame = align_turn.read(store, ref, plan=cursor.leadPlan, revision=revision)
                            glance["planMap"] = clean(frame["mapView"], store)
                result["living"] = titled(glance, store) if glance["stage"] <= 1 else glance
            if entry:
                result["receipt"] = clean(receipt(store, entry), store)
            if target and target == current:
                item = store.read(target)
                if fresh and "groups" in item.get("ask", {}) and bound(store, item):
                    result["card"] = offer(store, handle, target, item)
            if request and "card" not in result and not entry:
                result["status"] = "stale"
        return result

    def preview(self, run: str, request: str, option: str) -> str:
        with self.opened(self.path(run), readonly=True) as store:
            if store.cursor().decision == request:
                return clean(mock(store, store.read(request), unquote(option)), store)
        return ""

    def screen(self, run: str, request: str, option: str, surface: str) -> str:
        with self.opened(self.path(run), readonly=True) as store:
            if store.cursor().decision == request:
                return clean(mock(store, store.read(request), unquote(option), unquote(surface)), store)
        return ""

    def frame(self, run: str, request: str, frame: str) -> bytes:
        with self.opened(self.path(run), readonly=True) as store:
            if store.cursor().decision == request:
                item = store.read(request)
                for row in item["ask"].get("frames", []):
                    if row["id"] == unquote(frame):
                        entry = store.read(row["observation"])
                        if result := shot(store, entry["artifact"]):
                            if result[0] == item["subject"]["candidate"]:
                                return result[1]
        return b""


def history(store, offers, current, current_slot):
    rows = {}
    for ref, item in offers:
        gate = item["gate"]
        if ref != current and (entry := submission(store, ref)):
            index = card_run.slot(entry[1].get("state", ""), gate)
            saved = clean(receipt(store, entry), store)
            if index <= current_slot and saved["status"] == "recorded":
                rows[index] = {"slot": index, "gate": gate, "receipt": saved,
                               "summary": clean(item["ask"].get("proposal", ""), store)}
    if current_slot > 2 and any(row["next"] == "L2-READY" for _, _, row in store.records("transition")):
        rows[2] = {"slot": 2, "gate": "Build", "receipt": None}
    if 0 in rows:
        spec = SpecStore(store, readonly=True)
        if pin := spec.pins().get("A"):
            ref = store.read(spec.decision("A", pin))["request"]
            if "alignment" in store.read(ref)["subject"]:
                rows[0]["vision"] = clean(align_turn.read(store, ref), store)
                rows[0]["summary"] = clean(store.read(ref)["ask"]["proposal"], store)
    if 0 in rows and (looks := store.records("lead2_approved_mock")):
        label = clean(looks[-1][2]["label"], store)
        rows[0]["look"] = label
        rows[0]["summary"] = f"Chosen look · {label}\n\n" + rows[0]["summary"]
    return [rows[key] for key in sorted(rows)]
