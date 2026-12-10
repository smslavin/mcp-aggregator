"""Per-client access profiles (#21): a token maps to the backends a client
sees, read-only or not, and whether it may use the management API."""

import asyncio
import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import anyio
import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import access
import server as agg
from access import FULL_ACCESS, NO_ACCESS, Profile
from conftest import connect

pytestmark = pytest.mark.anyio

FIXTURE = Path(__file__).parent / "fixtures" / "annotated_mock_backend.py"


def _backend(name: str) -> dict:
    return {
        "name": name,
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(FIXTURE)],
    }


SITE = Profile("site", None, read_only=False, admin=True)
PRESALES = Profile("presales", frozenset({"mes"}), read_only=True)
TOKENS = {"site-token": SITE, "presales-token": PRESALES}

FILE = {
    "profiles": {
        "site": {"token_env": "T_SITE", "backends": "*", "admin": True},
        "presales": {
            "token_env": "T_PRESALES",
            "backends": ["mes", "graccess"],
            "read_only": True,
        },
    }
}


@pytest.fixture(autouse=True)
def _fresh_sessions(monkeypatch):
    monkeypatch.setattr(access, "_sessions", access.OrderedDict())


# --- The profiles file ---------------------------------------------------------


async def test_tokens_come_from_the_variables_the_file_names():
    tokens = access.parse_profiles(FILE, {"T_SITE": "aaa", "T_PRESALES": " bbb "})
    assert tokens == {
        "aaa": Profile("site", None, read_only=False, admin=True),
        "bbb": Profile(
            "presales", frozenset({"mes", "graccess"}), read_only=True, admin=False
        ),
    }


async def test_a_profile_without_its_token_is_left_out(caplog):
    tokens = access.parse_profiles(FILE, {"T_SITE": "aaa"})
    assert [p.name for p in tokens.values()] == ["site"]
    assert "Profile 'presales' has no token" in caplog.text


@pytest.mark.parametrize(
    "data, error",
    [
        ({}, 'a "profiles" object'),
        ({"profiles": {"x": {"backends": "*"}}}, "token_env must name"),
        (
            {"profiles": {"x": {"token_env": "T_SITE", "readonly": True}}},
            "unknown key(s) readonly",
        ),
        (
            {"profiles": {"x": {"token_env": "T_SITE", "backends": "mes"}}},
            'backends must be "*" or a list',
        ),
        (
            {"profiles": {"x": {"token_env": "T_SITE", "backends": ["mes", ""]}}},
            'backends must be "*" or a list',
        ),
        (
            {"profiles": {"x": {"token_env": "T_SITE", "admin": "yes"}}},
            "admin must be true or false",
        ),
        ({"profiles": {"x": {"token_env": "T_NONE"}}}, "no profile has a token"),
        (
            {"profiles": {"a": {"token_env": "T_SITE"}, "b": {"token_env": "T_SAME"}}},
            "same token",
        ),
    ],
)
async def test_a_bad_file_is_refused(data, error):
    with pytest.raises(ValueError) as e:
        access.parse_profiles(data, {"T_SITE": "aaa", "T_SAME": "aaa"})
    assert error in str(e.value)


async def test_without_a_profiles_file_nothing_changes():
    assert access.load_tokens(".", {}) is None
    assert access.load_tokens(".", {"AGGREGATOR_AUTH_TOKEN": "s3cret"}) == {
        "s3cret": FULL_ACCESS
    }


async def test_the_file_is_read_relative_to_the_aggregator(tmp_path):
    (tmp_path / "profiles.json").write_text(json.dumps(FILE))
    env = {
        "AGGREGATOR_PROFILES_FILE": "profiles.json",
        "T_SITE": "aaa",
        "AGGREGATOR_AUTH_TOKEN": "ignored unless a profile names it",
    }
    assert list(access.load_tokens(str(tmp_path), env)) == ["aaa"]


async def test_a_bad_file_stops_the_aggregator(tmp_path):
    (tmp_path / "profiles.json").write_text("{not json")
    with pytest.raises(SystemExit, match="profiles.json"):
        access.load_tokens(str(tmp_path), {"AGGREGATOR_PROFILES_FILE": "profiles.json"})


