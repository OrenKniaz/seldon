"""C29: project bound offers, living state, and MCP app resources."""

import os
import re
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, unquote

from seldon.lead2.common import chat, inbox
from seldon.lead2.common.priorities import overrides, story_codes
from seldon.lead2.common.views import SPEC_COMPARISON, decision_view, scope_text
from seldon.lead2.pages.walk_page import shot
from seldon.lead2.planning import align_turn, skeleton
from seldon.lead2.store import SpecStore
from seldon.lead2.walk.engine import release_summary

from .store import state_path
from . import approval_card, card_run, model_settings, owner_cards
from .owner_card_text import clean, titled
from .owner_cards import bound, coded_groups, mock, receipt, release, submission

URI = "ui://seldon/owner-card-v1"
MIME = "text/html;profile=mcp-app"
PLAN_GATES = {"Stack", "Review choices", "B", "scope"}
PREVIEW = "seldon-preview://mock"
FRAME = "seldon-preview://walk"
BOTH = {"ui": {"visibility": ["model", "app"]}}
MODEL = {"ui": {"visibility": ["model"]}}
PRESENTER = {"ui": {**BOTH["ui"], "resourceUri": URI}}


def plan_map(store, subject):
    spec = SpecStore(store, readonly=True)
    if pin := spec.pins().get("A"):
        request = store.read(spec.decision("A", pin))["request"]
        if "alignment" in store.read(request)["subject"]:
            revision = subject.get("lead2_revision") or spec.snapshot().revision
            plan = subject.get("plan") or store.cursor().leadPlan
            return align_turn.read(store, request, plan=plan, revision=revision)["mapView"]


def add_outline(store, value, mapped):
    if not mapped or not mapped["tree"]:
        return
    vision = store.cursor().vision
    name = store.read(vision)["answer"].get("product_name") if vision else None
    title = clean(name or "Your idea", store)
    tree = mapped["tree"]
    value["outline"] = skeleton.outline(title, tree)
    if len(value["outline"].splitlines()) > 40:
        value["shortOutline"] = skeleton.outline(title, tree, fold=True)


def plan_outline(store, subject):
    value = {}
    add_outline(store, value, titled(clean(plan_map(store, subject), store), store))
    return value.get("shortOutline") or value.get("outline")


