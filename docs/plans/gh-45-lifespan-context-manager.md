# Plan: Use an asynccontextmanager lifespan in build_starlette_app

Issue: #45 · Status: done · Accepted: 2026-12-21

## Intent
`build_starlette_app` passes Starlette a bare async-generator lifespan, which
Starlette 1.8.0 deprecates: it warns on every app build, in the tests (3 warnings)
and in the service's stderr log on every start. Make the lifespan an
`@asynccontextmanager` function so the warning goes, and the aggregator keeps
starting and shutting down the same way when Starlette drops the old form.

## Files that change
- `server.py`: decorate the inner `lifespan` in `build_starlette_app` with
  `@asynccontextmanager` (already imported from `contextlib`, line 63). Its body
  stays as it is.
- `tests/test_lifecycle.py`: two tests, described under "Proof".

## Other repos
none

## Order of work
1. Add the two tests in `tests/test_lifecycle.py` and run them against today's
   `server.py`: the warning test fails (the warning is raised), and the shutdown
   test passes (it pins today's behaviour before the change).
2. Add the decorator in `server.py`.
3. Run both tests again: both pass.
4. `scripts/verify.sh`: `VERIFY OK`, and the pytest summary shows no
   `StarletteDeprecationWarning`.
5. Check the live service: after the merge and a pull, restart the aggregator
   (`Restart-Service "AVEVA Agent Recon McpAggregator" -Force`, which restarts
   SiteUI too and drops open chats, so ask the user first), and check that the new
   `logs/mcp-aggregator-stderr.log` has no `StarletteDeprecationWarning` and that
   `GET /backends` lists the backends.

## Risks
- **Shutdown order.** After the app stops serving, the lifespan sets
  `_shutdown_event` and waits for every pool task, so persistent backend sessions
  close cleanly. Starlette today wraps the generator in `asynccontextmanager`
  itself (`starlette/routing.py`, after the warning), so decorating it ourselves
  runs the same code the same way. Nothing tests the shutdown path today, though:
  `TestClient(app)` without `with` never runs the lifespan. The shutdown test
  pins it before the change. The conftest fixture removes every backend after
  each test, so the test's fake state must not break `_remove` (or the test
  takes it out of `_states` itself).
- **Code after the `yield` is skipped on an exception**, as it is today. Moving it
  into a `finally` would change behaviour and is out of scope (see Rejected
  alternatives).

## Rejected alternatives
- **Silence the warning with a `filterwarnings` entry**: hides it, and the
  service breaks when Starlette removes generator lifespans.
- **Move the shutdown into a `finally` block**: would also set `_shutdown_event`
  and await the pool tasks when startup or serving fails. That may be worth
  doing, but it changes failure behaviour and needs its own issue and tests, not
  a deprecation fix.
- **Turn all `DeprecationWarning`s into errors in a pytest config**: the repo has
  no pytest config, and that would fail on warnings from mcp and other
  dependencies we don't control. The targeted test below holds this one.

## Proof
- `tests/test_lifecycle.py::test_building_the_app_raises_no_starlette_deprecation`:
  builds `build_starlette_app(build_server())` under
  `warnings.simplefilter("error", StarletteDeprecationWarning)`. It fails before
  the change and passes after.
- `tests/test_lifecycle.py::test_shutdown_sets_the_event_and_awaits_pool_tasks`:
  puts one backend state in `_states` whose pool task waits on
  `_shutdown_event`, then drives the app's ASGI lifespan directly in the test's
  own loop (`lifespan.startup`, then `lifespan.shutdown`, checking for
  `startup.complete` and `shutdown.complete`), and checks that `_shutdown_event`
  is set and the task is done. It passes before and after the change. Not
  `with TestClient(app):`: TestClient runs the app on its own event loop, and
  `_shutdown_event` and the pool task belong to the test's loop.
- `scripts/verify.sh` ends with `VERIFY OK`, and the summary has no
  `StarletteDeprecationWarning` (today: `137 passed, 3 warnings`).
- After the live restart, the service's stderr log has no
  `StarletteDeprecationWarning`, and `GET http://127.0.0.1:8100/backends`
  answers.

## Changes during build
none. Built as planned in #47; the live restart on MDDEMO on 2026-12-21 logged no `StarletteDeprecationWarning`, with all six backends ready.
