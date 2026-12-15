"""Synthetic test catalog and a run simulator.

Used by `scripts/seed_demo.py` and by the runner when no repository is configured, so the console
can be explored live without a real codebase. All names are invented.
"""
from __future__ import annotations

import random
import time

from . import analytics, db, events

DEVELOPERS = ["alex.k", "maria.s", "dan.r", "olga.v", "tim.b"]

CATALOG = {
    # suite: (area, markers per test, count)
    "overtime": ("payroll-core", ["regression", "boundary"], 14),
    "rules": ("payroll-core", ["regression"], 10),
    "oracle": ("payroll-core", ["regression", "property"], 8),
    "money": ("payroll-core", ["smoke", "regression"], 9),
    "properties": ("payroll-core", ["property", "slow"], 7),
    "http-adapter": ("integrations", ["api", "regression"], 10),
    "timesheets-api": ("integrations", ["api", "smoke"], 12),
    "payslip-ui": ("web-ui", ["ui", "regression"], 11),
    "login-ui": ("web-ui", ["ui", "smoke"], 6),
    "reports": ("reporting", ["regression", "slow"], 8),
    "smoke": ("platform", ["smoke"], 6),
}

VERBS = ["calculates", "rejects", "rounds", "splits", "renders", "exports", "validates", "handles", "returns", "keeps"]
NOUNS = ["overnight_shift", "threshold_minute", "float_input", "empty_week", "rate_change", "holiday",
         "negative_hours", "large_payload", "unicode_name", "zero_rate", "dst_shift", "duplicate_shift",
         "total_lines", "net_pay", "timeout", "retry"]


def build_catalog(seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    tests = []
    for suite, (area, markers, n) in CATALOG.items():
        for i in range(n):
            name = f"test_{rnd.choice(VERBS)}_{rnd.choice(NOUNS)}_{i}"
            file = f"tests/{area}/test_{suite.replace('-', '_')}.py"
            m = list(markers)
            if rnd.random() < 0.2:
                m.append("critical")
            tests.append({"test_id": f"{file}::{name}", "name": name, "suite": suite, "area": area,
                          "markers": sorted(set(m)), "file": file, "owner": rnd.choice(DEVELOPERS),
                          "base_duration": round(rnd.uniform(0.05, 2.5) * (4 if "slow" in m else 1), 2)})
    # personalities: a few flaky, a couple broken
    flaky = rnd.sample(tests, 9)
    for t in flaky:
        t["flake"] = rnd.uniform(0.12, 0.35)
    for t in rnd.sample([t for t in tests if "flake" not in t], 3):
        t["broken_after"] = rnd.randint(4, 9)  # starts failing N days before "now"
    return tests


def outcome(t: dict, rnd: random.Random, branch_bug: set[str], days_ago: float = 0) -> str:
    if t["test_id"] in branch_bug:
        return "failed"
    if "broken_after" in t and days_ago <= t["broken_after"]:
        return "failed"
    if rnd.random() < t.get("flake", 0):
        return "failed"
    if rnd.random() < 0.02:
        return "skipped"
    return "passed"


def catalog_from_db() -> list[dict]:
    """Tests known to the console, with a mild flakiness guess from their health."""
    health = analytics.test_health()
    out = []
    for t in db.rows("SELECT * FROM tests"):
        h = health.get(t["test_id"], {})
        t["flake"] = 0.25 if h.get("class") == "flaky" else 0.0
        if h.get("class") == "broken":
            t["broken_after"] = 999
        t["base_duration"] = 0.6
        out.append(t)
    return out


def _log(run_id: int, text: str) -> None:
    db.execute("UPDATE runs SET log = substr(log || ?, -40000) WHERE id=?", (text, run_id))
    events.publish("log", {"run_id": run_id, "text": text})


def simulate_live_run(run_id: int, test_ids: list[str] | None = None, speed: float = 1.0) -> None:
    """Stream results for an existing run row, as a real pytest session would."""
    rnd = random.Random()
    catalog = catalog_from_db()
    run = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    suites = set(run["suites"] or [])
    if test_ids:
        wanted = set(test_ids)
        catalog = [t for t in catalog if t["test_id"] in wanted]
    elif suites:
        catalog = [t for t in catalog if t["suite"] in suites]
    db.execute("UPDATE runs SET status='running', expected=? WHERE id=?", (len(catalog), run_id))
    events.publish("run", analytics.get_run(run_id))
    _log(run_id, f"$ pytest (simulated: no repository configured)\ncollected {len(catalog)} items\n\n")
    total = max(len(catalog), 1)
    for n, t in enumerate(catalog, 1):
        time.sleep(rnd.uniform(0.15, 0.6) / speed)
        if db.row("SELECT status FROM runs WHERE id=?", (run_id,))["status"] == "aborted":
            return
        st = outcome(t, rnd, set())
        dur = round(t["base_duration"] * rnd.uniform(0.7, 1.4), 3)
        r = analytics.ingest_result(run_id, {**t, "status": st, "duration": dur,
                                             "message": "AssertionError: simulated" if st == "failed" else None})
        events.publish("result", {**r, "run": analytics.get_run(run_id)})
        _log(run_id, f"{t['test_id']} {st.upper()} [{round(100 * n / total):3d}%]\n")
        if st == "failed":
            _log(run_id, "    AssertionError: simulated failure\n")
        if st == "failed" and t.get("flake"):
            time.sleep(0.2 / speed)
            st2 = "passed" if rnd.random() > t["flake"] else "failed"
            r = analytics.ingest_result(run_id, {**t, "status": st2, "duration": dur, "attempt": 2})
            events.publish("result", {**r, "run": analytics.get_run(run_id)})
            _log(run_id, f"{t['test_id']} RERUN -> {st2.upper()}\n")
    run = analytics.finish_run(run_id)
    _log(run_id, f"\n===== {run['passed']} passed, {run['failed']} failed, {run['skipped']} skipped =====\n")
    events.publish("run", run)