def offer(store, run, request, item, *, detail=True, planned=None):
    ask, subject, gate = item["ask"], item["subject"], item["gate"]
    kinds = {"B": "plan", "C": "release", "Walk decision": "release", "Mockups": "mockups"}
    kind = ("models" if ask.get("modelSetup") else
            "map" if "alignment" in subject else kinds.get(gate, "questions"))
    groups = [{"id": g["id"], "question": clean(g["question"], store), "recommended": g["default"],
               "options": [{**{k: o[k] for k in ("id", "code", "note") if k in o},
                            "label": clean(o["label"], store), "means": clean(o["means"], store),
                            "estimated": o.get("estimated", False)} for o in options]}
              for g, options in coded_groups(ask["groups"])]
    fields = ("lead2_revision", "plan", "candidate", "walk", "release", "scope_review")
    value = {"version": 1, "run": run, "request": request, "gate": gate, "kind": kind,
             "subject": {key: subject[key] for key in fields if key in subject},
             "proposal": clean(ask.get("proposal", ""), store), "delta": clean(ask.get("delta", ""), store),
             "groups": groups,
             "retained": [{"groupId": row.get("group", row.get("groupId")), "optionId": row["optionId"],
                           **({"label": clean(row["label"], store)} if row.get("label") else {}),
                           **({"text": row["text"]} if row.get("text") else {})}
                          for row in ask.get("retained", [])]}
    citations = {}
    if kind == "release" and (notes := release(store, subject)):
        summary = release_summary(store, store.read(subject["walk"]), notes, detail=detail,
                                  findings=ask.get("scopeFindings", ()))
        value.update(clean(summary, store))
        if any(o["id"] == chat.REVISE for g in groups if g["id"] == chat.ROUND for o in g["options"]):
            labels = {row["id"]: row["symptom"] or row["text"] for row in notes["items"] if row["fixable"]}
            value["fixable"] = list(labels)
            value["fixLabels"] = clean(labels, store)
        citations = {row["id"]: row["citation"] for row in notes["works"]}
    if frames := ask.get("frames"):
        value["frames"] = [{**clean(row, store),
                            "citation": clean(citations.get(row["observation"], row["observation"]), store),
                            "uri": f"{FRAME}/{run}/{request}/{quote(row['id'], safe='')}"}
                           for row in frames]
    for key in ("overview", "priorities", "changes", "notices", "storyState"):
        if key not in value and ask.get(key):
            value[key] = clean(ask[key], store)
    if gate == "scope" or gate == "B" and not chat.legacy_b(item):
        summary = clean(decision_view(store, item), store)
        if gate == "scope":
            value.pop("notices", None)
        value["overview"] = "\n".join(filter(None, (value.get("overview"), summary)))
    pending = inbox.pending_rows(store, request)
    if pending:
        changes = value.setdefault("changes", {})
        changes[inbox.HEADING] = [*changes.get(inbox.HEADING, ()), *pending]
    if rows := value.get("priorities"):
        picked = overrides(ask, {row["group"]: row for row in ask["retained"]})
        change = next(o for g in groups if g["id"] == "priorities" for o in g["options"] if o["id"] == "change")
        change["means"] = (f"Say {change['code']} + feature codes, for example {change['code']} + 1M. "
                           "M = Must, S = Should, N = Nice. Approve separately.")
        value["priorityGuide"] = [change["means"]]
        for row, options in story_codes(rows):
            row["selected"] = picked.get(row["id"], "")
            row["codes"] = " / ".join(options)
            current = row["selected"] or row["priority"]
            value["priorityGuide"].append(f"{row['story']} · {current} · {row['codes']}")
    if prices := ask.get("prices"):
        graph = SpecStore(store, readonly=True).snapshot(subject["lead2_revision"]).graph
        order = store.read(subject["plan"])["build_order"]
        value["prices"] = [{"id": ref, "title": clean(graph.nodes[ref]["story"], store),
                            "delivery": clean(delivery["outcome"], store), **clean(prices[ref], store)}
                           for delivery in order for ref in delivery["stories"]
                           if ref in prices and ref in graph.nodes]
    if kind == "map":
        frame = ({key: ask[key] for key in ("turn", "mapView")} if "turn" in ask
                 else align_turn.read(store, request, offer=item))
        value.update(clean(frame, store))
        value["overview"] = scope_text(value["turn"])
        turn = value["turn"]
        opening = not turn["previous"] and "handoff" in store.read(store.cursor().kickoff)
        if opening:
            value.setdefault("notices", []).insert(0, turn["reason"])
        value["passage"] = passage(turn, include_reason=not opening)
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
        value["modelSetup"] = ask["modelSetup"]
        # Custom choices already have a picker and a chat tool. A generic note cannot configure roles.
        groups[0]["options"] = [o for o in groups[0]["options"] if o["id"] != "other"]
    if gate == "A" or gate in PLAN_GATES:
        value = titled(value, store, subject.get("lead2_revision"))
        if pages := ask.get("projectPages"):
            value.setdefault("changes", {})["Project pages to commit on approval"] = [
                dict(title=path, summary="View Markdown", text=clean(text, store), markdown=True)
                for path, text in pages.items()]
    mapped = value.get("mapView") or planned
    if not mapped and gate in PLAN_GATES:
        mapped = titled(clean(plan_map(store, subject), store), store)
    add_outline(store, value, mapped)
    if mapped and (gate == "B" and not chat.legacy_b(item) or subject.get("alignStage") == "lock"):
        brief = approval_card.summary(store, request, item, mapped, value.get("turn"))
        if value.get("priorities") and not any("count" in row for row in brief["features"]):
            guide = {row["id"]: line for row, line in zip(value["priorities"], value["priorityGuide"][1:], strict=True)}
            for row in brief["features"]:
                if row["id"] in guide:
                    row["chat"] = guide[row["id"]]
        actions = next(g["options"] for g in value["groups"] if g["id"] == "round")
        if gate == "A":
            # Saved offers predate plain labels. Keep their option IDs and codes intact.
            for option in actions:
                if option["id"] in {"approve", "approve-note"}:
                    option["label"] = brief["yes"] + (" + a note" if option["id"] == "approve-note" else "")
        for group in value["groups"]:
            if group["id"].startswith("day:"):
                pick = next(o for o in group["options"] if o["id"] == group["recommended"])
                pick["label"] = re.sub(r"(?i)\s*[-—·]\s*recommended$", "", pick["label"])
            for option in group["options"]:
                reason = re.sub(r"(?i)^recommended:\s*", "", option["means"]).strip()
                option["means"] = reason[:1].upper() + reason[1:]
        brief["actions"] = [
            o["code"] + (" " + (o["label"] if gate == "A" else "Approve")
                         if o["id"] == "approve" else " + words Change something")
            for o in actions if o["id"] in {"approve", "revise"}]
        if inbox.HEADING in value.get("changes", {}):
            notes = inbox.since_card(store, subject["lead2_revision"], subject.get("plan"), {}, (),
                                     request=request)
            brief["notes"] = dict(heading=inbox.HEADING, rows=[
                dict(words=row["title"], result=row.get("effect", row["summary"]))
                for row in [*notes, *pending]])
        for row in value.get("changes", {}).get("Earlier acceptance changes — decide separately", []):
            brief["risks"].append(row["title"] + " · " + row["summary"])
        value["approval"] = brief
    return value


