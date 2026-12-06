"""A backend that requires a bearer token (#26).

With the two-machine split, mes-mcp, GRAccessMCP and the MQTT/OPC-UA servers
listen on the network. A backends-file entry's token_env names the
environment variable that holds the backend's token; the aggregator sends it
as Authorization: Bearer on every connection to that backend.
"""

import subprocess
import sys

import pytest

import server as agg
from conftest import connect
from test_http_backends import FIXTURE, _free_port, _wait_for_port

pytestmark = pytest.mark.anyio

TOKEN = "backend-s3cret"


@pytest.fixture(params=["sse", "streamable_http"])
def guarded_backend(request):
    """The HTTP mock backend, refusing every request without TOKEN."""
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(FIXTURE),
            "--transport",
            "streamable-http" if request.param == "streamable_http" else "sse",
            "--port",
            str(port),
            "--token",
            TOKEN,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_port(port)
        path = "/sse" if request.param == "sse" else "/mcp"
        config = {"name": "guarded", "url": f"http://127.0.0.1:{port}{path}"}
        if request.param != "sse":
            config["transport"] = request.param
        yield config
    finally:
        proc.kill()
        proc.wait(timeout=5)


def _text(result) -> str:
    return next(b.text for b in result.content if hasattr(b, "text"))


async def test_the_token_reaches_the_backend(guarded_backend, monkeypatch):
    monkeypatch.setenv("BACKEND_TOKEN_GUARDED", TOKEN)
    await connect(dict(guarded_backend, token_env="BACKEND_TOKEN_GUARDED"))
    # sse: a connection per call; streamable_http: the pooled session.
    result = await agg._proxy_call("guarded__echo", {"text": "hi"})
    assert _text(result) == "echo: hi"


async def test_without_the_token_the_backend_refuses(guarded_backend):
    state = agg._add(guarded_backend, "file")
    assert not await agg._activate(state)
    # sse names the 401; mcp's streamable_http client reports only "Server
    # returned an error response".
    assert state.status == "pending" and state.last_error


async def test_an_unset_token_variable_is_named(guarded_backend, monkeypatch):
    monkeypatch.delenv("BACKEND_TOKEN_GUARDED", raising=False)
    state = agg._add(dict(guarded_backend, token_env="BACKEND_TOKEN_GUARDED"), "file")
    assert not await agg._activate(state)
    assert (
        "BACKEND_TOKEN_GUARDED, the backend's token_env, is unset" in state.last_error
    )


@pytest.mark.parametrize(
    "entry, message",
    [
        (
            {"name": "a", "transport": "stdio", "command": "x", "token_env": "T"},
            "token_env is for sse and streamable_http",
        ),
        ({"name": "a", "url": "http://h/sse", "token_env": ""}, "must name"),
        ({"name": "a", "url": "http://h/sse", "token_env": 5}, "must name"),
    ],
)
async def test_a_bad_token_env_is_refused(entry, message):
    with pytest.raises(ValueError, match=message):
        agg.check_backend(entry)


async def test_the_management_api_cannot_set_a_token_env(monkeypatch):
    # It would send any of the aggregator's variables, its own tokens
    # included, to a URL of the caller's choosing.
    from test_network_auth import _management

    called = []
    monkeypatch.setattr(agg, "_activate", lambda s: called.append(s))
    body = {"name": "x", "url": "http://h/sse", "token_env": "AGGREGATOR_AUTH_TOKEN"}
    response = _management().post("/backends", json=body)
    assert response.status_code == 403
    assert called == [] and "x" not in agg._states
