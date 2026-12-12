"""C6/C29: the planner supplies the dream map. The offer and both views use its IDs."""

from html import escape
import logging
from textwrap import wrap

from seldon.shared.schema import TEXT, array, choice, obj

from .prices import PRICE

LOG = logging.getLogger(__name__)

PHASES = ("setup", "normal", "failure", "growth")
PHASE_LABELS = ("First setup", "A normal day", "When something goes wrong", "Later and growth")
MAP_COLLECTIONS = ("surfaces", "tiles", "links", "gaps", "outOfScope")
MAP = obj(
    surfaces=array(obj(id=TEXT, label=TEXT, outcome=TEXT)),
    roles=array(obj(id=TEXT, label=TEXT)),
    moments=array(obj(id=choice(*PHASES), label=TEXT)),
    tiles=array(obj(id=TEXT, role=TEXT, moment=TEXT, label=TEXT, surface=TEXT)),
    links=array(obj(id=TEXT, source=TEXT, target=TEXT, label=TEXT)),
    gaps=array(obj(id=TEXT, role=TEXT, moment=TEXT, label=TEXT, sameAs={"type": "string"},
                   options=array(obj(id=TEXT, label=TEXT, price=PRICE)))),
    outOfScope=array(obj(id=TEXT, label=TEXT)),
)


def _by_id(rows):
    return {row["id"].strip(): {**row, "id": row["id"].strip()} for row in rows if row["id"].strip()}


def normalise(value):
    roles = _by_id(value["roles"])
    moments = {key: {"id": key, "label": label} for key, label in zip(PHASES, PHASE_LABELS, strict=True)}
    moments.update(_by_id(value["moments"]))
    placed = {}
    for kind in ("tiles", "gaps"):
        placed[kind] = [{**row, "role": row["role"].strip(), "moment": row["moment"].strip()}
                        for row in _by_id(value[kind]).values()
                        if row["role"].strip() in roles and row["moment"].strip() in moments]
    tiles = {row["id"] for row in placed["tiles"]}
    return {"surfaces": list(_by_id(value.get("surfaces", [])).values()),
            "roles": list(roles.values()), "moments": [moments[key] for key in PHASES if key in moments],
            **placed,
            "links": [{**row, "source": row["source"].strip(), "target": row["target"].strip()}
                      for row in _by_id(value["links"]).values()
                      if row["source"].strip() in tiles and row["target"].strip() in tiles],
            "outOfScope": list(_by_id(value["outOfScope"]).values())}


def surface_ids(mapped):
    return set(_by_id(mapped.get("surfaces", [])))


def story_surface(value, surfaces, ref):
    surface = value.strip()
    if surface and surface not in surfaces:
        LOG.warning("Normalised unknown story surface %r for %r to unplaced", surface, ref)
        return ""
    return surface


def bind(value, references, nodes, *, previous, remove):
    people = {ref: node for ref, node in nodes.items() if node["kind"] == "person"}

    def person(label):
        ref = label.strip().lstrip("$")
        ref = references.get(ref, ref)
        return references.get(ref, ref)

    removed = {(row["collection"], row["id"].strip()) for row in remove}
    combined = {}
    for kind in (*MAP_COLLECTIONS, "moments"):
        prior = {key: row for key, row in _by_id(previous.get(kind, [])).items() if (kind, key) not in removed}
        revised = {key: row for key, row in _by_id(value[kind]).items() if (kind, key) not in removed}
        # A complete revision also owns the order. A partial reply keeps prior steps in place.
        combined[kind] = list((revised if prior.keys() <= revised.keys() else prior | revised).values())
    roles = {ref: row for ref, row in _by_id(previous.get("roles", [])).items() if ref in people}
    for role in value["roles"]:
        label = role["id"].strip().lstrip("$")
        ref = references.get(label, label)
        if ref in people:
            roles[ref] = {**role, "id": ref}
    for ref, node in people.items():
        roles.setdefault(ref, {"id": ref, "label": node.get("name") or node["role"]})
    combined["roles"] = list(roles.values())
    for kind in ("tiles", "gaps"):
        combined[kind] = [{**row, "role": person(row["role"])} for row in combined[kind]
                          if ("surfaces", row.get("surface", "").strip()) not in removed]
    mapped = normalise(combined)
    surfaces = {row["id"] for row in mapped["surfaces"]}
    walked = {row["role"] for row in mapped["tiles"] if row.get("surface", "").strip() in surfaces}
    return mapped, [ref for ref in people if ref not in walked]


def delta(before, after):
    """Report changed rows from the assembled map, including implicit removals."""
    changes = []
    for kind in ("roles", "surfaces", "tiles", "links", "outOfScope"):
        old, new = _by_id(before.get(kind, [])), _by_id(after[kind])
        changes.extend("Updated · " + row["label"] for key, row in new.items() if old.get(key) != row)
        changes.extend("Removed · " + row["label"] for key, row in old.items() if key not in new)
    return "".join("\n" + change for change in changes)


