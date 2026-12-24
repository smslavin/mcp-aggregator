# Plan: Pass MCP Apps views through (ui:// resources and tool _meta)

Issue: #9 · Status: done · Accepted: 2026-12-23

## Intent
MCP Apps hosts (Claude Desktop, the site later) follow a tool's `_meta.ui.resourceUri` to a
`ui://` resource and render it. The aggregator rebuilds each tool without `_meta` and serves
no resources, so no view survives it: graccess-mcp#228's dependency graph renders when a host
connects to graccess directly, never through the aggregator. Forward the link, serve the
views, keep tool access exactly as the profiles set it.

## Files that change
- `server.py`:
  - **Tool `_meta`:** `_discover` copies `tool.meta` onto the prefixed tool, rewriting
    `ui.resourceUri` (and the deprecated flat key `ui/resourceUri`, if a backend still sends
    it) to the prefixed URI. Everything else in `_meta` (`ui.visibility`, `ui.csp`, ...) is
    kept as is. A tool with `visibility: ["app"]` is still listed: hosts keep it from the
    model, and the views call it.
  - **URI mapping:** `ui://<rest>` from backend `b` becomes `ui://b/<rest>`, e.g.
    `ui://graccess/dependency-graph` -> `ui://graccess/graccess/dependency-graph`. Reversible
    by stripping `ui://b/`, collision-free by construction, and the aggregator still knows no
    backend by name.
  - **Discovery:** after the tools, list the backend's resources (`resources/list`, same
    session, same timeout) and register its `ui://` ones under the mapped URI with their
    name, title, description, mime type and `_meta`. A backend that doesn't serve resources
    (method not found) or fails to list them keeps its tools; the failure is logged, not
    raised. `_purge_tools` also drops the backend's resources, so remove, reload and refresh
    handle them like tools.
  - **`on_list_resources`:** the registered `ui://` resources of the backends the caller's
    profile may see.
  - **`on_read_resource`:** map the URI back, refuse a backend the profile may not see (an
    unknown URI gets the same answer), and read it from the owning backend over its pooled
    session or a one-off connection, as `_proxy_call` does. Contents come back with the
    prefixed URI. Reading a view is a read: allowed for read-only profiles and under
    `AGGREGATOR_READ_ONLY`.
  - Logged like tool calls: `Resource read — <uri> (profile <name>)`.
- `tests/fixtures/apps_mock_backend.py` (new): a stdio backend with one `ui://` resource, a tool
  linked to it, an app-only tool linked to it, and a plain `file://` resource.
- `tests/test_mcp_apps.py` (new): see Proof.
- `README.md`: a short "MCP Apps views" section (the mapping, what's passed, what isn't).
- `CHANGELOG.md`: Unreleased entry. It changes the client contract (tools gain `_meta`, a
  `resources` capability appears), so it's called out.

## Other repos
- graccess-mcp#228 serves the first view; its branch is what the live check runs against.
- agent-chat-core#73 (the site's client reads resources): separate; the site ignores the new
  resources until then.
- none needed for this issue.

## Order of work
1. Fixture backend and the tests (they fail).
2. Tool `_meta` with the URI rewrite. `scripts/verify.sh`.
3. Resource discovery, list and read, with profile checks. `scripts/verify.sh`.
4. README, CHANGELOG. `scripts/verify.sh`, review against REVIEW.md.
5. Live on MDDEMO: restart GRAccessMCP (on graccess-mcp's #228 branch) and the aggregator
   (on this branch, with the profiles file), then Claude Desktop with the `presales` token.

## Risks
- **A profile sees a view of a backend it can't use.** Guard: list and read check the profile
  with the same `refusal` as tools; tests for a profile without the backend.
- **Resource listing breaks discovery of a backend's tools** (old backends, timeouts). Guard:
  resources are listed after tools and their failure is caught; a test with a backend that has
  no resources.
- **Clients that didn't expect resources** (the site, mcp-remote). They ignore what they don't
  use; `tools/list` changes only by the added `_meta`. Checked live with the site.
- **Large views** (graccess's is 297 kB) pass through the aggregator on every read. Read each
  time, not cached, so a rebuilt view shows without restarting; the size is fine for SSE.

## Rejected alternatives
- **Pass every resource, not just `ui://`**: other schemes (`file://`, `https://`) can't be
  prefixed without rewriting URIs clients may treat as real locations, and no backend needs
  them through the aggregator today. Revisit when one does.
- **Keep backend URIs and route by a lookup table**: two backends serving the same URI would
  collide, which the issue rules out.
- **Hide app-only tools from `tools/list`**: the view calls them through the host, which needs
  them listed; hiding from the model is the host's job by spec.
- **Resource templates**: no backend uses them.

## Proof
- `tests/test_mcp_apps.py` passes:
  - the linked tool lists with `_meta.ui.resourceUri` == the prefixed URI, the app-only tool
    keeps `visibility: ["app"]`, and a tool without `_meta` lists without it;
  - `resources/list` has the `ui://` resource under the prefixed URI, mime type and `_meta`
    kept, and not the `file://` one;
  - `resources/read` on the prefixed URI returns the backend's HTML under the prefixed URI;
  - a profile without the backend sees neither the resource nor can read it; a read-only
    profile can read it;
  - a backend without resources still registers its tools;
  - the app-only tool is callable through the aggregator.
- `scripts/verify.sh` ends with `VERIFY OK`.
- Live on MDDEMO: Claude Desktop through the aggregator, `presales` token, draws graccess's
  dependency graph for "what depends on AutoMode_001?" and re-centres on a click. The site
  still works with its own token.

## Changes during build
- Added an end-to-end test over SSE with real tokens (`test_a_host_follows_a_tool_to_its_view_over_sse`):
  the handler tests can't show `_meta` on the wire or the `resources` capability. `CLAUDE.md`'s
  healthy count is now 149. Live on MDDEMO, turning profiles on left the site with no token
  (`agent-chat-ui\.env` had an empty `AGGREGATOR_AUTH_TOKEN`), so every site call got 401 until
  it was given the `site` profile's token: an install step to call out, not a code change.
