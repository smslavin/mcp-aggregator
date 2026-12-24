# mcp-aggregator

One MCP endpoint (port 8100, SSE and Streamable HTTP) in front of many backend MCP
servers. It owns tool discovery and namespacing (`{backend}__{tool}`), routing and
proxying calls, per-client access (tokens, profiles, read-only mode) and the
`/backends` management API. Backends themselves (mes, graccess, docs, mqtt, opcua)
live in their own repos.

## How work flows here

1. **Intent** is a GitHub issue: problem, outcome, constraints, open questions. Assignee = in progress; a merged PR with `Closes #N` = done.
2. **Plan** before code. Features use the `plan-change` skill, which writes `docs/plans/gh-<n>-<slug>.md`; bugs use `fix-bug` (failing test first, then tests locked).
3. **Build** against the plan. If the work departs from it, update the plan file in the same commit.
4. **Verify**: `scripts/verify.sh` must end with `VERIFY OK`. Paste the output before calling anything done.
5. **Review** against `REVIEW.md` before merge.
6. **Parallel work**: one issue per git worktree (`claude --worktree gh-<n>`), and only when the plans touch different files. Assign each issue before starting.

The skills and hooks come from the `dev-workflow` plugin, which `.claude/settings.json` enables. Its hooks read `.claude/workflow.json`: `logs/` (service output) and `.venv/` (the venv the tests and the service run from) are never edited; `tests/` is frozen while a `fix-bug` test lock is on; every edited `.py` file is formatted with the venv's `black`.

## Settled decisions

- Listens on `127.0.0.1` by default and refuses a non-loopback bind without a token.
- A tool counts as read-only only with an explicit `readOnlyHint=true`; a missing
  annotation means "may write".
- The profiles file holds no tokens, only the names of the variables that do.
- `stdio` backends come only from the backends file, never `POST /backends`.
- The `builder` (read-write, non-admin) profile is for single-owner demo VMs only
  (MDDEMO is one), never a shared machine (Azure demo, shared Skytap copies).
- Dependencies are pinned to exact versions; `mcp` matches mqtt-mcp and opcua-mcp.
- The aggregator knows no backend by name.

## Releases

Each release gets a `CHANGELOG.md` entry and a tag. Install scripts elsewhere pin
release tags, so a change to the client contract (tool names, `/backends`, config
file shapes) is called out in the entry.

## Testing

`scripts/verify.sh` runs what CI runs: `black --check .`, then `pytest tests/ -v`.
Healthy: 149 passed in about 1m50s, then `VERIFY OK`. `scripts/verify.sh --setup`
creates `.venv` from `requirements-dev.txt`. CI uses Python 3.12, as the
MDDEMO and Azure installs do.

On MDDEMO the aggregator service runs from this checkout. Put it back on `main`
after a PR, and don't point a side-by-side run at the live service's logs.
