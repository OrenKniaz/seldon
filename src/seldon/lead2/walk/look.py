"""After the walk, somebody who knows neither plan nor rules looks at what the walker saw.

The browser kit records the walk. Plain rules pick the moments. A fresh reader says what was
different from what they expected. The walker then checks those remarks in the running product,
so a remark alone never becomes a fault.
"""

import json

from seldon.lead2.build import build_brief
from seldon.shared import desktop, inference, processes
from seldon.shared.schema import array, obj

from . import walk_kit

KIND = "LEAD2-LOOK"
VISITS = 6
ASK = """You have never seen this product. The pictures are short moments from one person's use of it, in \
order. Each picture is one strip of timed frames in reading order, with the time in seconds from the start \
of that strip. Between strips more time can pass. Strip 1 is the first picture.
Say what you expect to happen next, look at what does, and show the moments where the product gave you a \
different impression. At most three findings, the strongest first. If nothing tripped you up, return none.
Report only what the frames clearly show. Skip personal preferences.

A test program is at the controls. It scrolls the page just before it presses something, waits for no \
reason, looks nowhere in particular, can open an address directly without the steps before it, and stops \
the product at the end. None of that says anything about the product."""
CHECK = ("Someone who has never seen this product looked at pictures from your walk, without the plan. Check "
         "each remark in the running product. It can be wrong or come from your own script. Ask what it costs "
         "an ordinary person. Save the true ones as findings and leave out the rest. A measured standstill is "
         "a fact about that page. Find out when it happens and whether it hurts. Reuse your scripts and "
         "check everything in one run. Keep all saved evidence and walk nothing else again.")


def folder(walk):
    return walk / "look"


def recorded(walk):
    return folder(walk).is_dir() and any(folder(walk).glob("*/*.jpg"))


def _strips(walk, settings):
    """Chosen moments by visit, the fullest visits first."""
    target = walk / "strips"
    script = walk_kit.HELPER.with_name("strips.cjs")
    result = processes.execute([desktop.NODE, str(script), str(folder(walk)), str(target)], walk,
                               timeout=180, env=desktop.environment(settings))
    if result["executionStarted"] and not result["cleanupVerified"]:
        raise processes.UncertainCleanup(f"Verify browser cleanup in {walk} before resuming.")
    index = target / "strips.json"
    visits = {}
    for row in json.loads(index.read_text(encoding="utf-8")) if index.is_file() else ():
        visits.setdefault(row["visit"], []).append(row)
    return sorted(visits.items(), key=lambda item: -len(item[1]))[:VISITS]


def remarks(store, provider, stamp, walk, settings):
    """Ask about each visit once. An interrupted look goes on with the next visit."""
    done = {row["visit"]: row["remarks"] for _, _, row in store.records("lead2_look")
            if row["target"] == stamp["target"]}
    text = build_brief.STRING
    schema = obj(findings=array(obj(where=text, expected=text, happened=text)))
    for visit, strips in _strips(walk, settings):
        if visit in done:
            continue
        question = build_brief.question(KIND, schema, ASK)
        question["images"] = [str(walk / "strips" / row["file"]) for row in strips]
        question["execution"]["candidate"] = stamp["candidate"]

        def keep(source, answer, visit=visit, strips=strips):
            stalls = [f"The page stood completely still for {row['stall'] / 1000:.1f} seconds ({row['file']})."
                      for row in strips if row["stall"]]
            rows = [f"{row['where']}: expected {row['expected']} Saw {row['happened']}" for row in answer["findings"]]
            done[visit] = stalls + rows
            store.record("lead2_look", dict(stamp, visit=visit, answer=source, remarks=done[visit]))

        inference.call(store, provider, question, normalise=build_brief.normalise, consume=keep)
    return [dict(strips=f"strips/{visit}-*.jpg", remarks=rows) for visit, rows in done.items() if rows]
