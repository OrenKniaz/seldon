"""C14/C26: transport the core checker's scoped execution tool."""

import json
import os
import shlex
import sys
from pathlib import Path

from seldon.shared.store import Store


def server(store, revision, candidate, checker):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from seldon.lead2.walk.lean_proof import register

    app = MCPServer("plan")

    def tool(fn):
        async def call(test_file: str) -> dict:
            try:
                return fn(test_file)
            except ValueError as error:
                raise ToolError(str(error)) from error
        return app.tool(name=fn.__name__, description=fn.__doc__)(call)

    register(tool, store, checker, revision, candidate)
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