STAGES = {"understand": "Understand", "expand": "Expand", "lock": "Align", "reopen": "Revisit Understand"}


def passage(turn, *, include_reason=True):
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
    if count := turn.get("unlinked"):
        lines.append(("", "One of your sentences is not linked yet." if count == 1 else
                      f"{count} of your sentences are not linked yet."))
    if include_reason:
        lines.append(("Why" if lines else STAGES[turn["stage"]], turn["reason"]))
    return [(label, text) for label, text in lines if text]


def owner_line(owner):
    parts = []
    for pick in owner["picks"]:
        if pick["group"] == "round" and pick["optionId"] == "other":
            continue
        label = pick["text"] if pick["optionId"] == "other" else pick["label"]
        if pick["text"] and pick["optionId"] != "other":
            label += " · " + pick["text"]
        if pick["group"].startswith("idea:"):
            label = pick["question"] + " · " + label
        parts.append(label)
    return " · ".join(filter(None, [*parts, owner["words"]]))


def acknowledgement(receipt):
    line = owner_line(receipt["owner"]) if "owner" in receipt else ""
    return " · ".join(filter(None, [receipt["message"], line]))


def conversation(card):
    turn, mapped = card["turn"], card["mapView"]
    lines = ["Seldon · " + STAGES[turn["stage"]], *card.get("notices", []), card["overview"]]
    if rows := card.get("changes", {}).get(inbox.HEADING):
        lines.extend([inbox.HEADING, *(r["title"] + " · " + r["summary"] for r in rows)])
    lines.extend(" · ".join(filter(None, pair)) for pair in card["passage"])
    if owner := owner_line(turn["owner"]):
        lines.append("You · " + owner)
    lines.append(f"Vision · Round {turn['round']} · {len(turn['issues'])} open · {len(turn['settled'])} settled")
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


def model_overview(card):
    if message := card["modelSetup"].get("signIn"):
        return message
    return "\n".join([card["delta"], *model_settings.summary(card["modelSetup"]),
                      "For other choices, say “change models” in chat."])


def compact(card):
    """Only the current choices. The widget requests the map and history after connecting."""
    fields = ("run", "request", "gate", "kind", "fixable", "notices", "priorityGuide", "preview", "storyState")
    result = {k: card[k] for k in fields if k in card}
    result["compact"] = True
    if "approval" in card:
        result["approval"] = card["approval"]
    if "outline" in card:
        result["outline"] = card.get("shortOutline", card["outline"])
    if card.get("changes"):
        result["changes"] = {title: [dict(title=r["title"], summary=r["summary"]) for r in rows]
                             for title, rows in card["changes"].items() if title != SPEC_COMPARISON
                             and not (card["subject"].get("scope_review") and title == inbox.HEADING)}
    if card["gate"] in {"scope", "B"} and card.get("overview"):
        result["overview"] = card["overview"]
    if card["gate"] == "Stack":
        result["overview"] = card["delta"]
    if card["kind"] == "models":
        result["overview"] = model_overview(card)
    consequences = card["gate"] == "Repeated work"
    ideas = {i["id"]: i["story"] for i in card.get("mapView", {}).get("ideas", [])}
    result["groups"] = [
        {**group, "options": [{k: o[k] for k in ("id", "label", "code", "note") if k in o} |
                              ({"means": ideas.get(group["id"], o["means"])}
                               if consequences or o["id"] == group["recommended"] else {})
                              for o in group["options"]]} for group in card["groups"]
        if not group["id"].startswith("frame:")]
    if turn := card.get("turn"):
        result.update(inScope=turn["inScope"][:1], uses=turn["uses"][:1], stage=turn["stage"],
                      settled=len(turn["settled"]), open=len(turn["issues"]),
                      material=sum(bool(g.get("material")) for g in turn["issues"]))
    return result


def short_description(card):
    if "approval" in card:
        return approval_card.describe(card)
    lines = [card["gate"] + " · " + card["request"]]
    lines.extend(card.get("notices", []))
    if "stage" in card:
        lines.append(f"{STAGES[card['stage']]} · {card['open']} open in the vision · {card['settled']} settled")
    for key, title in (("inScope", "What we build"), ("uses", "What you'll do with it (outside this plan)")):
        if card.get(key):
            lines.append(title + " · " + card[key][0])
    if card.get("overview"):
        lines.append(card["overview"])
    for title, rows in card.get("changes", {}).items():
        lines.append(title)
        lines.extend(row["title"] + " · " + row["summary"] for row in rows)
    for group in card["groups"]:
        lines.append(group["question"])
        if group["id"] == "priorities":
            lines.extend(card.get("priorityGuide", []))
        lines.append(" · ".join(o["code"] + (" + words" if o.get("note") else "") + " " + o["label"]
                                + (" (recommended)" if o["id"] == group["recommended"] else "")
                                + (" — " + o["means"] if o.get("means") and
                                   (card["gate"] == "Repeated work" or group["id"].startswith("idea:")) else "")
                                for o in group["options"]))
    if card["kind"] == "release":
        lines.append("Ask for the guide, all checks and fixes in Details (full_spec=true).")
        return "\n".join(lines)
    lines.append("Relay the exact code and any + note as words for this request. Use full_spec=true for detail.")
    return "\n".join(lines)


