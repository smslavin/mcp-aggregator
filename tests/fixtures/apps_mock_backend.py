"""MCP server over stdio serving an MCP Apps view, for the pass-through tests (#9):
a ui:// resource, a read-only tool linked to it, an app-only tool linked to it, a plain
tool, and a file:// resource that must not be passed. Spawned as a subprocess by tests.
"""

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

mcp = MCPServer("apps-mock-backend")

VIEW = "ui://apps/graph"
HTML = "<!DOCTYPE html><html><body>graph view</body></html>"
READ = ToolAnnotations(readOnlyHint=True)


@mcp.resource(
    VIEW,
    name="graph",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": True}},
)
def graph_view() -> str:
    return HTML


@mcp.resource("file:///notes.txt", name="notes", mime_type="text/plain")
def notes() -> str:
    return "not a view"


@mcp.tool(annotations=READ, meta={"ui": {"resourceUri": VIEW}})
def impact(target: str) -> str:
    """What depends on target."""
    return f"impact of {target}"


@mcp.tool(annotations=READ, meta={"ui": {"resourceUri": VIEW, "visibility": ["app"]}})
def neighbourhood(target: str) -> str:
    """For the view only."""
    return f"around {target}"


@mcp.tool(annotations=READ)
def plain(target: str) -> str:
    """No view."""
    return f"plain {target}"


if __name__ == "__main__":
    mcp.run("stdio")
