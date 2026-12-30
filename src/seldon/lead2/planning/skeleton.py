"""C9/C20/C29: one ordered breakdown for the map, card and text reply."""

from collections import defaultdict


def breakdown(mapped, moves):
    surfaces = {s["id"]: s["label"] for s in mapped["surfaces"]}
    changes = {(c["kind"], c["id"]): c["change"] for c in mapped["changes"]}
    features = {}
    placed = {}
    for row in mapped["features"]:
        key = (row["surface"].strip(), row["label"])
        features[row["id"]] = key
        for story in row["stories"]:
            placed.setdefault(story, key)
    # A story counts once even if several steps name it.
    areas = bool(features) and len(placed) >= 2 * len(set(features.values()))
    parts = {}
    homes = {}

    def part(surface="", feature=None):
        surface = surface.strip()
        if surface not in surfaces:
            surface = ""
        label = feature[1] if areas and feature else ""
        key = surface, label
        if key not in parts:
            title = label if areas else surfaces.get(surface)
            parts[key] = dict(id=list(key), label=title or "Not yet placed", gaps=[], children=[],
                              change="" if areas else changes.get(("surfaces", surface), ""))
        return parts[key]

    if not areas:
        for surface in surfaces:
            part(surface)

    def add(parent, kind, ref, label, steps=(), detail="", scope=""):
        change = changes.get(("stories", ref)) if kind == "story" else None
        marks = [changes.get(("tiles", step)) for step in steps]
        if not change and any(marks):
            change = "new" if all(mark == "new" for mark in marks) and kind != "story" else "changed"
        child = dict(kind=kind, id=ref, label=label, steps=list(steps), detail=detail, gaps=[],
                     scope={"later": "Later", "out": "Out of scope"}.get(scope, ""),
                     change="new" if change == "included" else change or "")
        parent["children"].append(child)
        homes[ref] = parent

    def common_parent(refs):
        keys = {tuple(homes[ref]["id"]) for ref in refs if ref in homes}
        return parts[keys.pop()] if len(keys) == 1 else part()

    cells = defaultdict(list)
    shared = {t["id"] for t in mapped["tiles"] if len(t["stories"]) > 1}
    for ref, story in mapped["stories"].items():
        feature = placed.get(ref)
        parent = part(feature[0] if areas and feature else story.get("surface", ""), feature)
        steps = [step for step in story["steps"] if step not in shared]
        add(parent, "story", ref, story["label"], steps, scope=story["scope"])
    ghosts = defaultdict(list)
    for tile in mapped["tiles"]:
        ref = tile["id"]
        if tile.get("pending"):
            ghosts[tile["idea"]].append(ref)
            continue
        if len(tile["stories"]) == 1:
            homes[ref] = homes[tile["stories"][0]]
        else:
            parent = part(tile.get("surface", ""), features.get(ref))
            add(parent, "tile", ref, tile["label"], [ref], tile.get("why", ""), tile["scope"])
        cells[tile["role"], tile["moment"]].append(tile)

    pending = set()
    for idea in mapped["ideas"]:
        if idea["status"] in {"proposed", "editing"}:
            ref = idea["id"]
            pending.add(ref)
            add(part(idea.get("surface", "")), "idea", ref, idea["title"], ghosts[ref], idea["why"])
    for row in mapped["unplaced"]:
        if not row.get("stories") and not row.get("idea"):
            add(part(), "note", row["id"], row["label"], detail=row["why"])

    for gap in mapped["gaps"]:
        if gap["receipt"] or not gap["group"]:
            continue
        # A gap records a role and moment, never a guessed story from its wording.
        refs = {ref for t in cells[gap["role"], gap["moment"]] for ref in t["stories"] or [t["id"]]}
        target = common_parent(refs)
        homes["gap:" + gap["id"]] = homes[gap["group"]] = target
        if len(refs) == 1:
            target = next(child for child in target["children"] if child["id"] in refs)
        target["gaps"].append(gap["label"])

    known = {i["id"] for i in mapped["ideas"]}
    for index, move in enumerate(moves):
        if move["kind"] != "what-if":
            continue
        focus = set(move["focus"])
        if focus & known and not focus & pending:
            continue
        parent = common_parent(focus)
        add(parent, "what-if", str(index), move["text"], detail="\n".join(move["branches"]))

    groups = defaultdict(list)
    for (surface, _), item in parts.items():
        groups[surface].append(item)
    return [dict(id=key, label=(label or "Not yet placed") if areas else "", parts=groups[key],
                 change=changes.get(("surfaces", key), "") if areas else "")
            for key, label in [*surfaces.items(), ("", "")] if key in groups]


def outline(name, tree, *, fold=False):
    """Draw the same branches, keeping long chat replies navigable."""
    rows = [name]

    def branches(items, indent=""):
        for index, item in enumerate(items):
            end = index == len(items) - 1
            yield item, indent + ("└─ " if end else "├─ "), indent + ("   " if end else "│  ")

    def title(item):
        tag = {"idea": "idea", "what-if": "what if", "tile": "step", "note": "unplaced"}.get(item.get("kind"))
        tags = [tag, item.get("scope"), "needs you" if item["gaps"] else item["change"]]
        return " ".join(item["label"].split()) + "".join(f"  ({t})" for t in tags if t)

    for group, prefix, indent in branches(tree):
        if group["label"]:
            rows.append(prefix + group["label"])
        for part, start, pad in branches(group["parts"], indent if group["label"] else ""):
            children = part["children"]
            line = (start if group["label"] else prefix) + title(part)
            if fold:
                n = sum(c["kind"] == "story" for c in children)
                if n:
                    line += f" · {n} {'feature' if n == 1 else 'features'}"
                other = len(children) - n
                if other:
                    line += f" · {other} more" if n else f" · {other} {'item' if other == 1 else 'items'}"
                rows.append(line)
            else:
                rows.append(line)
                for child, twig, _ in branches(children, pad if group["label"] else indent):
                    rows.append(twig + title(child))
    if fold:
        rows.append("See the full tree on the status page under Map.")
    return "\n".join(rows)
