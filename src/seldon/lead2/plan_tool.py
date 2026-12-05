"""C2/C9: worker MCP access to one run's accepted trace and candidate evidence."""

import json
import logging
import os
import shlex
import sqlite3
import sys
import time
from dataclasses import asdict
from difflib import SequenceMatcher
from functools import wraps
from pathlib import Path

from seldon.lead2.build.build_brief import promise_refs
from seldon.lead2.build.build_return import _capture
from seldon.lead2.store import SpecStore
from seldon.lead2.store import plan_checks, plan_usage
from seldon.lead2.store.graph import PROOF
from seldon.shared import desktop, gitwork
from seldon.shared.states import LEAD2_READY
from seldon.shared.store import Store


class UnknownID(ValueError):
    pass


def resolve(label, ids, kind):
    label = label.strip().lower()
    if label in ids:
        return ids[label]
    closest = sorted(ids, key=lambda ref: (-SequenceMatcher(None, label, ref).ratio(), ref))[:3]
    hint = ", ".join(closest) if closest else "none in this session"
    raise UnknownID(f"Unknown {kind} ID {label!r}. Closest valid IDs: {hint}.")


def server(store, revision, candidate, workspace=None, repairs=(), checker=None):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    spec = SpecStore(store, readonly=True)
    snapshot = spec.snapshot(revision)
    if not snapshot.accepted:
        raise ValueError(f"Plan revision {revision} needs owner acceptance.")
    graph = snapshot.graph
    nodes = graph.nodes
    ids = {ref: ref for ref, node in nodes.items() if node["kind"] in {"promise", "story"}}
    promises = promise_refs(graph)
    promises.update((ref, ref) for ref in tuple(promises.values()))
    role = "checker" if checker else "builder" if workspace else "walker"
    targets = {"promise": "id", "trace": "id", "search": "text", "link_check": "promise_id",
               "report_result": "check", "report_fix": "finding_id"}
    if checker:
        targets.update(report_result="tuple_id", run_check="test_file")

    def log(kind, row):
        try:
            store.record(kind, {"role": role, "revision": revision, **row})
        except sqlite3.Error:
            logging.getLogger(__name__).exception("Could not record plan-tool telemetry.")

    class PlanServer(MCPServer):
        async def call_tool(self, name, arguments, context=None):
            started = time.time()
            clock = time.perf_counter()
            target = arguments.get(targets.get(name))
            outcome, promise_id = "error", None
            try:
                result = await super().call_tool(name, arguments, context)
                if name == "search":
                    matches = result.structured_content
                    if matches is None:
                        matches = json.loads(result.content[0].text)
                    outcome = "ok" if matches else "empty"
                else:
                    outcome = "ok"
                if name in ("promise", "trace"):
                    promise_id = promises.get(target.strip().lower())
                return result
            except ToolError as error:
                reported = error.__cause__
                if isinstance(reported, ToolError) and isinstance(reported.__cause__, UnknownID):
                    outcome = "unknown-id"
                raise
            finally:
                log(plan_usage.CALL, dict(tool=name, target=target if isinstance(target, str) else None,
                                         startedAt=started, latencyMs=(time.perf_counter() - clock) * 1000,
                                         outcome=outcome, promise=promise_id))

    app = PlanServer("plan")
    log(plan_usage.SESSION, dict(candidate=candidate))

    def tool(fn, *, name=None):
        @wraps(fn)
        async def call(*args, **kwargs):
            # Keep SQLite access on the server thread.
            try:
                return fn(*args, **kwargs)
            except ValueError as error:
                raise ToolError(str(error)) from error
        return app.tool(name=name)(call)

    def select(refs, *kinds):
        return {ref: nodes[ref] for ref in sorted(refs) if nodes[ref]["kind"] in kinds}

    def stories_for(ref):
        return set(select(graph.follow(ref, upstream=True), "story"))

    def story_walks(stories):
        return {b for a, b in graph.links if a in stories and nodes[b]["kind"] == "walk"}

    def head():
        return gitwork.git(workspace, "rev-parse", "HEAD") if workspace else candidate

    @tool
    def promise(id: str) -> dict:
        """Read an accepted promise, its stories, roles, checks and stress scenarios."""
        ref = resolve(id, promises, "promise")
        stories = stories_for(ref)
        scope = graph.follow(ref, PROOF) | story_walks(stories)
        planned = select(scope, "check", "walk")
        current = head()
        linked = {row["check"]: {**row["definition"], "candidate": row["candidate"]}
                  for _, row in plan_checks.links(store, revision) if row["promise"] == ref}
        latest = {obs.witness: asdict(obs) for obs in spec.observations()
                  if obs.revision == revision and obs.witness in planned and ref in obs.promises}
        latest.update({row["check"]: row for _, _, row in store.records("lead2_plan_result")
                       if row["revision"] == revision and row["check"] in linked})
        if checker:
            from seldon.lead2.walk.checker_batches import reports

            latest.update({rid: row for rid, row in reports(store, store.read(checker)["target"])
                           if row["tuple"].split("/")[0] == ref or ref in row["links"]})
        return dict(id=ref, **nodes[ref], candidate=current, stories=select(stories, "story"),
                    roles=select(graph.select(stories | scope).nodes, "person"), planned_checks=planned,
                    linked_checks=linked, latest_results=latest)

    @tool
    def trace(id: str) -> dict:
        """Trace a story or promise to owner words, design decisions and stress scenarios."""
        ref = resolve(id, ids | promises, "story or promise")
        upstream = graph.follow(ref, upstream=True)
        stories = stories_for(ref)
        related = set(select({p for s in stories for p in graph.follow(s)}, "promise")) - {ref}
        downstream = graph.follow(ref)
        design = downstream | {d for p in related for d in graph.follow(p, PROOF)}
        mock = store.records("lead2_approved_mock")
        approved = {**mock[-1][2], "reference": desktop.MOCK.as_posix()} if mock else None
        return dict(id=ref, owner_words=select(upstream, "dream"), decisions=select(design, "design"),
                    mock=approved, related_promises=select(related, "promise"),
                    scenarios=select(downstream | story_walks(stories), "walk"))

    @tool
    def search(text: str) -> dict:
        """Find promise and story IDs by text in the accepted plan."""
        needle = text.strip().casefold()
        return {ref: nodes[ref]["kind"] for ref in ids if needle in " ".join(nodes[ref].values()).casefold()}

    if checker:
        from seldon.lead2.walk.checker_tool import register

        register(tool, store, checker, graph, revision, candidate)
        return app
    if not workspace:
        return app

    def verify_scope():
        cursor = store.cursor()
        if (cursor.state != LEAD2_READY or cursor.candidate != candidate
                or spec.snapshot().revision != revision):
            raise ValueError("This builder session is stale. Use the plan tool from the current build turn.")

    def stamp(commit):
        return dict(revision=revision, candidate=commit)

    @tool
    def link_check(promise_id: str, check: plan_checks.Check) -> dict:
        """Link a repository-relative test file and command to a promise. Omit command for a saved walk."""
        ref = resolve(promise_id, promises, "promise")
        with store.transaction():
            verify_scope()
            definition = dict(file=plan_checks.check_file(workspace, check["file"]),
                              command=check.get("command", "").strip())
            commit = _capture(workspace, pin=True)
            rows = plan_checks.links(store, revision)
            key = next((row["check"] for _, row in rows if row["definition"] == definition), None)
            if not any(row["check"] == key and row["promise"] == ref and row["candidate"] == commit
                       for _, row in rows):
                if key is None:
                    key = store.record("lead2_plan_check_definition",
                                       dict(definition=definition, **stamp(commit)))
                store.record("lead2_plan_check",
                             dict(promise=ref, check=key, definition=definition, **stamp(commit)))
        return dict(check=key, **stamp(commit))

    @tool
    def report_result(check: str, outcome: str, evidence: str) -> dict:
        """Record what you observed after running a linked check on its captured candidate."""
        with store.transaction():
            verify_scope()
            rows = plan_checks.links(store, revision)
            key = resolve(check, {row["check"]: row["check"] for _, row in rows}, "linked check")
            commit = head()
            if (not any(row["check"] == key and row["candidate"] == commit for _, row in rows)
                    or gitwork.git(workspace, "status", "--porcelain")):
                raise ValueError(
                    f"Link {key}'s check on the current checkout, then run it and report its result.")
            ref = store.record("lead2_plan_result",
                               dict(check=key, outcome=outcome, evidence=evidence, **stamp(commit)))
        return dict(result=ref, **stamp(commit))

    @tool
    def report_fix(finding_id: str, commit: str) -> dict:
        """Link a selected finding to the fix commit. Use HEAD to capture the current work as a commit."""
        findings = {key: key for repair in repairs for key in store.read(repair)["defects"]}
        key = resolve(finding_id, findings, "selected finding")
        with store.transaction():
            verify_scope()
            label = commit.strip().lower()
            current = head()
            if label == "head":
                current = _capture(workspace, pin=True)
            else:
                resolve(label, {current: current}, "current commit")
                if gitwork.git(workspace, "status", "--porcelain"):
                    raise ValueError("Use HEAD to capture the current work before linking the fix.")
            ref = store.record("lead2_plan_fix", dict(finding=key, **stamp(current)))
        return dict(fix=ref, **stamp(current))

    return app


