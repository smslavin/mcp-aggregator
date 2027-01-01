# Changelog

Changes that affect how mcp-aggregator is installed, configured or used. Issue and PR numbers refer to this repository unless another is named. Each release's notes on GitHub hold the full upgrade steps.

## 3.4.0 (2027-01-01)

Upgrading from 3.3.0: pull and restart the aggregator service. No setting changes.

- **Backends' progress reaches the client** (#51). A backend's `notifications/progress` during a tool call now pass through to the client that made the call (pooled and one-off connections alike); before, the aggregator dropped them. Clients that send no progress token get none, as before. agent-chat-core 0.21.0 shows them in the chat while the call runs (smslavin/agent-chat-core#74).
- **Tool titles are forwarded** (#51). Each tool's `title` in `tools/list` is the backend's, for clients to show a readable name.
- **MCP Apps views pass through** (#9). A backend's `ui://` resources are listed and read under its prefix (`ui://<backend>/<rest>`), and each tool's `_meta` is forwarded with its view renamed the same way, so Claude Desktop draws a backend's views through the aggregator (first: graccess-mcp's dependency graph, smslavin/graccess-mcp#228). Profiles apply to views as to tools; reading one is a read. **Client contract:** tools now carry `_meta` when their backend sets it, and the aggregator advertises the `resources` capability. Clients that don't use either are unaffected.
- **No Starlette deprecation warning at startup** (#45). The service logged a `StarletteDeprecationWarning` on every start, because its app lifespan was an async generator, a form Starlette 1.8 deprecates. It is now an `asynccontextmanager`; startup and shutdown behave as before, and a test now covers shutdown.

## 3.3.0 (2026-12-10)

Upgrading from 3.2.0: pull; no restart and no setting changes (only the example profiles, docs and install scripts changed). For a pre-sales VM that one person owns, see the README's "Write access for Claude Desktop: isolated demo VMs only". Set `AGENT_RECON_SERVICE_PREFIX` only on a machine whose services use another prefix; without it nothing changes.

- **A `builder` profile for isolated demo VMs** (#40). Pre-sales building demos with Claude Desktop need write tools, and the only outside-client profile, `presales`, is read-only. `profiles.demo-vm.example.json` adds `builder` (`graccess` and `mes`, read-write, not admin, token in `AGG_TOKEN_BUILDER`) for a VM one person owns. `profiles.example.json`, which shared machines copy, is unchanged and keeps every outside client read-only; a test now holds it to that. The README no longer says Claude Desktop has no confirmation step: it has per-tool allow/ask/block settings, but they belong to its user, so the profile is the control.
- **`AGENT_RECON_SERVICE_PREFIX` sets the default service prefix** (#30). The `-ServicePrefix` default, `"AVEVA Agent Recon"`, was written into every installer and uninstaller across six repos, so a site with another prefix had to pass it to each one. They now read the machine environment variable `AGENT_RECON_SERVICE_PREFIX` first; unset, nothing changes, and `-ServicePrefix` still wins over it.

## 3.2.0 (2026-12-06)

Upgrading from 3.1.0: pull and restart the service; no setting changes. `AGGREGATOR_READ_ONLY` is now read once at startup, so a change to it needs a restart, like every other setting. A backend that should get a token needs `token_env` in its backends-file entry and the variable set for the service (README, "Backends that need a token").

- **A stdio backend whose process dies is started again** (#33). The session then refused every call with `Connection closed`, and `GET /backends` still showed the backend `ready`, until it was removed and reloaded by hand; on MDDEMO a crashed docs server stayed down that way. The pool now hears the process end and starts it again within a few seconds, with the 2 s pause between tries it uses for other drops. Calls made meanwhile wait for the new process. A call that was out when the process died fails with a message that it may or may not have run, and is never sent again, since it may have been a write.
- **The access policy is one object, set at startup** (#27). `access.Access` holds the tokens, the profile of a request that carries none, and `AGGREGATOR_READ_ONLY`, and answers what a profile may see, call and manage. That used to be split between `access.py` and `server.py`, which also re-read `AGGREGATOR_READ_ONLY` on every call. Behaviour is unchanged, except that a change to `AGGREGATOR_READ_ONLY` now takes a restart, as every other setting does.
- **A backend entry can send a token** (#26). With `token_env` set to the name of an environment variable, the aggregator sends that variable's value as `Authorization: Bearer` on every connection to an `sse` or `streamable_http` backend, so a backend on another machine can refuse requests without it. While the variable is unset the backend stays pending and its status names the variable. Only the backends file can set `token_env`; `POST /backends` refuses it with `403`. The backends themselves don't check a token yet.
- **`install_service.ps1` refuses to install beside an older aggregator** (#29). With the old `AVEVA Demo McpAggregator` still there, it installed a second aggregator on port 8100. The new one couldn't bind, so NSSM restarted it every 60 s, and after a reboot whichever started first won. The script now refuses, before changing anything, while the aggregator exists under another `-ServicePrefix`, and gives the command that removes it. It also refuses while anything else holds the port. The check, `scripts/ServiceConflicts.ps1`, is the same file in mes-mcp, graccess-mcp and agent-chat-ui.
- **A session can't be taken over with a second `session_id`** (#25). The check that a session stays with its token read the first `session_id` in the query, and the SSE transport routes on the last, so `?session_id=<own>&session_id=<another's>` put messages into another client's session. A request that names its session twice, in the query or the `mcp-session-id` header, now gets `400`. A full session table (4,096) now drops the client's own oldest session, not the oldest of all, so one client opening sessions in a loop can no longer unbind everyone else's.
- **A profile's unknown backend names are logged** (#28). `profiles.example.json` and the README used `docs`, which no backend has: copied, it gave that client an empty tool list with no warning. The aggregator now warns at startup and after each reload about each name no backend has, and the example uses `spdocs` and `mesdocs`.

## 3.1.0 (2026-12-03)

Upgrading from 3.0.0: pull and restart the service; no setting changes. To move the service to its new name, follow agent-chat-ui's `docs/INSTALL.md`, Part 1.

- **Each token can have its own access** (#21). `AGGREGATOR_PROFILES_FILE` maps tokens to profiles: the backends a client sees (`"*"` or a list), `read_only`, and `admin` for the management API. One aggregator can then serve the site with full access and an outside client, such as a pre-sales Claude Desktop, with a read-only subset. `profiles.example.json` is a sample.
  - The file holds no tokens, only the names of the environment variables that hold them. A profile whose variable is unset is left out with a warning; two profiles may not share a token.
  - Once the file is set, every request needs a token, loopback included. Point the site's profile at `AGGREGATOR_AUTH_TOKEN`, and the site and the products' installers keep working with the token they already send.
  - The management API needs an admin profile; others get `403`.
  - A Streamable HTTP or SSE session stays with the token that opened it; a request on it with another token gets `403`.
  - The log names the profile on every tool call.
  - Without the file nothing changes: `AGGREGATOR_AUTH_TOKEN` is the one full-access token, and `AGGREGATOR_READ_ONLY` applies as before.
- **Services are named `AVEVA Agent Recon …`** (#22). `install_service.ps1` and `uninstall_service.ps1` take `-ServicePrefix`. `start_demo.ps1` refuses to run where services under either prefix are installed.
- **The README covers HTTPS.** Plain HTTP sends the token in the clear, so a client outside a closed network needs a reverse proxy with HTTPS in front.

## 3.0.0 (2026-10-29)

Upgrading from 2.2.0: pull, run `pip install -r requirements.txt` (versions are now pinned, with mcp at 2.3.0), and re-run `install_service.ps1` as Administrator so the service drops its old dependencies on the product services. Then restart it.

**Breaking:** a browser client that calls the aggregator directly, such as the MCP Inspector, is refused until its origin is listed in `AGGREGATOR_ALLOWED_ORIGINS`, for example `http://localhost:6274`. `POST /backends` no longer accepts stdio backends; list them in the backends file. Programs such as the site app and curl send no browser headers and are unaffected.

- **Requests from web pages are refused** (#17). With no token on a loopback bind, a web page open in a local browser could POST a stdio backend to `/backends` and have the aggregator, running as LocalSystem, start any command. Every route now refuses a foreign `Origin` and `Sec-Fetch-Site: cross-site` or `same-site`, and on a loopback bind any `Host` other than 127.0.0.1, localhost or [::1] (DNS rebinding). `POST /backends` refuses stdio backends.
- **A backend's tools can be listed again without a restart** (#20). `POST /backends/{name}/refresh` and `POST /backends/refresh` answer the tool names added and removed; a backend that doesn't answer keeps its tools and gets a 502. mes-mcp's and graccess-mcp's installers call it after restarting their services.
- **A pooled backend is listed again** when its session reconnects and when it sends `tools/list_changed`. A call that finds a restarted Streamable HTTP backend reconnects the pool and is sent again.
- **Clients hear of changes** (#12). The aggregator advertises `tools.listChanged` and notifies connected clients whenever the tool list changes, and only then.
- **One state per backend** (#15). Reload replaces changed entries and keeps backends added through `POST /backends`; a backend's tools are removed by owner, not by name prefix. `GET /backends` shows pending backends with their last error and how long discovery took.
- **Discovery is bounded** (#14). Backends are discovered concurrently, 15 s each, and pooled calls time out after 60 s. A pooled (stdio) call never runs in a one-off process: it waits up to 5 s for the pool, then reports the backend as reconnecting.
- **Errors are unwrapped** (#13). Logs, `GET /backends` and tool results show the errors inside anyio's exception groups.
- **The backends file is checked** (#11) at startup (the aggregator refuses to start), on reload (400, nothing changes) and for `POST /backends`. An unknown transport used to fall through to SSE, and names with `__` or a trailing `_` collided once prefixed.
- **The service depends on no product service** (#11). Stopping GRAccess, MQTT or OPC-UA no longer stops every product's tools; the aggregator retries backends that aren't up.
- **`start_demo.ps1` refuses to run where the AVEVA Demo services are installed,** unless `-Force`. It freed its ports by killing whatever held them, which on MDDEMO was the MQTT MCP server and the shared aggregator.
- **`backends.production.example.json` matches the demo VM:** MQTT on 8003 and an `mes` entry.

## 2.2.0 (2026-10-08)

Upgrading from 2.1.0: pull and restart the service; no setting changes.

- **Backends that miss startup are retried** (#6). The aggregator discovered each backend's tools once, at startup, so a backend still starting then stayed missing until the aggregator restarted. That happens routinely with Windows services, which Windows counts as started before they listen. The aggregator now retries each such backend every 2 s, backing off to 60 s, until it answers. `POST /backends/reload` passes the backends it can't reach to the same retry. A backend that never comes up logs a warning every 60 s; remove it from the file and reload to stop the retries.
- **Discovering a backend again replaces its tools.** Reload and the retry could discover the same backend at once, which listed its tools twice.

## 2.1.0 (2026-09-29)

Upgrading from 2.0.0: pull and restart the service; no setting changes.

- **Each tool's `outputSchema` is forwarded** (#5). Tool results already passed through unchanged, `structuredContent` included, but the published tool list dropped the schema, so clients couldn't tell what shape the data has.

## 2.0.0 (2026-09-26)

**Breaking:** the aggregator listens on `127.0.0.1` by default. Clients on other machines need `AGGREGATOR_BIND_HOST=0.0.0.0` and `AGGREGATOR_AUTH_TOKEN=<long random string>`, and then every client sends `Authorization: Bearer <token>`.

- **Localhost by default, a token for network access** (#3). The aggregator exposes every backend tool with no confirmation step, galaxy writes included, so it refuses to start on a non-loopback address without a token. The token covers the MCP endpoints and the management API.
- **Tool annotations are forwarded** (#4). Backend `readOnlyHint` and `destructiveHint` reach clients unchanged.
- **Read-only mode** (#4). With `AGGREGATOR_READ_ONLY=1`, the aggregator hides and refuses every tool not declared `readOnlyHint=true`, unannotated tools included.
- **`install_service.ps1` seeds `backends.production.json`** from `backends.production.example.json` when the file is missing. Install scripts are ASCII-only, because Windows PowerShell 5.1 misreads BOM-less UTF-8 dashes as string quotes.

## 1.1.0 (2026-08-18)

- Migrated to mcp 2.0's low-level server API.
- Stdio backends.
- A regression suite over SSE, Streamable HTTP and stdio backends, and CI (black and pytest on every push and PR).

## 1.0.0 (2026-07-31)

The first tagged version, after a period of use without versions.

- Aggregates tools from several backend MCP servers, named `{backend}__{tool}`, over SSE, Streamable HTTP and stdio backends.
- Pooled connections for Streamable HTTP and stdio backends, with reconnects.
- A management API: add, remove and reload backends without a restart (`GET/POST /backends`, `DELETE /backends/{name}`, `POST /backends/reload`).
- Serves Streamable HTTP (`/mcp`) and SSE (`/sse`) on the same port; works with `mcp-remote` for Claude Desktop, and as a Windows service through NSSM.
