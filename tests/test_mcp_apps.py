"""MCP Apps views pass through the aggregator (#9): tool _meta with the view's URI
prefixed, ui:// resources listed and read under the backend's prefix, and the
profiles applied to them as to tools."""

import asyncio
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
import uvicorn
from mcp import ClientSession, MCPError
from mcp.client.sse import sse_client

import access
import server as agg
from access import NO_ACCESS, Profile
from conftest import connect

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures"


def _backend(name: str, fixture: str = "apps_mock_backend.py") -> dict:
    return {
        "name": name,
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(FIXTURES / fixture)],
    }


VIEW = "ui://graph/apps/graph"  # ui://apps/graph from backend "graph"
SITE = Profile("site", None, read_only=False, admin=True)
PRESALES = Profile("presales", frozenset({"graph"}), read_only=True)
OTHER = Profile("other", frozenset({"mes"}), read_only=True)


def _ctx(profile: Profile | None):
    scope = {} if profile is None else {access.SCOPE_KEY: profile}
    return SimpleNamespace(session=None, request=SimpleNamespace(scope=scope))


@pytest.fixture
async def apps(monkeypatch):
    tokens = {"s": SITE, "p": PRESALES, "o": OTHER}
    monkeypatch.setattr(agg, "_access", access.Access(tokens, fallback=NO_ACCESS))
    await connect(_backend("graph"))


async def _tools(profile=SITE):
    return {
        t.name: t for t in (await agg._handle_list_tools(_ctx(profile), None)).tools
    }


async def _resources(profile=SITE):
    return {
        str(r.uri): r
        for r in (await agg._handle_list_resources(_ctx(profile), None)).resources
    }


async def _read(uri: str, profile=SITE):
    params = agg.types.ReadResourceRequestParams(uri=uri)
    return await agg._handle_read_resource(_ctx(profile), params)


async def test_tool_meta_is_forwarded_with_the_view_uri_prefixed(apps):
    tools = await _tools()
    assert tools["graph__impact"].meta == {"ui": {"resourceUri": VIEW}}
    assert tools["graph__neighbourhood"].meta == {
        "ui": {"resourceUri": VIEW, "visibility": ["app"]}
    }
    assert tools["graph__plain"].meta is None


async def test_ui_resources_are_listed_under_the_prefix_and_others_are_not(apps):
    resources = await _resources()
    assert list(resources) == [VIEW]
    assert resources[VIEW].mime_type == "text/html;profile=mcp-app"
    assert resources[VIEW].meta == {"ui": {"prefersBorder": True}}


async def test_a_view_reads_from_its_backend_under_the_prefixed_uri(apps):
    [content] = (await _read(VIEW)).contents
    assert str(content.uri) == VIEW
    assert content.mime_type == "text/html;profile=mcp-app"
    assert content.text == "<!DOCTYPE html><html><body>graph view</body></html>"


async def test_a_read_only_profile_reads_views_of_its_backends(apps):
    assert list(await _resources(PRESALES)) == [VIEW]
    assert (await _read(VIEW, PRESALES)).contents


async def test_a_profile_without_the_backend_neither_sees_nor_reads_its_view(apps):
    assert await _resources(OTHER) == {}
    with pytest.raises(agg.MCPError, match="not available"):
        await _read(VIEW, OTHER)


async def test_an_unknown_view_gets_the_same_answer(apps):
    with pytest.raises(agg.MCPError, match="not available"):
        await _read("ui://graph/apps/nothing")
    with pytest.raises(agg.MCPError, match="not available"):
        await _read("ui://nobackend/x")


async def test_the_app_only_tool_is_callable(apps):
    params = agg.types.CallToolRequestParams(
        name="graph__neighbourhood", arguments={"target": "X"}
    )
    result = await agg._handle_call_tool(_ctx(PRESALES), params)
    assert not result.is_error


async def test_a_backend_without_resources_keeps_its_tools(monkeypatch):
    await connect(_backend("plain", "annotated_mock_backend.py"))
    assert "plain__read_value" in await _tools()
    assert await _resources() == {}


async def test_removing_a_backend_drops_its_views(apps):
    await agg._remove("graph")
    assert await _resources() == {}


# --- End to end: a real client over SSE with a profile's token -----------------


@pytest.fixture
async def running(apps):
    tokens = {"site-token": SITE, "presales-token": PRESALES, "other-token": OTHER}
    port = _free_port()
    app = access.authenticate(agg.build_starlette_app(agg.build_server()), tokens)
    userver = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    task = asyncio.create_task(userver.serve())
    with anyio.fail_after(10):
        while not userver.started:
            await asyncio.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    userver.should_exit = True
    await asyncio.wait_for(task, 10)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _as_client(base: str, token: str):
    headers = {"Authorization": f"Bearer {token}"}
    async with sse_client(f"{base}/sse", headers=headers, timeout=10) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            uris = [str(r.uri) for r in (await session.list_resources()).resources]
            try:
                html = (await session.read_resource(VIEW)).contents[0].text
            except MCPError as e:
                html = f"error: {e}"
            return init.capabilities.resources is not None, tools, uris, html


async def test_a_host_follows_a_tool_to_its_view_over_sse(running):
    with anyio.fail_after(30):
        has_resources, tools, uris, html = await _as_client(running, "presales-token")
    assert has_resources
    assert tools["graph__impact"].meta["ui"]["resourceUri"] == VIEW == uris[0]
    assert html.startswith("<!DOCTYPE html>")
    with anyio.fail_after(30):
        _, tools, uris, html = await _as_client(running, "other-token")
    assert tools == {} and uris == [] and "not available" in html
