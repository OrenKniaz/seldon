"""C1/C9/C13: write the builder brief and define its typed answers."""

from collections import Counter
from pathlib import Path

from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .build_fields import field_checks as field_checks
from seldon.lead2.store.graph import PROOF
from seldon.lead2.common.views import _details, _stories

STRING = {"type": "string"}


BOOLEAN = {"type": "boolean"}


WORK = obj(
    outcome=choice("done", "partial", "blocked"),
    note=TEXT,
    acknowledged=BOOLEAN,
    ready_delivery_id=STRING,
    remaining=array(obj(id=STRING, check=STRING)),
    field_checks=array(obj(id=TEXT, check=TEXT, why=TEXT)),
    code_map=array(obj(promise=STRING, modules=REFS, tests=REFS)),
    fixes=array(
        obj(
            finding={"type": "string", "pattern": r"^r[0-9]+(?::[0-9]+)?$"},
            cause=STRING,
            modules=REFS,
            tests=REFS,
        )
    ),
)

TOOL_WORK = obj(**{key: field for key, field in WORK["properties"].items()
                   if key not in {"code_map", "fixes"}})
TOOL_NOTE = (
    "Unsure what a promise means or when it falls short? Try promise(id).\n"
    "Unsure which feature, story or role it belongs to, or who should see it? "
    "Try search(text), then promise(id).\n"
    "Forgot a step, a stress condition, or an owner decision? Try trace(id).\n"
    "Before calling a story done, glance at its promises and link the checks that cover them.\n"
    "After a check runs, report what happened. For a selected finding, report the fix against HEAD."
)


STEER = obj(
    disposition=choice("continue", "walk", "ask", "pause"),
    open_work_ids=REFS,
    field_links=array(obj(link=TEXT, observable=TEXT, procedure=TEXT)),
    owner_question=obj(
        field_id=STRING,
        question=STRING,
        recommended=STRING,
        recommended_means=STRING,
        alternative=STRING,
        alternative_means=STRING,
    ),
)


GUIDE = Path(__file__).with_name("builder-guide.txt").read_text("utf-8")


def promise_refs(graph):
    refs = [ref for ref, node in graph.nodes.items() if node["kind"] == "promise"]
    prefixes = Counter(ref[:8] for ref in refs)
    return {ref[:8] if prefixes[ref[:8]] == 1 else ref: ref for ref in refs}


def brief(graph, order, demos, kickoff, *, plan_tool=False):
    words = {n["words"]: None for n in graph.nodes.values() if n["kind"] == "dream" and n["words"] != kickoff}
    lines = [kickoff.rstrip(), *words, "Stories and promises"]
    promises = {ref: node for ref, node in graph.nodes.items() if node["kind"] == "promise"}
    linked = set()
    for story, roles, children in _stories(graph):
        lines += [story, *roles, *(_details(node) for ref, node in promises.items() if ref in children)]
        linked.update(children)
    lines += [_details(node) for ref, node in promises.items() if ref not in linked]
    hard = {
        case
        for ref, node in graph.nodes.items()
        if node["kind"] == "story" and node.get("priority", "must") == "must"
        for case in graph.follow(ref) | {b for a, b in graph.links if a == ref}
        if graph.nodes[case]["kind"] in ("check", "walk")
    }
    if hard:
        lines += [
            "Test these yourself before you return done where they are locally executable. "
            "Use process restart and reconnect simulations for local proof. Carry actual machine reboot, "
            "host/network isolation and other unavailable field conditions to C.",
            *(f"{r}: {_details(n)}" for r, n in graph.nodes.items() if r in hard),
        ]
    lines += [
        "Design and stack",
        *(
            f"{n['decision']} — {n['words'] if 'owner_choice' in n else n['reason']}"
            for n in graph.nodes.values()
            if n["kind"] == "design"
        ),
        *(n["contract"] for n in graph.nodes.values() if n["kind"] == "interface"),
        "Promise IDs" if plan_tool else "Promise IDs for your code map",
    ]
    for label, ref in promise_refs(graph).items():
        related = graph.follow(ref, PROOF)
        lines += [
            f"{label}: {promises[ref]['result']}",
            *(
                _details(node)
                for key, node in graph.nodes.items()
                if key in related - hard and node["kind"] == "check"
            ),
        ]
    lines += [
        "Build order",
        *(f"{ref}: {name}" for ref, name in order.items()),
        "Chosen demos",
        *(demos or ["None chosen."]),
        "How we work",
        (GUIDE.replace(
            "When only field checks remain, return done. Use fixes only for selected walker findings. "
            "For each give its ID,\ncause (design ID, promise ID or path), and relevant modules and tests. "
            "Use shown promise IDs and tracked paths.\n"
            "Repeat shared paths. Apply and acknowledge changes.",
            "When only field checks remain, return done. Apply and acknowledge changes.",
        ) if plan_tool else GUIDE),
    ]
    return "\n\n".join(lines)


def question(kind, schema, prompt, **facts):
    return {
        "kind": kind,
        "schema": schema,
        "prompt": prompt,
        "facts": facts,
        "execution": {},
        "renderContext": {"lead2": True, "flatAnswer": True},
    }


def normalise(body, schema):
    """Use reported fields that carry meaning and default omissions before consumption."""
    body = body if isinstance(body, dict) else {"note": str(body or "").strip()}
    body = body["answer"] if isinstance(body.get("answer"), dict) else body
    return {key: _field(body.get(key), field) for key, field in schema["properties"].items()}


def _field(value, field):
    if field["type"] == "object":
        return normalise(value, field)
    if field["type"] == "array":
        rows = value if isinstance(value, list) else [value]
        item = field["items"]
        if item["type"] == "object":
            return [normalise(row, item) for row in rows if isinstance(row, dict)]
        return [row.strip() for row in rows if isinstance(row, str) and row.strip()]
    if field["type"] == "boolean":
        return str(value).lower() == "true"
    text = value.strip() if isinstance(value, str) else ""
    if "enum" in field:
        default = "partial" if "partial" in field["enum"] else "pending"
        return text.lower() if text.lower() in field["enum"] else default
    return text or ("Continue the unfinished work." if field.get("minLength") else "")