def describe(card, *, full=False):
    if "approval" in card:
        summary = approval_card.describe(card)
        if full:
            details = [r["text"] for r in card["approval"]["access"]]
            return "\n\n".join(filter(None, (summary, *details, card.get("outline"))))
        return summary
    tree = card.get("shortOutline", card.get("outline", ""))
    return "\n\n".join(filter(None, (_description(card), tree, inbox.HINT)))


def _description(card):
    if card.get("compact"):
        return short_description(card)
    if "turn" in card:
        return conversation(card)
    if card["kind"] == "models":
        return model_overview(card)
    lines = [card["gate"]]
    if card["gate"] == "Stack":
        lines.append(card["delta"])
    for heading, rows in card.get("changes", {}).items():
        lines.extend([heading, *(f"- {row['title']} · {row['text']}" for row in rows)])
    lines.extend([*card.get("notices", []), card.get("overview", ""), card["proposal"]])
    if card["gate"] != "Stack":
        lines.append(card["delta"])
    for group in card["groups"]:
        lines.append(group["question"])
        lines.extend(f"- {row['label']}{' · Recommended' if row['id'] == group['recommended'] else ''} — "
                     f"{'Estimate · ' if row.get('estimated') else ''}{row['means']}"
                     for row in group["options"])
    if priorities := card.get("priorities"):
        lines += ["Feature · Priority · Codes | Planner's reason",
                  *(f"{line} | {row['reason']}" for line, row in zip(card["priorityGuide"][1:], priorities))]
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
        for marker, name in (("tokens", "owner_card_tokens.css"), ("approval", "approval_card.css"),
                             ("map", "story_map.js"), ("views", "owner_card_views.js")):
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

    def state(self, run, request, reply_id, *, detail=True):
        path = Path(self.path(run)).resolve()
        with self.opened(path, readonly=True) as store:
            handle = self.handle(path)
            self.paths[handle] = str(path)
            store.db.execute("BEGIN")
            cursor = store.cursor()
            current, background, processing = owner_cards.visible(store, cursor)
            current = current or next(iter(background), None)
            target = request or current or next(iter(processing), None)
            entry = submission(store, target, reply_id) if target else None
            result = {"state": cursor.state, "currentRequest": current}
            fresh = store.read(cursor.kickoff).get("mode") == chat.MODE
            planned = None
            if fresh:
                offers = [(ref, row) for ref, _, row in store.records("decision_request")]
                item = store.read(current) if current else {}
                activity = owner_cards.PROCESSING if processing and not current else ""
                glance = clean(card_run.glance(store, handle, item, offers, activity), store)
                glance["offerModels"] = item.get("gate") != "Model setup" and bool(
                    store.records("provider_setup"))
                # Some hosts allow widget reads but refuse widget writes without saying so.
                glance["cardButtons"] = "card-buttons" in os.environ.get("SELDON_ON", "").replace(" ", "").split(",")
                if detail and glance["layout"] == "four":
                    glance["history"] = history(store, offers, current, glance["slot"])
                if detail and (item.get("subject", {}).get("alignStage") or glance["stage"] == 1):
                    thread = card_run.thread(store, offers)
                    for row in thread:
                        row["passage"] = passage(row)
                    glance["thread"] = clean(thread, store)
                if detail and glance["stage"] >= 1:
                    planned = clean(plan_map(store, item.get("subject", {})), store)
                    if planned and glance["stage"] == 1 and cursor.leadPlan:
                        glance["planMap"] = planned
                if not detail:
                    glance.pop("features")
                result["living"] = titled(glance, store) if glance["stage"] <= 1 else glance
                planned = result["living"].get("planMap") or planned
            if entry:
                result["receipt"] = clean(receipt(store, entry), store)
            if target and (target == current or target in background):
                item = background.get(target) or owner_cards.read_offer(store, target)
                if fresh and "groups" in item.get("ask", {}) and bound(store, item):
                    card = offer(store, handle, target, item, detail=detail, planned=planned)
                    result["card"] = card if detail else compact(card)
            if planned and "card" not in result:
                add_outline(store, result["living"], planned)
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
