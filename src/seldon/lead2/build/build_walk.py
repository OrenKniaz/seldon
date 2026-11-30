"""C15/C16: hand a builder delivery and affected repair stories to the independent walk."""

from seldon.shared import gitwork
from seldon.shared.states import LEAD2_RUN, advance


def _walk(store, delivery, demo, repair_refs=()):
    request = {"delivery": delivery, "demo": demo}
    repairs = [store.read(ref) for ref in repair_refs]
    if repairs and "prior" in repairs[-1]:
        prior = store.read(repairs[-1]["prior"])
        last = store.read(delivery)
        previous = store.read(store.read(prior["target"])["delivery"])
        items = {key: obs for row in repairs for key, obs in row["observations"].items()}
        changed = set(
            gitwork.git(
                store.root.parent,
                "diff",
                "--name-only",
                "--no-renames",
                "-z",
                prior["candidate"],
                last["candidate"],
                binary=True,
            )
            .decode()
            .split("\0")
        ) - {""}
        paths = {}
        for row in previous["code_map"] + last["code_map"]:
            paths.setdefault(row["promise"], set()).update(row["modules"] + row["tests"])
        mapped = {
            ref: set().union(*(paths.get(p, ()) for p in row["promises"]))
            for ref, row in prior["stories"].items()
        }
        selected = {story for row in repairs for story in row["stories"]}
        broad = changed - set().union(*(mapped.get(story, ()) for story in selected))
        touched = [
            ref
            for ref, files in mapped.items()
            if broad or not selected or ref in selected or changed & files
        ]
        request.update(
            prior=repairs[-1]["prior"], stories=sorted(touched), items=items, changed=sorted(changed)
        )
    with store.transaction():
        target = store.record("lead2_walk_target", request)
        advance(store, "walk", target, transitions=LEAD2_RUN)
