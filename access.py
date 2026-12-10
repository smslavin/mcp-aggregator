"""Who may call what: bearer tokens mapped to access profiles (#21).

A profile names the backends a client sees, whether it gets only read-only
tools, and whether it may use the management API. One aggregator then serves
the site (every tool, admin) and outside clients such as Claude Desktop (a
read-only subset), at once. Claude Desktop's own per-tool allow/ask/block
settings belong to its user, so the profile here is the control.

With AGGREGATOR_PROFILES_FILE set, every request needs a token from that file,
loopback included. Without it nothing changes: AGGREGATOR_AUTH_TOKEN, if set,
is the one token, and it gets full access (AGGREGATOR_READ_ONLY still applies
to every profile on top of its own setting).

The profiles file holds no tokens, only the names of the environment
variables that do, so it can be committed or copied between machines:

    {"profiles": {
        "site":     {"token_env": "AGGREGATOR_AUTH_TOKEN", "backends": "*", "admin": true},
        "presales": {"token_env": "AGG_TOKEN_PRESALES", "backends": ["mes", "graccess"],
                     "read_only": true}}}
"""

import hmac
import json
import logging
import os
import re
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import parse_qsl

from starlette.responses import JSONResponse

logger = logging.getLogger("mcp-aggregator")

SCOPE_KEY = "aggregator.profile"
"""Where authenticate() leaves the caller's Profile in the ASGI scope."""


@dataclass(frozen=True)
class Profile:
    name: str
    backends: frozenset[str] | None  # None: every backend
    read_only: bool = False
    admin: bool = False

    def sees(self, backend: str) -> bool:
        return self.backends is None or backend in self.backends


FULL_ACCESS = Profile("default", None, read_only=False, admin=True)
"""Without a profiles file: what every caller gets, as before #21."""

NO_ACCESS = Profile("none", frozenset(), read_only=True, admin=False)
"""With a profiles file, a request that somehow carries no profile."""


