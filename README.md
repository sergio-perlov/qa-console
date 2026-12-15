# QA Console

[![CI](https://github.com/sergio-perlov/qa-console/actions/workflows/ci.yml/badge.svg)](https://github.com/sergio-perlov/qa-console/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/flask-3.x-000000?logo=flask&logoColor=white)
![pytest plugin](https://img.shields.io/badge/pytest-plugin-0A9EDC?logo=pytest&logoColor=white)
![Live via SSE](https://img.shields.io/badge/live-SSE-E3B854)
![i18n](https://img.shields.io/badge/i18n-ru%20%7C%20en%20%7C%20he%20(RTL)-555)
[![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

> **The test dashboard a QA director actually reads.** Which features are covered, what a failing test costs in
> money, and what change-based CI skipped — live, while the tests run.

![Dashboard](docs/screenshots/overview.png)

Live test-management console for a QA director, project managers and staff SDETs. Test runs stream results as
JSON; the dashboard updates on every test, with no page reloads. One `pip install`, a pytest plugin, no build step.

What it does that typical test dashboards don't:

1. **Feature coverage, not just line coverage.** A small `qa-features.toml` in the tested repo lists features,
   their scenarios and the tests that check them. The console shows, per feature, which scenarios pass, which
   fail (a bug found) and which have no test at all — the honest gap list a director and a PM ask for.
   Line coverage per module sits next to it.
2. **Money at risk.** A failing payroll test (from [payroll-testkit](https://github.com/sergio-perlov/payroll-testkit)) shows what it means in
   money: the discrepancy per pay code on the minimal example, by branch, plus a clearly labelled yearly
   extrapolation (`worst gross delta × headcount × pay periods`). Any money discrepancy blocks a release.
3. **Minimal example → "Reproduce".** The shrunk Hypothesis example is stored with the failure; the console
   turns it into a ready-to-paste `@example(...)` decorator and a `pytest` command.
4. **Explainable change-based selection.** `git diff base...branch` → suites, with a reason for every pick
   (rule, module name, co-failure history, smoke safety net). The console reports what selection saved
   (CI minutes) and what it **missed** (failures a later full run caught). Misses feed the history, so the
   next diff of that file drags the suite in.

Also included: flaky/broken classification (measured on the base branch, pass-on-retry counts anywhere), new vs
known failures per branch, a live strip of the runs in progress, a test catalog with filtering and sorting by
markers, area, suite and status, testing rooms (test IDs + play), release verification with a gate, coverage
tracking, and a theme studio (every color, font, radius and motion level is a token; "lock" pins it for the team).

## Screenshots

| Feature coverage | Money at risk |
|---|---|
| ![Feature coverage](docs/screenshots/coverage.png) | ![Money at risk](docs/screenshots/money.png) |
| **Test catalog: flaky tests with the reason and per-run history** | **Pass rate drill-down** |
| ![Tests](docs/screenshots/tests.png) | ![Pass rate](docs/screenshots/quality.png) |
| **Branches & change-based runs** | **Testing rooms: one click plays a room, with live progress and log** |
| ![Runs](docs/screenshots/runs.png) | ![Testing rooms](docs/screenshots/rooms.png) |
| **Right-to-left out of the box (Hebrew)** | |
| ![Hebrew RTL](docs/screenshots/overview-he.png) | |

Screenshots use the synthetic demo history (`scripts/seed_demo.py`); the feature-coverage one is a real run of
[payroll-testkit](https://github.com/sergio-perlov/payroll-testkit) against Frappe HRMS, where the red scenarios are
bugs the toolkit found. Open any page in another language with
`?lang=en|ru|he`.

## Install

**Try it in one command** (two weeks of synthetic history, nothing to configure):

```bash
pipx install git+https://github.com/sergio-perlov/qa-console && qa-console --demo
# → http://127.0.0.1:5000
```

**For a team: Docker.** One container, data in a volume:

```bash
git clone https://github.com/sergio-perlov/qa-console && cd qa-console
docker compose up -d                          # → http://localhost:5000
QA_CONSOLE_ARGS=--demo docker compose up -d   # same, with the demo history
```

To let the console run your tests, read diffs and show feature coverage, mount the repository under test
(see the commented `volumes` line in `docker-compose.yml`) and set its path in Settings → Runner.
Set `QA_CONSOLE_TOKEN` to require a token from CI and the pytest plugin.

| Setting | Default |
|---|---|
| `--host` / `QA_CONSOLE_HOST` | `127.0.0.1` (`0.0.0.0` in Docker) |
| `--port` / `QA_CONSOLE_PORT` | `5000` |
| `--db` / `QA_CONSOLE_DB` | `<data dir>/qa.db` |
| `QA_CONSOLE_DATA` (data dir) | `~/.local/share/qa-console`; `./data` in a source checkout; `/data` in Docker |

**From source** (development):

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/qa-console --demo                # or without --demo for an empty console
.venv/bin/python -m pytest && .venv/bin/ruff check .
```

Tests, all run in CI:

| Layer | What | Run |
|---|---|---|
| API and analytics | ingest, flaky, money, release gate, feature coverage, plugin, attachments, MCP | `pytest` |
| Launch scenarios | a live console runs real pytest in a small git repo: full run, one test, suite, markers, retest after a fix, release verify (approved / blocked), testing room, push hook in a worktree | `pytest tests/test_scenarios.py` |
| UI end to end | a real browser clicks the launch controls and checks what the console shows | `pip install -e ".[e2e]" && playwright install chromium && pytest -m e2e` |

Without a repository configured (Settings → Runner), launches are simulated, so you can watch the live
updates right away.

## QA agent (Claude Code, Cursor, Codex)

The console is also an MCP server, so a coding agent can do QA with the project's real test history: run what a
change affects, read failures with their screenshots and traces, and write checks for uncovered scenarios that
stay in the catalog.

```bash
qa-console init-agent /path/to/your/repo --url http://127.0.0.1:5000
# writes .mcp.json (the qa-console MCP server) and .claude/skills/qa-console/SKILL.md
```

| Tool | What the agent gets |
|---|---|
| `qa_overview` | pass rate, flaky and broken tests, money at risk, latest run of every branch |
| `tests_for_change` | suites a branch or a list of files affects, with the reason per file |
| `coverage_gaps` | scenarios of `qa-features.toml` with no tests, failing or never run |
| `run_tests` | runs node ids (a new file too), suites or markers through the console, waits, returns failures with links to screenshots, video and trace |
| `failure_details` | full message, money discrepancy, minimal failing example, attachments |
| `list_tests`, `test_history`, `run_status` | catalog health, attempts of one test, a run started earlier |
| `link_test_to_scenario` | records in `qa-features.toml` that a test checks a scenario, so it counts in feature coverage |

The loop the skill teaches: find a gap → write a pytest-playwright test → `run_tests` → read the failure and its
screenshots → fix → `link_test_to_scenario`. Every agent run is an ordinary pytest test in your repo: it re-runs in
CI with no model cost and keeps its history in the console. Runs the agent starts show `agent` as the trigger.
Manual setup instead of `init-agent`: `claude mcp add qa-console -- qa-console mcp --url http://127.0.0.1:5000`.

## Send results

From any pytest project (the plugin is stdlib-only and does nothing unless `QA_CONSOLE_URL` is set):

```bash
PYTHONPATH=/path/to/qa-console QA_CONSOLE_URL=http://127.0.0.1:5000 pytest -p qa_console.pytest_plugin
```

or `pip install qa-console` into that venv: the plugin then registers itself through the `pytest11` entry point, so drop the
`-p` flag (passing both registers it twice and pytest refuses to start).

| Env var | Meaning |
|---|---|
| `QA_CONSOLE_URL` | console address; enables the plugin |
| `QA_RUN_ID` | attach to a run the console created (the console's runner sets it) |
| `QA_BRANCH` | branch name (default: current git branch) |
| `QA_CONSOLE_TOKEN` | if set on the server, ingestion endpoints require the `X-QA-Token` header |
| `QA_COVERAGE_JSON` | path to a `coverage json` report, uploaded at the end of the session |
| `QA_CURRENCY` | currency label for money discrepancies |

Suite = module name without `test_`, area = parent directory, markers = the test's markers. Override with
`@pytest.mark.suite("...")`, `@pytest.mark.area("...")`, `@pytest.mark.owner("...")`.

Money and examples are picked up automatically from payroll-testkit's discrepancy report and Hypothesis'
"Falsifying example". Other tests can attach them explicitly:

```python
def test_something(record_property):
    record_property("qa_money", {"currency": "USD", "context": "40.5h at 31.45/h",
                                 "lines": {"OT150": {"expected": "23.59", "actual": "0"}}})
```

### Screenshots, videos and Playwright traces

The plugin uploads the files a test leaves behind and shows them on the failure page: screenshots as a
gallery, videos in a player, traces and logs to download (`npx playwright show-trace trace.zip`).

```bash
QA_CONSOLE_URL=http://127.0.0.1:5000 pytest --screenshot only-on-failure --tracing retain-on-failure --video retain-on-failure
```

- Any file that appears in pytest-playwright's `--output` folder (default `test-results`) while a test runs
  belongs to that attempt of the test. Other tools: point `QA_ARTIFACTS` at their folders (comma-separated).
- A test can attach anything itself: `record_property("qa_attach", "path/to/file")` (or a list).
- `QA_ATTACH=off` uploads nothing; the console rejects files over `QA_CONSOLE_MAX_ATTACH_MB` (100).
- Files are stored in `<data dir>/attachments`, next to the database.

### CI: pick suites by diff on every push

```bash
curl -X POST "$QA_CONSOLE/api/hooks/push" -H 'Content-Type: application/json' \
     -d "{\"branch\": \"$BRANCH\", \"author\": \"$AUTHOR\"}"
```

## JSON API

| Method | Path | Body / purpose |
|---|---|---|
| POST | `/api/runs` | `{branch, commit, author, trigger, suites, expected}` → run |
| PATCH | `/api/runs/<id>` | `{expected, status}` |
| POST | `/api/runs/<id>/results` | one result or a list: `{test_id, status, duration, attempt, suite, area, markers, message, money, example}` |
| POST | `/api/runs/<id>/finish` | `{status?}`; computed from results if omitted |
| POST | `/api/runs/<id>/attachments?test_id=&name=&attempt=` | raw file body → stored file of that attempt |
| GET | `/#/runs?run=<id>` | (UI) opens that run |
| GET | `/api/attachments/<id>` | the file (`?download=1` to save it) |
| POST | `/api/runs/<id>/coverage` | `{total, areas: {name: percent}}` |
| POST | `/api/hooks/push` | `{branch, base?, author?}` → diff, select, launch |
| POST | `/api/impact` | `{branch}` or `{files: [...]}` → suites + reasons |
| POST | `/api/launch` | `{branch, suites?, test_ids?, markers?}` |
| GET | `/api/stream` | Server-Sent Events: `run`, `result`, `coverage`, `release`, `settings` |
| GET | `/api/overview`, `/api/tests`, `/api/money`, `/api/savings`, `/api/coverage`, `/api/branches`, `/api/active` | dashboard data |
| * | `/api/releases…`, `/api/rooms…`, `/api/settings` | releases, testing rooms, theme and runner config |

Money amounts travel as strings and are summed as `Decimal` on the server.

## Notes

- Storage is one SQLite file (`data/qa.db`); the only runtime dependency is Flask.
- The dev server is fine for a team of five. For more, run it behind gunicorn with a threaded worker
  (`gunicorn -k gthread --threads 32 -w 1 'qa_console:create_app()'`): live streams hold a thread each, and the
  event bus is in-process, so keep a single worker.
- Demo data is synthetic.