def journeys(mapped):
    """Group ordered role walks by surface for the chat and status page."""
    surfaces = {row["id"]: {**row, "roles": []} for row in mapped.get("surfaces", [])}
    unassigned = {"label": "", "outcome": "", "roles": []}
    for role in mapped["roles"]:
        steps = {}
        for moment in mapped["moments"]:
            for tile in mapped["tiles"]:
                if tile["role"] == role["id"] and tile["moment"] == moment["id"]:
                    ref = tile.get("surface", "").strip()
                    steps.setdefault(ref if ref in surfaces else "", []).append(tile["label"])
        for ref, items in (steps or {"": []}).items():
            surfaces.get(ref, unassigned)["roles"].append({**role, "steps": items})
    return [*surfaces.values(), *([unassigned] if unassigned["roles"] else [])]


def groups(value, *, tiles=True):
    from seldon.lead2.common.chat import group, options

    tile_groups = [group("tile:" + row["id"], row["label"], options(
        ("right", "Right", "Keep this step."), ("wrong", "Wrong, it’s…", "Correct this step."),
        ("missing", "Missing a step here", "Add the step you describe."))) for row in value["tiles"]] if tiles else []
    gaps = []
    for gap in value["gaps"]:
        if gap.get("sameAs"):
            continue
        choices = [{"id": row["id"], "label": row["label"], "means": row["price"]["text"],
                    "estimated": row["price"]["estimated"]}
                   for row in _by_id(gap["options"]).values() if row["id"] != "other"]
        gaps.append(group("gap:" + gap["id"], gap["label"], choices) if choices else
                    {"id": "gap:" + gap["id"], "question": gap["label"], "options": [], "default": "other"})
    return gaps + tile_groups


def latest(store):
    return next((row["ask"]["map"] for _, _, row in reversed(store.records("decision_request"))
                 if "map" in row.get("ask", {})), None)


def svg(value, role=None):
    """Use the same layout in the inline card, expanded card and read-only page."""
    roles = [row for row in value["roles"] if role is None or row["id"] == role]
    moments = value["moments"]
    if not roles or not moments:
        return ""
    width = 320 if role else 152 + 226 * len(moments)
    out, positions = [], {}
    y = 10 if role else 42

    def text(label, x, top, cls):
        out.append(f'<text class="{cls}" x="{x}" y="{top}">{escape(label)}</text>')

    def cell(person, moment, x, top, w):
        if role:
            text(moment["label"], x, top + 15, "map-label")
            top += 24
        for kind, prefix in (("tiles", "tile:"), ("gaps", "gap:")):
            for row in value[kind]:
                if row["role"] != person["id"] or row["moment"] != moment["id"]:
                    continue
                lines = wrap(row["label"], 37 if role else 27) or [""]
                h = 20 + 17 * len(lines)
                attr = escape(prefix + row["id"], quote=True)
                label = escape(row["label"], quote=True)
                klass = " map-gap" if kind == "gaps" else ""
                out.append(f'<g class="map-tile{klass}" data-map-id="{attr}" aria-label="{label}">')
                out.append(f'<rect x="{x}" y="{top}" width="{w}" height="{h}" rx="8"/>')
                for i, line in enumerate(lines):
                    text(line, x + 10, top + 21 + i * 17, "map-text")
                out.append("</g>")
                if kind == "tiles":
                    positions[row["id"]] = (x + w, top + h // 2)
                top += h + 5
        return top + 5

    if not role:
        for i, moment in enumerate(moments):
            text(moment["label"], 150 + 226 * i, 25, "map-label")
    for person in roles:
        if role:
            for moment in moments:
                y = cell(person, moment, 5, y, 302)
        else:
            for i, line in enumerate(wrap(person["label"], 16) or [""]):
                text(line, 5, y + 20 + 17 * i, "map-label")
            y = max(y + 60, *(cell(person, m, 150 + 226 * i, y, 204) for i, m in enumerate(moments)))
    arrows = []
    for link in value["links"]:
        if link["source"] in positions and link["target"] in positions and not role:
            sx, sy = positions[link["source"]]
            tx, ty = positions[link["target"]]
            gutter = max(sx, tx) + 13
            label = escape(link["label"])
            arrows.append(f'<path class="map-arrow" d="M{sx} {sy} H{gutter} V{ty} H{tx + 2} '
                          f'm5 -3 l-5 3 5 3"><title>{label}</title></path>')
    return (f'<svg class="dream-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {y}" '
            f'aria-label="Dream map">{"".join(out + arrows)}</svg>')
