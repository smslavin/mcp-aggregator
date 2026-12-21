# Review instructions

Use for every change before merge (`/code-review`, or any review pass). Tag each
finding with its pass.

## Passes

- **Bugs**: logic errors, broken edge cases, and the paths where this repo's bugs
  have landed: backend discovery and the background retry/backoff, `POST
  /backends/reload` replacing or removing a live backend, pooled Streamable HTTP and
  stdio sessions (a dead subprocess, a session reused after its backend changed),
  tool-list-changed notifications, and per-session state under concurrent calls.
- **Access**: the aggregator exposes write tools with no confirmation step, so:
  - Does every new route or transport go through `authenticate` and the caller's
    profile, so that `backends`, `read_only` and `admin` all apply to it? Is the
    management API still admin-only?
  - Does a non-loopback bind still refuse to start without a token? Are browser
    requests (`Origin`, `Sec-Fetch-Site`, a non-loopback `Host` on a loopback bind)
    still refused on every endpoint?
  - In read-only mode, and for a `read_only` profile, is a tool without an explicit
    `readOnlyHint=true` hidden from `tools/list` and refused on call, on both paths?
  - Does a session stay bound to the token that opened it?
- **Client contract**: does the change keep what the site app, Claude Desktop and
  the installers rely on: tool names `{backend}__{tool}` with the prefix stripped
  before forwarding, annotations and output schemas forwarded unchanged, the
  `/backends` routes and their JSON fields, and the `backends.json` and profiles file
  shapes? A change to any of these needs a CHANGELOG entry that says so.
- **Plan compliance**: the diff matches `docs/plans/gh-<n>-*.md` for the issue the PR
  closes: files, order, proof. Unplanned files changed, or "Proof" items not
  demonstrated, are Important.
- **Boundaries**: the aggregator knows no backend by name: nothing MES-, galaxy- or
  docs-specific in `server.py` or `access.py`. A `stdio` backend comes only from the
  backends file, never the API. No token in a committed file. Dependencies stay
  pinned to exact versions. A CLAUDE.md or README statement this change made false.

## What Important means

Important: would break behavior, weaken an Access check above, break the client
contract without saying so, or contradict the accepted plan. Everything else,
including style and naming, is a Nit.

## Cap the nits

At most five nits; summarize the rest as a count.

## Do not report

`.venv/`, `logs/`, local config files (`backends.production.json`,
`backends.test.json`), decisions CLAUDE.md lists as settled, and formatting, which
`black --check` in `scripts/verify.sh` already enforces.
