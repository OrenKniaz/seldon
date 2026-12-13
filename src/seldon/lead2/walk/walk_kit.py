"""C26: ask once when a declared UI walk cannot use either system browser."""

from pathlib import Path

from seldon.lead2.build import environment
from seldon.lead2.common import chat
from seldon.shared import desktop, processes

HELPER = Path(desktop.__file__).with_name("kit") / "browser.cjs"


def browser(store, revision, needed, folder, settings):
    if not needed:
        return ""
    probe = ("require(process.argv[1])('about:blank', () => {})"
             ".catch(e => process.exitCode = e.code === 'BROWSER_UNAVAILABLE' ? 2 : 1)")
    result = processes.execute([desktop.NODE, "-e", probe, str(HELPER)], folder,
                               env=desktop.environment(settings))
    if result["executionStarted"] and not result["cleanupVerified"]:
        raise processes.UncertainCleanup(f"Verify browser probe cleanup in {folder} before resuming.")
    if result["exitCode"] == 0:
        return ""
    if result["exitCode"] != 2:
        return "Browser launch unverified. Try existing tools only. Report any UI checks left untested."
    choice = environment.walk_choice(store, revision, "walk:browser",
        "UI checks need a working Microsoft Edge or Google Chrome. Neither could start headlessly.",
        chat.options(("again", "Try again", "Retry after making either browser available."),
                     ("field", "Skip UI checks", "Walk other interfaces and leave UI checks unverified.")))
    if choice["status"] == "other":
        return "Owner direction: " + store.read(choice["reply"])["words"]
    if choice["status"] == "again":
        return "Browser still unavailable. Exercise other interfaces and report UI checks as untested."
    return "Skip UI checks as requested. Exercise other interfaces."