def read_only_env(environ=os.environ) -> bool:
    """AGGREGATOR_READ_ONLY=1/true/yes: every tool not marked read-only is hidden and refused."""
    return environ.get("AGGREGATOR_READ_ONLY", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


@dataclass(frozen=True)
class Access:
    """The whole access policy, fixed at startup (#27).

    tokens: token -> Profile, or None for no auth. fallback: the profile of a
    request that carries none (a stdio client, or with a profiles file
    anything that slipped past authenticate()). read_only: AGGREGATOR_READ_ONLY,
    applied on top of every profile. The policy used to be split: Profile
    here, and how read-only combined, who was admin and the fallback in
    server.py, which also re-read AGGREGATOR_READ_ONLY on every call.
    """

    tokens: dict[str, Profile] | None = None
    fallback: Profile = FULL_ACCESS
    read_only: bool = False

    def profile_of(self, scope) -> Profile:
        """The profile authenticate() put in the ASGI scope, else the fallback."""
        return profile_of(scope, self.fallback)

    def refusal(
        self, profile: Profile, backend: str, tool: str, tool_read_only: bool
    ) -> str | None:
        """Why this profile may not see or call the tool, or None."""
        if not profile.sees(backend):
            return f"Refused: {tool} is not available to this client (profile '{profile.name}')."
        if tool_read_only:
            return None
        if self.read_only:
            return (
                f"Refused: {tool} can change the system and this "
                "aggregator is running read-only (AGGREGATOR_READ_ONLY)."
            )
        if profile.read_only:
            return (
                f"Refused: {tool} can change the system and this client's access "
                f"is read-only (profile '{profile.name}')."
            )
        return None

    def admin_refusal(self, scope) -> Profile | None:
        """None when the request may use the management API, else its profile."""
        profile = self.profile_of(scope)
        return None if profile.admin else profile


def load_access(
    tokens: dict[str, Profile] | None, environ=os.environ, *, stdio: bool = False
) -> Access:
    """The policy for this process, from load_tokens()'s result and the environment.

    With a profiles file, a request without a profile gets nothing, except
    over stdio, where the client is the process that started this one.
    """
    profiles = bool(environ.get("AGGREGATOR_PROFILES_FILE", "").strip())
    return Access(
        tokens=tokens,
        fallback=NO_ACCESS if profiles and not stdio else FULL_ACCESS,
        read_only=read_only_env(environ),
    )


_KEYS = {"token_env", "backends", "read_only", "admin"}


def _profile(name, entry) -> tuple[str, Profile]:
    """(token_env, Profile) from one entry of the file. Raises ValueError."""
    if not isinstance(entry, dict):
        raise ValueError(f"profile {name!r} must be an object")
    unknown = set(entry) - _KEYS
    if unknown:
        raise ValueError(
            f"profile {name!r}: unknown key(s) {', '.join(sorted(unknown))}"
        )
    token_env = entry.get("token_env")
    if not isinstance(token_env, str) or not token_env.strip():
        raise ValueError(
            f"profile {name!r}: token_env must name an environment variable"
        )
    backends = entry.get("backends", "*")
    if backends == "*":
        allowed = None
    elif isinstance(backends, list) and all(isinstance(b, str) and b for b in backends):
        allowed = frozenset(backends)
    else:
        raise ValueError(
            f'profile {name!r}: backends must be "*" or a list of backend names'
        )
    flags = {}
    for key in ("read_only", "admin"):
        value = entry.get(key, False)
        if not isinstance(value, bool):
            raise ValueError(f"profile {name!r}: {key} must be true or false")
        flags[key] = value
    return token_env.strip(), Profile(name, allowed, **flags)


def parse_profiles(data, environ=os.environ) -> dict[str, Profile]:
    """Token -> Profile from a profiles file's contents. Raises ValueError.

    A profile whose token variable is unset or empty is left out with a
    warning, so one file can serve machines that don't give every client
    access. At least one profile must have a token, and no two may share one.
    """
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ValueError('must be an object with a "profiles" object')
    tokens: dict[str, Profile] = {}
    for name, entry in data["profiles"].items():
        token_env, profile = _profile(name, entry)
        token = environ.get(token_env, "").strip()
        if not token:
            logger.warning(
                "Profile '%s' has no token (%s is unset): nobody can use it",
                name,
                token_env,
            )
            continue
        if token in tokens:
            raise ValueError(
                f"profiles {tokens[token].name!r} and {name!r} have the same token"
            )
        tokens[token] = profile
    if not tokens:
        raise ValueError(
            "no profile has a token: set the environment variables its token_env names"
        )
    return tokens


def load_tokens(base_dir: str, environ=os.environ) -> dict[str, Profile] | None:
    """Token -> Profile for this process; None means no auth (loopback only).

    From AGGREGATOR_PROFILES_FILE (relative to base_dir) when set, else
    AGGREGATOR_AUTH_TOKEN as the one full-access token. Exits on a bad file.
    """
    path = environ.get("AGGREGATOR_PROFILES_FILE", "").strip()
    if not path:
        token = environ.get("AGGREGATOR_AUTH_TOKEN", "").strip()
        return {token: FULL_ACCESS} if token else None
    if not os.path.isabs(path):
        path = os.path.join(base_dir, path)
    try:
        with open(path) as f:
            data = json.load(f)
        tokens = parse_profiles(data, environ)
    except (OSError, ValueError) as e:
        raise SystemExit(f"{path}: {e}") from None
    for token, p in tokens.items():
        logger.info(
            "Profile '%s': backends %s, %s%s",
            p.name,
            "all" if p.backends is None else ", ".join(sorted(p.backends)) or "none",
            "read-only" if p.read_only else "read-write",
            ", admin" if p.admin else "",
        )
    return tokens


def warn_unknown_backends(tokens: dict[str, Profile] | None, names) -> list[str]:
    """Warn about each profile's backend names that no backend has (#28).

    A misspelt or copied name, such as the example's old "docs" where the
    backends are "spdocs" and "mesdocs", otherwise gives that client an empty
    tool list with no sign why. Returns the warnings.
    """
    warnings = []
    known = set(names)
    for p in {id(p): p for p in (tokens or {}).values()}.values():
        missing = sorted((p.backends or frozenset()) - known)
        if missing:
            warnings.append(
                f"Profile '{p.name}' names backend(s) that don't exist: {', '.join(missing)}"
                f" (backends: {', '.join(sorted(known)) or 'none'})"
            )
    for w in warnings:
        logger.warning(w)
    return warnings


# --- Sessions --------------------------------------------------------------
# A Streamable HTTP or SSE session belongs to the profile that opened it: a
# later request on it with another client's token is refused, so a session id
# can't be carried over to a token with more access.

MAX_SESSIONS = 4096
_sessions: "OrderedDict[str, Profile]" = OrderedDict()
_SSE_SESSION = re.compile(rb"session_id=([0-9a-fA-F-]+)")


def _bind(session_id: str, profile: Profile) -> bool:
    """Bind a session to a profile; False when it belongs to another one.

    A full table makes room by dropping the profile's own oldest session (#25).
    Dropping the oldest of all let one client, opening sessions in a loop,
    push every other client's bindings out; an unbound session is then bound
    to whoever uses it next.
    """
    bound = _sessions.get(session_id)
    if bound is None:
        _sessions[session_id] = profile
        while len(_sessions) > MAX_SESSIONS:
            own = next((s for s, p in _sessions.items() if p is profile), None)
            if own is None or own == session_id:
                _sessions.popitem(last=False)
            else:
                del _sessions[own]
        return True
    _sessions.move_to_end(session_id)
    return bound is profile


class AmbiguousSession(ValueError):
    """A request that names its session more than once."""


def _session_of(scope) -> str | None:
    """The session a request continues: Streamable HTTP's header, SSE's query.

    Raises AmbiguousSession for more than one header, or more than one
    session_id (#25): this check read the first, the SSE transport routes on
    the last, so a second value carried a request into another client's
    session.
    """
    ids = [v for k, v in scope.get("headers", []) if k == b"mcp-session-id"]
    if len(ids) > 1:
        raise AmbiguousSession("more than one mcp-session-id header")
    if ids:
        return ids[0].decode("latin-1")
    if scope.get("path", "").startswith("/messages"):
        query = scope.get("query_string", b"").decode("latin-1")
        values = [
            v for k, v in parse_qsl(query, keep_blank_values=True) if k == "session_id"
        ]
        if len(values) > 1:
            raise AmbiguousSession("more than one session_id")
        if values:
            return values[0]
    return None


def _bearer(scope) -> bytes:
    supplied = next(
        (v for k, v in scope.get("headers", []) if k == b"authorization"), b""
    )
    return supplied[7:] if supplied[:7].lower() == b"bearer " else b""


def authenticate(
    app, tokens: dict[str, Profile] | None, unauthenticated: Profile = FULL_ACCESS
):
    """ASGI wrapper: resolve the caller's token to a Profile, or answer 401.

    The profile goes into the scope under SCOPE_KEY, for the tool handlers
    (through the MCP request context) and the management routes. With no
    tokens, every request gets `unauthenticated`.
    """
    candidates = [(t.encode(), p) for t, p in (tokens or {}).items()]

    def resolve(scope) -> Profile | None:
        supplied = _bearer(scope)
        found = None
        for token, profile in candidates:  # every one compared: no early exit to time
            if hmac.compare_digest(supplied, token):
                found = profile
        return found

    async def guarded(scope, receive, send):
        if scope.get("type") != "http":
            await app(scope, receive, send)
            return
        if tokens is None:
            await app(dict(scope, **{SCOPE_KEY: unauthenticated}), receive, send)
            return
        profile = resolve(scope)
        if profile is None:
            await JSONResponse({"error": "unauthorized"}, status_code=401)(
                scope, receive, send
            )
            return
        try:
            session = _session_of(scope)
        except AmbiguousSession as e:
            logger.warning(
                "Refused %s %s from profile '%s': %s",
                scope.get("method"),
                scope.get("path"),
                profile.name,
                e,
            )
            await JSONResponse({"error": str(e)}, status_code=400)(scope, receive, send)
            return
        if session is not None and not _bind(session, profile):
            logger.warning(
                "Refused %s %s: session belongs to another profile than '%s'",
                scope.get("method"),
                scope.get("path"),
                profile.name,
            )
            await JSONResponse(
                {"error": "session belongs to another client"}, status_code=403
            )(scope, receive, send)
            return

        sse_named = False

        async def bind_new_session(message):
            # Bind a session the moment the server names it, before the
            # client can send anything on it: Streamable HTTP in a response
            # header, SSE in its first event (later events are tool results,
            # whose text mustn't be read as a session id).
            nonlocal sse_named
            if message["type"] == "http.response.start":
                for k, v in message.get("headers", []):
                    if k.lower() == b"mcp-session-id":
                        _bind(v.decode("latin-1"), profile)
            elif (
                message["type"] == "http.response.body"
                and scope.get("path") == "/sse"
                and not sse_named
            ):
                match = _SSE_SESSION.search(message.get("body", b""))
                if match:
                    sse_named = True
                    _bind(match.group(1).decode("ascii"), profile)
            await send(message)

        await app(dict(scope, **{SCOPE_KEY: profile}), receive, bind_new_session)

    return guarded


def profile_of(scope, fallback: Profile) -> Profile:
    """The profile authenticate() put in scope, else fallback."""
    if isinstance(scope, dict):
        found = scope.get(SCOPE_KEY)
        if isinstance(found, Profile):
            return found
    return fallback
