"""Bind independent examples to direct consumer edges, separately from scheduling order."""

from seldon.shared import inference
from seldon.shared.schema import TEXT, obj

GUIDE = """For each Contract edge, which concrete input distinguishes the intended rule from
a plausible wrong implementation that could pass a routine example? In crossings give that
input and the exact expected observable result as text under the supplied edge key. Use the
stated identity and uniqueness scope. Use JSON text for structured data, never code or commands."""


def edges(rows):
    pairs = [dict(producer=parent, consumer=row["id"], contract=line)
             for row in rows for parent, line in row.get("consumes", {}).items()]
    return {f"edge{i}": pair for i, pair in enumerate(pairs, 1)}


def schema(pairs):
    return obj(**{key: obj(input=TEXT, expected=TEXT) for key in pairs})


def attach(question, pairs):
    if pairs:
        question["facts"]["Contract edges"] = pairs
        question["prompt"] += "\n" + GUIDE
        schema_root = question["schema"]
        answer = schema_root["properties"].get("answer", schema_root)
        answer["properties"]["crossings"] = schema(pairs)
        answer["required"].append("crossings")


def save(store, revision, pairs, source, answer):
    store.record("lead2_crossings", dict(revision=revision, edges=pairs, review=source,
                                         cases=answer["crossings"]))


def assign(store, provider, question, rows, tasks):
    pairs = edges(rows)
    if not any(edge["consumer"] in tasks for edge in pairs.values()):
        return
    revision = question["execution"]["revision"]
    for _, _, prior in reversed(store.records("lead2_crossings")):
        if prior["revision"] == revision and prior["edges"] == pairs:
            source, cases = prior["review"], prior["cases"]
            break
    else:
        # New build directions and accepted changes can introduce edges after plan review.
        from seldon.lead2.build import build_brief

        review = build_brief.question("REVIEW", obj(crossings=schema(pairs)), GUIDE,
                                      **{"Contract edges": pairs, "Approved spec": question["facts"]["Approved spec"]})
        source, answer = inference.call(store, provider, review,
            consume=lambda ref, reply: save(store, revision, pairs, ref, reply))
        cases = answer["crossings"]
    for key, edge in pairs.items():
        if task := tasks.get(edge["consumer"]):
            task.setdefault("crossings", []).append(dict(edge, **cases[key], review=source))
