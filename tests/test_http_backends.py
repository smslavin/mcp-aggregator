"""Regression coverage for the sse/streamable_http transports — both existed
before fieldworks-core#20's stdio work, but were only ever checked by hand.
#20 refactored _make_client's signature and generalized pooling from
HTTP-only (_run_http_pool) to _run_persistent_pool, touching this code
directly, so it's worth locking down alongside the new stdio tests."""

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import server as agg
from conftest import connect

FIXTURE = Path(__file__).parent / "fixtures" / "http_mock_backend.py"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_port(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError(f"mock backend never opened port {port}")


def _wait_for_http(port: int, timeout: float = 10.0) -> None:
    """Wait until the server on port answers an HTTP request, with any status.

    An open port isn't enough after a restart on the same port: a request
    sent at once was sometimes reset (ReadError), which failed discovery in
    one full run in about ten (#30).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
                s.sendall(
                    b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
                )
                if s.recv(12).startswith(b"HTTP/"):
                    return
        except OSError:
            pass
        time.sleep(0.05)
    raise TimeoutError(f"mock backend on port {port} never answered HTTP")


@pytest.fixture
def http_backend(request):
    """Spawn tests/fixtures/http_mock_backend.py, params: "sse" | "streamable_http"
    (backends.json's spelling — translated to FastMCP's "streamable-http" CLI flag
    below), optionally followed by the fixture's flags, e.g. ("sse", "--steps").
    Yields a backends.json-shaped dict. Subprocess teardown is a plain OS
    kill, not asyncio-task cancellation, so it isn't subject to the cross-event-loop
    hazard noted in conftest.py."""
    transport, *flags = (
        request.param if isinstance(request.param, tuple) else (request.param,)
    )
    fastmcp_transport = (
        "streamable-http" if transport == "streamable_http" else transport
    )
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(FIXTURE),
            "--transport",
            fastmcp_transport,
            "--port",
            str(port),
            *flags,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_port(port)
        path = "/sse" if transport == "sse" else "/mcp"
        yield {
            "name": "httpmock",
            "transport": transport,
            "url": f"http://127.0.0.1:{port}{path}",
        }
    finally:
        proc.kill()
        proc.wait(timeout=5)


def _text(result: agg.types.CallToolResult) -> str:
    return next(b.text for b in result.content if hasattr(b, "text"))


@pytest.mark.anyio
@pytest.mark.parametrize("http_backend", ["sse", "streamable_http"], indirect=True)
async def test_http_discovery_and_call(http_backend):
    state = await connect(http_backend)
    assert state.tools == 2 and state.status == "ready"
    entry = agg._tool_registry["httpmock__echo"]
    assert entry.transport == http_backend["transport"]
    assert entry.url == http_backend["url"]
    assert entry.command is None

    result = await agg._proxy_call("httpmock__echo", {"text": "hello"})
    assert _text(result) == "echo: hello"


@pytest.mark.anyio
@pytest.mark.parametrize("http_backend", ["streamable_http"], indirect=True)
async def test_streamable_http_persistent_pool_reuses_session(http_backend):
    state = await connect(http_backend)
    assert state.session is not None
    first = await agg._proxy_call("httpmock__call_count", {})
    second = await agg._proxy_call("httpmock__call_count", {})
    assert _text(first) == "1"
    assert _text(second) == "2"


@pytest.mark.anyio
@pytest.mark.parametrize("http_backend", ["sse"], indirect=True)
async def test_sse_backend_not_pooled(http_backend):
    """SSE backends still open a fresh connection per call."""
    state = await connect(http_backend)
    assert state.pool_task is None and state.session is None


# --- progress and titles (#51) -----------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "http_backend",
    [("sse", "--steps"), ("streamable_http", "--steps")],
    indirect=True,
)
async def test_a_backends_progress_reaches_the_caller(http_backend):
    # sse opens a connection per call; streamable_http uses the pooled session.
    await connect(http_backend)
    heard = []

    async def progress(done, total, message):
        heard.append((done, total, message))

    result = await agg._proxy_call("httpmock__steps", {}, progress=progress)
    assert _text(result) == "stepped"
    assert heard == [(1, 2, "first step"), (2, 2, "second step")]


@pytest.mark.anyio
@pytest.mark.parametrize("http_backend", [("sse", "--steps")], indirect=True)
async def test_a_client_of_the_aggregator_hears_the_backends_progress(http_backend):
    from mcp.client import Client

    await connect(http_backend)
    heard = []

    async def progress(done, total, message):
        heard.append((done, total, message))

    async with Client(agg.build_server()) as c:
        result = await c.call_tool("httpmock__steps", {}, progress_callback=progress)
        titles = {t.name: t.title for t in (await c.list_tools()).tools}
    assert not result.is_error
    assert heard == [(1, 2, "first step"), (2, 2, "second step")]
    assert titles["httpmock__steps"] == "Stepping"


@pytest.mark.anyio
@pytest.mark.parametrize("http_backend", [("sse", "--steps")], indirect=True)
async def test_tool_titles_are_forwarded(http_backend):
    await connect(http_backend)
    titles = {t.name: t.title for t in agg._tool_list}
    assert titles["httpmock__steps"] == "Stepping"
    assert titles["httpmock__echo"] is None
