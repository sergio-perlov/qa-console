# QA Console

[![CI](https://github.com/sergio-perlov/qa-console/actions/workflows/ci.yml/badge.svg)](https://github.com/sergio-perlov/qa-console/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/flask-3.x-000000?logo=flask&logoColor=white)
![pytest plugin](https://img.shields.io/badge/pytest-plugin-0A9EDC?logo=pytest&logoColor=white)
![Live via SSE](https://img.shields.io/badge/live-SSE-E3B854)
![i18n](https://img.shields.io/badge/i18n-ru%20%7C%20en%20%7C%20he%20(RTL)-555)
[![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![Dashboard](docs/screenshots/overview.png)

Live test-management console for a QA director and staff SDETs. Test runs stream results as JSON;
the dashboard updates on every test, with no page reloads.

Three things it does that typical test dashboards don't:

1. **Money at risk.** A failing payroll test (from [payroll-testkit](https://github.com/sergio-perlov/payroll-testkit)) shows what it means in
   money: the discrepancy per pay code on the minimal example, by branch, plus a clearly labelled yearly
   extrapolation (`worst gross delta × headcount × pay periods`). Any money discrepancy blocks a release.
2. **Minimal example → "Reproduce".** The shrunk Hypothesis example is stored with the failure; the console
   turns it into a ready-to-paste `@example(...)` decorator and a `pytest` command.
3. **Explainable change-based selection.** `git diff base...branch` → suites, with a reason for every pick
   (rule, module name, co-failure history, smoke safety net). The console reports what selection saved
   (CI minutes) and what it **missed** (failures a later full run caught). Misses feed the history, so the
   next diff of that file drags the suite in.

Also included: flaky/broken classification (measured on the base branch, pass-on-retry counts anywhere), new vs
known failures per branch, a live strip of the runs in progress, a test catalog with filtering and sorting by
markers, area, suite and status, testing rooms (test IDs + play), release verification with a gate, coverage
tracking, and a theme studio (every color, font, radius and motion level is a token; "lock" pins it for the team).

## Screenshots

| Money at risk | Pass rate drill-down |
|---|---|
| ![Money at risk](docs/screenshots/money.png) | ![Pass rate](docs/screenshots/quality.png) |
| **Test catalog** | **Branches & change-based runs** |
| ![Tests](docs/screenshots/tests.png) | ![Runs](docs/screenshots/runs.png) |
| **Testing rooms with play, progress and live log** | |
| ![Testing rooms](docs/screenshots/rooms.png) | |

Screenshots use the synthetic demo history (`scripts/seed_demo.py`). Open any page in another language with
`?lang=en|ru|he`.

## Run

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python scripts/seed_demo.py     # optional: 2 weeks of synthetic history
.venv/bin/qa-console                       # http://127.0.0.1:5000
```

Without a repository configured (Settings → Runner), launches are simulated, so you can watch the live
updates right away.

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