async def test_an_external_bind_with_only_a_profiles_file_is_allowed(
    monkeypatch, tmp_path
):
    (tmp_path / "p.json").write_text(json.dumps(FILE))
    monkeypatch.setenv("AGGREGATOR_BIND_HOST", "10.1.2.3")
    monkeypatch.delenv("AGGREGATOR_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("AGGREGATOR_PROFILES_FILE", str(tmp_path / "p.json"))
    monkeypatch.setenv("T_SITE", "aaa")
    host, tokens = agg.load_network_settings()
    assert host == "10.1.2.3" and tokens["aaa"].name == "site"


# --- What a profile sees and may call ------------------------------------------


def _ctx(profile: Profile | None):
    scope = {} if profile is None else {access.SCOPE_KEY: profile}
    return SimpleNamespace(session=None, request=SimpleNamespace(scope=scope))


async def _names(profile) -> set[str]:
    return {t.name for t in (await agg._handle_list_tools(_ctx(profile), None)).tools}


async def _call(profile, name):
    params = agg.types.CallToolRequestParams(name=name, arguments={"tag": "x"})
    result = await agg._handle_call_tool(_ctx(profile), params)
    return result.is_error, next(b.text for b in result.content if hasattr(b, "text"))


@pytest.fixture
async def two_backends(monkeypatch):
    monkeypatch.setattr(agg, "_remember_listener", lambda session: None)
    await connect(_backend("mes"))
    await connect(_backend("galaxy"))


async def test_a_profile_sees_only_its_backends_read_only_tools(two_backends):
    assert await _names(PRESALES) == {"mes__read_value"}
    assert await _names(SITE) == {
        f"{b}__{t}"
        for b in ("mes", "galaxy")
        for t in ("read_value", "delete_thing", "unlabelled")
    }


async def test_a_call_outside_the_profile_is_refused(two_backends, caplog):
    assert await _call(PRESALES, "mes__read_value") == (False, "value of x")
    assert await _call(PRESALES, "galaxy__read_value") == (
        True,
        "Refused: galaxy__read_value is not available to this client (profile 'presales').",
    )
    # Unannotated tools count as writes.
    for tool in ("mes__delete_thing", "mes__unlabelled"):
        assert await _call(PRESALES, tool) == (
            True,
            f"Refused: {tool} can change the system and this client's access "
            "is read-only (profile 'presales').",
        )
    assert "Tool call refused — mes__delete_thing (profile presales)" in caplog.text


async def test_the_site_profile_keeps_full_access(two_backends, caplog):
    assert await _call(SITE, "galaxy__delete_thing") == (False, "deleted x")
    assert "Tool call — galaxy__delete_thing (profile site)" in caplog.text


async def test_aggregator_read_only_applies_on_top_of_every_profile(
    two_backends, monkeypatch
):
    monkeypatch.setattr(agg, "_access", access.Access(read_only=True))
    assert await _names(SITE) == {"mes__read_value", "galaxy__read_value"}
    error, text = await _call(SITE, "mes__delete_thing")
    assert error and "(AGGREGATOR_READ_ONLY)" in text


async def test_a_request_without_a_profile_gets_the_fallback(two_backends, monkeypatch):
    # With a profiles file the fallback is no access: nothing slips through.
    monkeypatch.setattr(agg, "_access", access.Access(fallback=NO_ACCESS))
    assert await _names(None) == set()
    assert (await _call(None, "mes__read_value"))[0]
    # Without one (and for a stdio client) it is full access, as before #21.
    monkeypatch.setattr(agg, "_access", access.Access(fallback=FULL_ACCESS))
    assert len(await _names(None)) == 6


async def test_the_policy_is_set_once_from_the_environment():
    # #27: the fallback, read-only and the tokens come from one place.
    profiles = {"AGGREGATOR_PROFILES_FILE": "profiles.json"}
    assert access.load_access(TOKENS, profiles).fallback is NO_ACCESS
    # Over stdio the client started the aggregator itself.
    assert access.load_access(TOKENS, profiles, stdio=True).fallback is FULL_ACCESS
    assert access.load_access(None, {}).fallback is FULL_ACCESS
    assert access.load_access(None, {"AGGREGATOR_READ_ONLY": "yes"}).read_only
    assert not access.load_access(None, {"AGGREGATOR_READ_ONLY": "0"}).read_only
    assert access.load_access(TOKENS, {}).tokens is TOKENS


async def test_a_management_request_needs_an_admin_profile():
    policy = access.Access(fallback=NO_ACCESS)
    admin = Profile("site", None, admin=True)
    assert policy.admin_refusal({access.SCOPE_KEY: admin}) is None
    assert policy.admin_refusal({}) is NO_ACCESS


# --- Tokens, the management API and sessions -----------------------------------


def _client(app, tokens=TOKENS):
    return TestClient(access.authenticate(app, tokens))


def _auth(token):
    return {"Authorization": f"Bearer {token}"} if token else {}


def _management():
    async def ok(request):
        return PlainTextResponse("ok")

    return Starlette(
        routes=[
            Route("/backends", agg.admin_only(ok), methods=["GET", "POST"]),
            Route("/backends/{name}/refresh", agg.admin_only(ok), methods=["POST"]),
        ]
    )


@pytest.mark.parametrize(
    "token, status",
    [("site-token", 200), ("presales-token", 403), ("wrong", 401), (None, 401)],
)
async def test_the_management_api_needs_an_admin_token(token, status):
    client = _client(_management())
    assert client.get("/backends", headers=_auth(token)).status_code == status
    assert client.post("/backends", headers=_auth(token)).status_code == status
    assert (
        client.post("/backends/mes/refresh", headers=_auth(token)).status_code == status
    )


async def test_every_management_route_is_admin_only():
    app = agg.build_starlette_app(agg.build_server())
    with TestClient(access.authenticate(app, TOKENS)) as client:
        for method, path in [
            ("GET", "/backends"),
            ("POST", "/backends"),
            ("POST", "/backends/reload"),
            ("POST", "/backends/refresh"),
            ("POST", "/backends/x/refresh"),
            ("DELETE", "/backends/x"),
        ]:
            assert (
                client.request(
                    method, path, headers=_auth("presales-token")
                ).status_code
                == 403
            ), path


async def test_the_bearer_scheme_is_case_insensitive_and_needs_the_whole_token():
    client = _client(_management())
    assert (
        client.get(
            "/backends", headers={"Authorization": "bearer site-token"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/backends", headers={"Authorization": "Bearer site-toke"}
        ).status_code
        == 401
    )
    assert (
        client.get("/backends", headers={"Authorization": "site-token"}).status_code
        == 401
    )


def _session_app():
    """/mcp names a session in a header, as Streamable HTTP does; /sse in its
    first event, as SSE does; /messages/ continues one."""

    async def mcp(request):
        return Response("ok", headers={"mcp-session-id": "s-1"})

    async def sse(request):
        async def events():
            yield b"event: endpoint\r\ndata: /messages/?session_id=abc123\r\n\r\n"
            # A later event, such as a tool result, may mention another id.
            yield b'event: message\r\ndata: {"text": "see /messages/?session_id=def456"}\r\n\r\n'

        return StreamingResponse(events(), media_type="text/event-stream")

    async def messages(request):
        return PlainTextResponse("accepted")

    return Starlette(
        routes=[
            Route("/mcp", mcp, methods=["GET", "POST"]),
            Route("/sse", sse),
            Route("/messages/", messages, methods=["POST"]),
        ]
    )


async def test_a_streamable_http_session_stays_with_its_token():
    client = _client(_session_app())
    assert client.post("/mcp", headers=_auth("presales-token")).status_code == 200
    later = {"mcp-session-id": "s-1"}
    # Bound when the server named it, before its owner sent anything on it.
    assert (
        client.post("/mcp", headers={**later, **_auth("site-token")}).status_code == 403
    )
    assert (
        client.post("/mcp", headers={**later, **_auth("presales-token")}).status_code
        == 200
    )


async def test_an_sse_session_stays_with_its_token():
    client = _client(_session_app())
    assert client.get("/sse", headers=_auth("presales-token")).status_code == 200
    post = "/messages/?session_id=abc123"
    # Bound by its endpoint event, before its owner sent anything on it.
    assert client.post(post, headers=_auth("site-token")).status_code == 403
    assert client.post(post, headers=_auth("presales-token")).status_code == 200


async def test_only_the_sse_endpoint_event_names_a_session():
    client = _client(_session_app())
    assert client.get("/sse", headers=_auth("presales-token")).status_code == 200
    # def456 came in a later event: it is nobody's session yet.
    assert (
        client.post(
            "/messages/?session_id=def456", headers=_auth("site-token")
        ).status_code
        == 200
    )


async def test_a_session_the_aggregator_didnt_see_named_is_bound_on_first_use():
    client = _client(_session_app())
    headers = {"mcp-session-id": "s-unseen"}
    assert (
        client.post("/mcp", headers={**headers, **_auth("site-token")}).status_code
        == 200
    )
    assert (
        client.post("/mcp", headers={**headers, **_auth("presales-token")}).status_code
        == 403
    )


async def test_the_session_table_is_bounded(monkeypatch):
    monkeypatch.setattr(access, "MAX_SESSIONS", 3)
    for i in range(5):
        access._bind(f"s{i}", SITE)
    assert list(access._sessions) == ["s2", "s3", "s4"]


async def test_a_client_opening_sessions_pushes_out_only_its_own(monkeypatch):
    # #25: dropping the oldest of all let one client unbind everyone else's.
    monkeypatch.setattr(access, "MAX_SESSIONS", 3)
    monkeypatch.setattr(access, "_sessions", access.OrderedDict())
    access._bind("site-1", SITE)
    for i in range(10):
        access._bind(f"p{i}", PRESALES)
    assert "site-1" in access._sessions
    assert access._sessions["site-1"] is SITE
    assert len(access._sessions) == 3


async def test_a_second_session_id_is_refused():
    # #25: the check read the first value, the SSE transport routes on the last.
    client = _client(_session_app())
    assert client.get("/sse", headers=_auth("site-token")).status_code == 200
    ambiguous = client.post(
        "/messages/?session_id=mine&session_id=abc123", headers=_auth("presales-token")
    )
    assert ambiguous.status_code == 400
    assert (
        client.post(
            "/messages/?session_id=abc123", headers=_auth("presales-token")
        ).status_code
        == 403
    )


async def test_a_second_session_header_is_refused():
    client = _client(_session_app())
    headers = [
        ("mcp-session-id", "mine"),
        ("mcp-session-id", "s-1"),
        ("authorization", "Bearer presales-token"),
    ]
    assert client.post("/mcp", headers=headers).status_code == 400


async def test_profile_backend_names_no_backend_has_are_warned_about(caplog):
    # #28: the example's "docs" matched no backend and gave an empty tool list.
    docs = Profile("docs", frozenset({"docs", "mesdocs"}), read_only=True)
    tokens = {"a": SITE, "b": docs, "c": docs}
    warnings = access.warn_unknown_backends(tokens, ["mes", "spdocs", "mesdocs"])
    assert warnings == [
        "Profile 'docs' names backend(s) that don't exist: docs (backends: mes, mesdocs, spdocs)"
    ]
    assert warnings[0] in caplog.text
    assert access.warn_unknown_backends(None, ["mes"]) == []


ROOT = Path(__file__).parent.parent
EXAMPLES = ["profiles.example.json", "profiles.demo-vm.example.json"]


def _example(name):
    return json.loads((ROOT / name).read_text())


@pytest.mark.parametrize("example", EXAMPLES)
async def test_the_example_profiles_name_only_production_backends(example):
    profiles = _example(example)["profiles"]
    production = {
        b["name"]
        for b in json.loads((ROOT / "backends.production.example.json").read_text())
    }
    # The docs servers' names, from aveva-docs-kg's "Serving the demo site": stdio
    # entries with machine paths, so not in the example a fresh install copies.
    production |= {"spdocs", "mesdocs"}
    for name, entry in profiles.items():
        if entry["backends"] != "*":
            assert set(entry["backends"]) <= production, name


async def test_the_shared_example_gives_outside_clients_no_write_access():
    # #40: shared machines (Azure, Skytap, MDDEMO) copy profiles.example.json.
    # Only the site's admin profile may write there; builder lives in the
    # demo-VM example, for a person's own isolated VM.
    env = {
        e["token_env"]: f"t-{n}" for n, e in _example(EXAMPLES[0])["profiles"].items()
    }
    for profile in access.parse_profiles(_example(EXAMPLES[0]), env).values():
        assert profile.admin or profile.read_only, profile.name


async def test_the_demo_vm_builder_profile_loads_read_write_without_admin():
    env = {
        "AGGREGATOR_AUTH_TOKEN": "site",
        "AGG_TOKEN_BUILDER": "builder",
        "AGG_TOKEN_DOCS": "docs",
    }
    tokens = access.parse_profiles(_example(EXAMPLES[1]), env)
    builder = tokens["builder"]
    assert builder == Profile("builder", frozenset({"graccess", "mes"}))
    assert not builder.read_only and not builder.admin
    policy = access.Access(tokens=tokens)
    assert policy.refusal(builder, "graccess", "create_object", False) is None
    assert policy.refusal(builder, "opcua", "read_node", True) is not None
    assert policy.admin_refusal({access.SCOPE_KEY: builder}) is builder


# --- End to end: real clients, both transports ----------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def running(two_backends, monkeypatch):
    """The aggregator's app with profiles, served on a free port."""
    monkeypatch.setattr(agg, "_access", access.Access(TOKENS, fallback=NO_ACCESS))
    port = _free_port()
    app = access.authenticate(agg.build_starlette_app(agg.build_server()), TOKENS)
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


async def _streamable_tools(base, token):
    async with httpx2.AsyncClient(headers=_auth(token), timeout=10) as http:
        async with streamable_http_client(f"{base}/mcp", http_client=http) as (
            read,
            write,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                result = await session.call_tool("mes__delete_thing", {"tag": "x"})
                return names, result.is_error


async def _sse_tools(base, token):
    async with sse_client(f"{base}/sse", headers=_auth(token), timeout=10) as (
        read,
        write,
    ):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            result = await session.call_tool("mes__delete_thing", {"tag": "x"})
            return names, result.is_error


@pytest.mark.parametrize("connect_with", [_streamable_tools, _sse_tools])
async def test_each_transport_carries_the_callers_profile(running, connect_with):
    # The profile reaches the tool handlers through the MCP request context
    # on both transports; a gap there would show as no tools (the fallback).
    with anyio.fail_after(30):
        assert await connect_with(running, "presales-token") == (
            {"mes__read_value"},
            True,
        )
        names, refused = await connect_with(running, "site-token")
    assert len(names) == 6 and not refused
