"""Read-only previews of approved project pages and their outstanding publication issues."""

import getpass
import html
import re
from collections import defaultdict
from itertools import count
from pathlib import Path

from .graph import PROOF

# The original message, citations and evidence remain private. These are the agreement fields.
FIELDS = {
    "promise": ("action", "result", "not_met_if"),
    "design": ("decision", "reason"),
    "interface": ("contract",),
    "check": ("action", "expected"),
    "walk": ("scenario", "interruption"),
}


def _name(node):
    if title := node.get("title", "").strip():
        return " ".join(title.split())
    words = (node.get("story") or node[FIELDS[node["kind"]][0]]).split()
    if len(words) <= 8:
        return " ".join(words)
    return re.split(r"[,;:.] ", " ".join(words[:8]), 1)[0].rstrip(",;:.") + "…"


def _slug(label, used):
    words = re.findall("[a-z0-9]+", label.lower())
    while words and len("-".join(words)) > 52:
        words.pop()
    base = "-".join(words) or "feature"
    if re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", base):
        base += "-page"
    if base not in used:
        return base
    return next(f"{base}-{i}" for i in count(2) if f"{base}-{i}" not in used)


def _text(value):
    return re.sub(r"([\\\[\]*_\x60#|~])", r"\\\1", html.escape(" ".join(value.split()), quote=False))


def _map(rows):
    lines = ["~~~mermaid", "flowchart LR"]
    for index, row in enumerate(rows, 1):
        boxes = []
        for col, label in enumerate(row):
            safe = re.sub(r"[^\w .,+/…-]", " ", label)
            boxes.append(f'n{index}_{col}["{safe}"]')
        lines.append("  " + " --> ".join(boxes))
    return "\n".join([*lines, "~~~"])


def _addresses(graph, homes):
    """Keep first published filenames and anchors as permanent aliases across renames."""
    nodes = graph.nodes
    stories = defaultdict(list)
    for source, target in graph.links:
        if graph.kinds((source, target)) == ("story", "promise"):
            stories[target].append(source)
    used = {h["page"] for h in homes.values()} | {"unlinked"}
    for ref, node in nodes.items():
        if node["kind"] != "promise" or ref in homes:
            continue
        story = min(stories[ref], key=lambda s: int(graph.story_keys[s][1:]), default=None)
        rooms = [h["page"] for h in homes.values() if h.get("story") == story and "story" in h]
        page = next((p for p in rooms if rooms.count(p) < 8), None)
        if not page:
            page = _slug(_name(nodes[story]) if story else "Other requirements", used)
            used.add(page)
        homes[ref] = dict(page=page, story=story)
    targets = set()
    for ref, home in list(homes.items()):
        if ref in nodes and "story" in home:
            targets.add(ref)
            for child in sorted(graph.follow(ref, PROOF) - {ref}):
                targets.add(child)
                if child not in homes or homes[child]["page"] == "unlinked":
                    homes[child] = dict(page=home["page"])
    for ref, node in nodes.items():
        if node["kind"] in FIELDS and ref not in targets and homes.get(ref, {}).get("page") != "unlinked":
            homes[ref] = dict(page="unlinked")
    for ref, home in homes.items():
        if ref in nodes and "anchor" not in home:
            anchors = {h["anchor"] for h in homes.values() if h["page"] == home["page"] and "anchor" in h}
            home["anchor"] = _slug(_name(nodes[ref]), anchors)
    return stories


def _link(graph, homes, ref):
    home = homes[ref]
    return f'[{_text(_name(graph.nodes[ref]))}]({home["page"]}.md#{home["anchor"]})'


def _targets(graph, ref):
    return [b for a, b in graph.links if a == ref and graph.kinds((a, b)) in PROOF]


def _chain(graph, ref):
    def summary(kind, absent):
        names = [_name(graph.nodes[k]) for k in _targets(graph, ref) if graph.nodes[k]["kind"] == kind]
        if not names:
            return absent
        return names[0] + (f" +{len(names) - 1} more" if len(names) > 1 else "")
    return [_name(graph.nodes[ref]), summary("design", "No design choice recorded"), "Code planned",
            summary("check", "No direct check"), summary("walk", "No direct walk")]