def main():
    scope = json.loads(sys.argv[1])
    store = Store(Path(scope.pop("project")))
    try:
        server(store, **scope).run(transport="stdio")
    finally:
        store.close()


def local_prompt(folder, scope):
    launcher = folder / "plan.py"
    source = str(Path(__file__).resolve().parents[2])
    launcher.write_text(
        "import sys\n"
        f"sys.path.insert(0, {source!r})\n"
        "from seldon.lead2.plan_tool import cli\n"
        f"cli({scope!r}, sys.argv[1:])\n", encoding="utf-8")
    if os.name == "nt":
        interpreter, script = (str(p).replace("'", "''") for p in (sys.executable, launcher))
        command = f"& '{interpreter}' '{script}'"
    else:
        command = shlex.join([sys.executable, str(launcher)])
    return ("\n\nPlan operations use a local command in this session. "
            f"Run {command} list to see the operations and input schemas. "
            f"Run {command} OPERATION ARGUMENTS_FILE with a JSON object in the file. "
            "Use this command for every plan operation named above.")


def cli(scope, args):
    """Invoke the same scoped plan operations as a local command."""
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="Read the scoped plan or report an observed check")
    parser.add_argument("operation")
    parser.add_argument("arguments", type=Path, nargs="?")
    command = parser.parse_args(args)

    async def dispatch(app):
        if command.operation == "list":
            return [tool.model_dump(mode="json", by_alias=True) for tool in await app.list_tools()]
        arguments = json.loads(command.arguments.read_bytes()) if command.arguments else {}
        result = await app.call_tool(command.operation, arguments)
        return result.model_dump(mode="json", by_alias=True)

    with_store = Store(Path(scope["project"]))
    try:
        app = server(with_store, **{key: value for key, value in scope.items() if key != "project"})
        print(json.dumps(asyncio.run(dispatch(app)), ensure_ascii=False))
    finally:
        with_store.close()
