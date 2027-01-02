"""C1/C13: before the tester, a fresh builder uses the finished wave as its people and may improve it once."""

import os

from seldon.lead2.common import inbox
from .outcomes import unfinished

GUIDE = """This build works and its checks pass. You did not build it. Take one second look before the tester does.
Owner's words holds everything the owner said, oldest first. Later words override earlier ones.
Start the product yourself and use it as its people, for a whole real day or session from first open to
last result. Look at the screens enlarged. Take the trouble that made the owner ask for this, do the thing
that should end it, then do the very next thing that person would do. A step can succeed and the next one undo it.
Find what hurts these people most and improve it. You choose what. Take at most about 25 minutes and stop
at a clean state. If nothing is worth changing, leave the product alone and say what you tried.
The Approved spec sets the limits. Everything the owner asked for and everything that works stays, saved data
opens unchanged, and the agreed stack and look stay. Add no feature from a later wave.
Keep the code easy to change, one job per file, and run the product's own tests.
Report done. List an outcome only if you found or left it broken, as not_yet with what is wrong.
Start summary with a short commit subject, then what people will notice, what you tried and what is still weak."""


def stories(last, due, graph, progress):
    """New or changed stories that work and have not had their second look. Repairs never start one."""
    on = "second-look" in {name.strip() for name in os.getenv("SELDON_ON", "").split(",")}
    works = last.get("outcome") in ("done", "demo") and not any(map(unfinished, progress.values()))
    if not on or not works or last.get("repairs"):
        return []
    return sorted(key for key in due if graph.nodes[key]["kind"] == "story" and key not in last.get("looked", {}))


def words(store):
    opening = store.read(store.cursor().kickoff)
    first = [opening["words"], opening.get("handoff", {}).get("dream")]
    return "\n\n".join(dict.fromkeys(filter(None, [*first, *inbox.said(store).values()])))
