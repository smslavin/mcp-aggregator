# Plan: Forward backends' progress notifications and tool titles

Issue: #51 · Status: accepted · Accepted: 2027-01-01

## Intent
A backend's `notifications/progress` stop at the aggregator, and its tools' titles are dropped
from `tools/list`, so a chat can't show what a long call is doing (graccess's deploy_all runs
1-2 minutes). Both reach the client.

## Files that change
- `server.py`: `_proxy_call(progress=)` passes it to the backend's `call_tool` as
  `progress_callback`, pooled and one-off connections alike; `_handle_call_tool` passes the
  caller's `ctx.session.report_progress`; `tools/list` forwards `title`.
- `tests/fixtures/http_mock_backend.py`: `--steps` offers a titled tool that reports progress.
- `tests/test_http_backends.py`: cases.

## Other repos
- smslavin/agent-chat-core#74 turns progress and titles into chat events.
- smslavin/graccess-mcp#276 reports progress from its build tools.
- smslavin/agent-chat-ui#131 shows them.

## Order of work
1. Failing tests: progress over sse (one-off) and streamable_http (pooled); a client of the
   aggregator hears it; titles forwarded.
2. The changes in `server.py`.

## Risks
- A client that sent no progress token: `report_progress` is a no-op, as the SDK documents.
- The mock backend's tool count is unchanged without `--steps`, so existing tests that count
  tools don't move.

## Rejected alternatives
- Relaying progress with `send_progress_notification` and the caller's token by hand: the
  session's `report_progress` is scoped to the request already.

## Proof
- `tests/test_http_backends.py::test_a_client_of_the_aggregator_hears_the_backends_progress`
  passes: an in-process client of the real server hears the backend's two notifications.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
