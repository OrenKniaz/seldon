"""C20/C29: display generated prose safely and preserve literal owner input."""

import re

from seldon.lead2.common import inbox
from seldon.lead2.walk.owner_guide import owner_text

LITERAL = {"owner", "words", "brief", "picks", "retained", inbox.HEADING}


def clean(text, store):
    """Keep prose, stripping local addresses and status-page credentials."""
    # Replay repeats most labels. Reuse redactions only within this payload.
    scratch = store.cursor().scratch
    cleaned = {}

    def redact(item):
        if isinstance(item, dict):
            return {key: value if key in LITERAL else redact(value) for key, value in item.items()}
        if isinstance(item, list):
            return [redact(value) for value in item]
        if not isinstance(item, str):
            return item
        if item not in cleaned:
            cleaned[item] = clean_text(item, store.project, scratch)
        return cleaned[item]

    return redact(text)


def clean_text(text, project, scratch):
    for root in (project, scratch):
        text = owner_text(text, root)
    text = re.sub(r"\[[^\]\n]+\]\((?:https?://(?:localhost|127\.0\.0\.1)[^\s)]*|file:[^\s)]*)\)", "", text)
    return re.sub(r"""(?:file://|https?://(?:localhost|127\.0\.0\.1)|[A-Za-z]:[/\\]|\\\\|(?<![\w:/<])/)
                    [^\s<>`'"\]) ,;]+""", "[local reference]", text, flags=re.VERBOSE)


def titled(value, store, revision=None):
    """Substitute display fields only. Never rewrite wire keys, selections or graph edges."""
    from seldon.lead2.store import SpecStore

    spec = SpecStore(store, readonly=True)
    if not spec.revisions():
        return value
    graph = spec.snapshot(revision).graph
    labels = {}
    for ref, key in graph.story_keys.items():
        story = graph.nodes.get(ref, {})
        labels[ref] = labels[key] = story.get("title") or story.get("story") or "earlier feature"
    for _, _, state in store.records("lead2_alignment"):
        labels.update({t["id"]: t["label"] for t in state.get("map", {}).get("tiles", [])})
        labels.update({i["id"]: i["title"] for i in state.get("ideas", [])})
        labels.update({r["handle"]: r["question"] for r in state.get("choices", {}).values() if r.get("handle")})
    ids = "|".join([*map(re.escape, sorted(labels, key=len, reverse=True)), r"idea:r\d+-\d+|tile-[\w-]+|s\d+"])
    token = re.compile(r"(?<![\w-])`?\$?(" + ids + r")`?(?![\w-])")

    def title(match):
        key = match[1]
        if key.isalpha() and key == match[0]:
            return key  # A bare word is not a delimited handle.
        return clean(labels.get(key, "earlier item"), store)

    def render(item, field=""):
        if field in LITERAL:
            return item
        if isinstance(item, dict):
            return {key: render(child, key) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return type(item)(render(child, field) for child in item)
        if isinstance(item, str) and field in {
            "text", "question", "label", "means", "meaning", "why", "reason", "story", "title", "feature",
            "ambition", "inScope", "scope", "uses", "outstanding", "agreed", "deferred", "open", "settled", "quality", "risks",
            "owner", "later", "proposal", "overview", "delta", "summary", "result", "delivery", "payoff", "cost",
            "branches", "alternative", "evidence", "passage", "outcome", "now", "changes",
        }:
            return token.sub(title, item)
        return item

    return render(value)