def _section(graph, homes, ref):
    node = graph.nodes[ref]
    kind = node["kind"]
    parts = dict.fromkeys(_text(node[field]) for field in FIELDS[kind])
    body = " ".join(part if part.endswith((".", "?", "!")) else part + "." for part in parts if part)
    lines = [f'<a id="{homes[ref]["anchor"]}"></a>', f"## {kind.title()} · {_text(_name(node))}", body]
    for target in _targets(graph, ref):
        lines.append(f'- {graph.nodes[target]["kind"].title()} · {_link(graph, homes, target)}')
    return "\n\n".join(lines)


def audit(graph, homes, pages):
    """Check fields and individual outgoing links at the source, including orphan passages."""
    missing = []
    for ref, node in graph.nodes.items():
        if node["kind"] not in FIELDS:
            continue
        address = homes[ref]
        page = pages.get(f'features/{address["page"]}.md', "")
        passage = page.partition(f'<a id="{address["anchor"]}"></a>')[2].partition('<a id="')[0]
        content = passage.partition("\n## ")[2].partition("\n")[2]
        for field in FIELDS[node["kind"]]:
            if _text(node[field]) not in content:
                missing.append(f"{_name(node)} / {field}")
        for target in _targets(graph, ref):
            if _link(graph, homes, target) not in passage:
                missing.append(f"{_name(node)} / {_name(graph.nodes[target])}")
    return missing


def _private(pages):
    names = {getpass.getuser(), Path.home().name, "Seldon"}
    pattern = re.compile(r"(?<!\w)(?:[a-z]:[/\\]|\\\\|file:|/(?:Users|home|tmp|mnt)/|"
                         + "|".join(re.escape(n) + r"\b" for n in names if n)
                         + r"|[0-9a-f]{32}\b)", re.I)
    return [dict(page=path, line=i) for path, page in pages.items()
            for i, line in enumerate(page.splitlines(), 1) if pattern.search(line)]


def render(graph, homes):
    stories = _addresses(graph, homes)
    sections = defaultdict(list)
    for ref, home in homes.items():
        if ref in graph.nodes:
            sections[home["page"]].append(ref)
    pages, index, waves = {}, ["# Product agreement"], defaultdict(list)
    parts = defaultdict(int)
    for page, refs in sections.items():
        promises = [r for r in refs if "story" in homes[r]]
        lines = []
        if promises:
            story = homes[promises[0]]["story"]
            owner = graph.nodes.get(story)
            heading = _name(owner) if owner else "Other requirements"
            if owner and owner.get("wave"):
                waves[owner["wave"]].append(heading)
            parts[heading] += 1
            if parts[heading] > 1:
                heading += f" · Part {parts[heading]}"
            lines.append(_map([_chain(graph, r) for r in promises]))
            for ref, parents in stories.items():
                if story in parents and homes[ref]["story"] != story:
                    lines.append("See " + _link(graph, homes, ref) + ".")
        else:
            heading = "Checks and decisions not tied to a rule"
        path = f"features/{page}.md"
        lines.extend(_section(graph, homes, ref) for ref in refs)
        pages[path] = "\n\n".join(["# " + _text(heading), *lines]) + "\n"
        index.append(f"- [{_text(heading)}]({path})")
    if len(waves) > 1:
        flow = [f"Wave {n} · {', '.join(dict.fromkeys(waves[n]))}" for n in sorted(waves)]
        index.insert(1, _map([flow]))
    pages["README.md"] = "\n\n".join(index) + "\n"
    missing = audit(graph, homes, pages)
    private = _private(pages)
    return dict(pages=pages, coverageComplete=not missing, missingPassages=missing,
                hasPrivateReferences=bool(private), privateReferences=private)


def preview(spec):
    """Use the approved history to keep existing public links stable without a second store."""
    revisions = spec.revisions()
    start = spec.pins().get("B") if revisions else None
    if not start:
        raise ValueError("Approve the plan before previewing the project agreement.")
    homes = {}
    current = spec.snapshot(start)
    for revision, _ in revisions:
        if revision > start and spec.decision("scope", revision):
            _addresses(current.graph, homes)
            current = spec.snapshot(revision)
    return render(current.graph, homes)
