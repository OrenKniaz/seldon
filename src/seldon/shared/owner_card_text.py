"""C20/C29: redact local addresses from owner views."""

import re

from seldon.lead2.walk.owner_guide import owner_text


def clean(text, store):
    """Keep prose, stripping local addresses and status-page credentials."""
    if isinstance(text, dict):
        return {key: clean(value, store) for key, value in text.items()}
    if isinstance(text, list):
        return [clean(value, store) for value in text]
    if not isinstance(text, str):
        return text
    for root in (store.root.parent, store.cursor().scratch):
        text = owner_text(text, root)
    text = re.sub(r"\[[^\]\n]+\]\((?:https?://(?:localhost|127\.0\.0\.1)[^\s)]*|file:[^\s)]*)\)", "", text)
    return re.sub(r"""(?:file://|https?://(?:localhost|127\.0\.0\.1)|[A-Za-z]:[/\\]|\\\\|(?<![\w:/<])/)
                    [^\s<>`'"\]) ,;]+""", "[local reference]", text, flags=re.VERBOSE)
