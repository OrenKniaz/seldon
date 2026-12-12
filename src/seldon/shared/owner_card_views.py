"""C29: project bound offers, living state, and MCP app resources."""

import os
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, unquote

from seldon.lead2.common import chat
from seldon.lead2.pages.walk_page import shot
from seldon.lead2.planning import dream_map
from seldon.lead2.store import SpecStore
from seldon.lead2.walk.engine import release_proposal

from .store import state_path
from . import card_run, model_settings
from .owner_card_text import clean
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
            "map" if ask.get("map", {}).get("roles") else kinds.get(gate, "questions"))
    groups = [{"id": g["id"], "question": clean(g["question"], store), "recommended": g["default"],
               "options": [{"id": o["id"], "label": clean(o["label"], store),
                            "means": clean(o["means"], store),
                            "estimated": o.get("estimated", False),
                            **{key: o[key] for key in ("note", "recommendAfterReview") if key in o}}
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
    if priorities := ask.get("priorities"):
        value["priorities"] = clean(priorities, store)
    if prices := ask.get("prices"):
        graph = SpecStore(store, readonly=True).snapshot(subject["lead2_revision"]).graph
        order = store.read(subject["plan"])["build_order"]
        value["prices"] = [{"id": ref, "title": clean(graph.nodes[ref]["story"], store),
                            "delivery": clean(delivery["outcome"], store), **clean(prices[ref], store)}
                           for delivery in order for ref in delivery["stories"]
                           if ref in prices and ref in graph.nodes]
    if kind == "map":
        mapped = clean(ask["map"], store)
        scope_label = "Outside this tranche" if subject.get("alignStage") else "Not in this dream"
        value["map"] = {**mapped, "scopeLabel": scope_label, "grid": dream_map.svg(mapped),
                        "rows": {row["id"]: dream_map.svg(mapped, row["id"]) for row in mapped["roles"]}}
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
    return value


def describe(card):
    lines = [f"{card['gate']} · request {card['request']}", card["proposal"], card["delta"]]
    for group in card["groups"]:
        lines.append(group["question"])
        lines.extend(f"- {row['label']} ({group['id']}/{row['id']}): "
                     f"{'Estimate · ' if row.get('estimated') else ''}{row['means']}"
                     for row in group["options"])
    if mapped := card.get("map"):
        roles = {row["id"]: row["label"] for row in mapped["roles"]}
        moments = {row["id"]: row["label"] for row in mapped["moments"]}
        for row in [*mapped["tiles"], *mapped["gaps"]]:
            lines.append(f"- {roles[row['role']]} · {moments[row['moment']]} · {row['label']}")
        lines.extend(f"- Handoff · {row['label']}" for row in mapped["links"])
        lines.extend(f"- {mapped['scopeLabel']} · {row['label']}" for row in mapped["outOfScope"])
    if priorities := card.get("priorities"):
        lines += ["Story | Priority | Reason", "--- | --- | ---",
                  *(f"{row['story']} ({row['id']}) | {row['priority'].capitalize()} | {row['reason']}"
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
        for marker, name in (("tokens", "owner_card_tokens.css"), ("views", "owner_card_views.js")):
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
                result["living"] = glance
            if entry:
                result["receipt"] = receipt(store, entry)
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
            saved = receipt(store, entry)
            if index <= current_slot and saved["status"] == "recorded":
                rows[index] = {"slot": index, "gate": gate, "receipt": saved,
                               "summary": clean(item["ask"].get("proposal", ""), store)}
    if current_slot > 2 and any(row["next"] == "L2-READY" for _, _, row in store.records("transition")):
        rows[2] = {"slot": 2, "gate": "Build", "receipt": None}
    if 0 in rows and (looks := store.records("lead2_approved_mock")):
        label = clean(looks[-1][2]["label"], store)
        rows[0]["summary"] = f"Chosen look · {label}\n\n" + rows[0]["summary"]
    return [rows[key] for key in sorted(rows)]
