"""Ingestion of test results and every number the dashboard shows."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fnmatch import fnmatch
from pathlib import Path

from . import db

FLAKY_WINDOW = 20        # last N non-skipped results per test
FLAKY_MIN_FLIP_RATE = 0.1
BROKEN_STREAK = 3        # N latest results all failing -> "broken"


# ---------------------------------------------------------------- ingestion

def create_run(data: dict) -> dict:
    run_id = db.execute(
        "INSERT INTO runs(branch, commit_sha, author, trigger, status, suites, expected, release_id, room_id,"
        " selection, changed_files, explain, started_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            data.get("branch") or "main",
            data.get("commit"),
            data.get("author"),
            data.get("trigger") or "manual",
            data.get("status") or "running",
            json.dumps(data.get("suites") or []),
            int(data.get("expected") or 0),
            data.get("release_id"),
            data.get("room_id"),
            data.get("selection") or "manual",
            json.dumps(data.get("changed_files") or []),
            json.dumps(data.get("explain") or []),
            data.get("started_at") or db.now(),
        ),
    )
    return get_run(run_id)


def get_run(run_id: int) -> dict | None:
    run = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    if run:
        run.pop("log", None)
        run.update(run_counts(run_id))
    return run


def run_counts(run_id: int) -> dict:
    # Only the final attempt of every test counts toward the run outcome.
    rs = db.rows(
        "SELECT status, COUNT(*) n, SUM(duration) d FROM ("
        "  SELECT status, duration, ROW_NUMBER() OVER (PARTITION BY test_id ORDER BY attempt DESC, id DESC) rn"
        "  FROM results WHERE run_id=?) WHERE rn=1 GROUP BY status",
        (run_id,),
    )
    c = {r["status"]: r["n"] for r in rs}
    retried = db.row(
        "SELECT COUNT(DISTINCT test_id) n FROM results WHERE run_id=? AND attempt>1", (run_id,)
    )["n"]
    done = sum(c.values())
    return {
        "passed": c.get("passed", 0),
        "failed": c.get("failed", 0) + c.get("error", 0),
        "skipped": c.get("skipped", 0),
        "done": done,
        "retried": retried,
        "duration": round(sum(r["d"] or 0 for r in rs), 2),
    }


def ingest_result(run_id: int, r: dict) -> dict:
    test_id = r["test_id"]
    status = r.get("status", "passed")
    if status not in {"passed", "failed", "skipped", "error"}:
        raise ValueError(f"unknown status {status!r}")
    ts = r.get("ts") or db.now()
    markers = r.get("markers") or []
    db.execute(
        "INSERT INTO tests(test_id, name, suite, area, markers, file, owner, last_status, last_ts)"
        " VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(test_id) DO UPDATE SET"
        " name=excluded.name, suite=excluded.suite, area=excluded.area, markers=excluded.markers,"
        " file=COALESCE(excluded.file, tests.file), owner=COALESCE(excluded.owner, tests.owner),"
        " last_status=excluded.last_status, last_ts=excluded.last_ts",
        (
            test_id,
            r.get("name") or test_id.split("::")[-1],
            r.get("suite") or "default",
            r.get("area") or "general",
            json.dumps(markers),
            r.get("file"),
            r.get("owner"),
            status,
            ts,
        ),
    )
    rid = db.execute(
        "INSERT INTO results(run_id, test_id, status, duration, attempt, message, money, example, ts)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (run_id, test_id, status, float(r.get("duration") or 0), int(r.get("attempt") or 1),
         (r.get("message") or "")[:4000] or None,
         json.dumps(_clean_money(r["money"])) if r.get("money") else None,
         json.dumps(r["example"]) if r.get("example") else None, ts),
    )
    return {"id": rid, "run_id": run_id, "test_id": test_id, "status": status,
            "duration": r.get("duration") or 0, "suite": r.get("suite"), "area": r.get("area")}


def finish_run(run_id: int, status: str | None = None) -> dict:
    counts = run_counts(run_id)
    if status is None:
        status = "failed" if counts["failed"] else "passed"
    db.execute("UPDATE runs SET status=?, finished_at=? WHERE id=?", (status, db.now(), run_id))
    run = get_run(run_id)
    if run and run.get("release_id"):
        evaluate_release(run["release_id"], run)
    return run


def evaluate_release(release_id: int, run: dict) -> None:
    rel = db.row("SELECT * FROM releases WHERE id=?", (release_id,))
    if not rel or rel["status"] == "shipped":
        return
    executed = run["passed"] + run["failed"]
    rate = 100.0 * run["passed"] / executed if executed else 0.0
    money = money_summary(run_ids=[run["id"]])
    # A money discrepancy is a payroll bug, whatever the pass rate says.
    new_status = "approved" if executed and rate >= rel["gate"] and not money["tests"] else "blocked"
    db.execute("UPDATE releases SET status=? WHERE id=?", (new_status, release_id))


def add_coverage(run_id: int | None, branch: str, items: dict[str, float]) -> None:
    ts = db.now()
    for area, pct in items.items():
        db.execute("INSERT INTO coverage(run_id, branch, area, percent, ts) VALUES(?,?,?,?,?)",
                   (run_id, branch, area, float(pct), ts))


# ---------------------------------------------------------------- classification

def test_health() -> dict[str, dict]:
    """Per test: class (stable | flaky | broken | new | skipped), flip rate, pass rate over the window.

    Measured on the base branch only: a test that passes on main and fails on a feature branch is a
    regression of that branch, not flakiness. A pass-on-retry counts as flakiness on any branch.
    Tests never run on the base branch fall back to their history everywhere.
    """
    base = db.get_setting("base_branch", "main")
    hist = db.rows(
        "SELECT test_id, status, attempt, run_id FROM ("
        "  SELECT r.test_id, r.status, r.attempt, r.run_id, r.id,"
        "         ROW_NUMBER() OVER (PARTITION BY r.test_id ORDER BY r.id DESC) rn"
        "  FROM results r JOIN runs ON runs.id=r.run_id"
        "  WHERE r.status != 'skipped' AND (runs.branch=? OR r.test_id NOT IN"
        "    (SELECT r2.test_id FROM results r2 JOIN runs u ON u.id=r2.run_id WHERE u.branch=?)))"
        " WHERE rn <= ? ORDER BY test_id, id",
        (base, base, FLAKY_WINDOW),
    )
    # pass-on-retry inside one run (any branch) is the strongest flakiness signal; remember where
    retried_ok: dict[str, int] = {r["test_id"]: r["run_id"] for r in db.rows(
        "SELECT a.test_id, MAX(a.run_id) run_id FROM results a JOIN results b"
        " ON a.run_id=b.run_id AND a.test_id=b.test_id"
        " WHERE a.status='passed' AND a.attempt>1 AND b.status IN ('failed','error') AND a.ts>=?"
        " GROUP BY a.test_id", (_since(30),))}
    by_test: dict[str, list[dict]] = defaultdict(list)
    for h in hist:
        by_test[h["test_id"]].append(h)

    out: dict[str, dict] = {}
    for test_id, hs in by_test.items():
        # One entry per run: its final outcome. A run that failed first and passed on retry is "R",
        # so the history shows the same evidence the class is based on.
        per_run: dict[int, list[dict]] = defaultdict(list)
        for h in hs:
            per_run[h["run_id"]].append(h)
        marks = []
        for attempts in per_run.values():
            final = max(attempts, key=lambda h: h["attempt"] or 1)
            failed_before = any(h["status"] in ("failed", "error") for h in attempts if h is not final)
            marks.append("R" if final["status"] == "passed" and failed_before else
                         "P" if final["status"] == "passed" else "F")
        ok = [m != "F" for m in marks]
        flips = sum(1 for a, b in zip(ok, ok[1:], strict=False) if a != b)
        flip_rate = flips / (len(ok) - 1) if len(ok) > 1 else 0.0
        retry_run = retried_ok.get(test_id)
        pass_rate = 100.0 * sum(ok) / len(ok)
        reason = None
        if len(ok) >= BROKEN_STREAK and not any(ok[-BROKEN_STREAK:]):
            cls = "broken"
        elif retry_run or (any(ok) and not all(ok) and flip_rate >= FLAKY_MIN_FLIP_RATE):
            cls = "flaky"
            reason = {"kind": "retry", "run": retry_run} if retry_run else {"kind": "flips"}
        elif len(ok) < 3:
            cls = "new"
        else:
            cls = "stable"
        out[test_id] = {"class": cls, "flaky_reason": reason, "flip_rate": round(flip_rate, 3),
                        "pass_rate": round(pass_rate, 1), "samples": len(ok), "history": marks[-12:]}
    return out


def list_tests() -> list[dict]:
    health = test_health()
    stats = {r["test_id"]: r for r in db.rows(
        "SELECT test_id, AVG(duration) avg_d, COUNT(*) n FROM results GROUP BY test_id")}
    tests = db.rows("SELECT * FROM tests ORDER BY suite, test_id")
    for t in tests:
        h = health.get(t["test_id"]) or {"class": "skipped" if t["last_status"] == "skipped" else "new",
                                          "flaky_reason": None, "flip_rate": 0, "pass_rate": None, "samples": 0,
                                          "history": []}
        t.update(h)
        s = stats.get(t["test_id"], {})
        t["avg_duration"] = round(s.get("avg_d") or 0, 3)
        t["executions"] = s.get("n", 0)
    return tests


# ---------------------------------------------------------------- dashboard

#: The one definition of an "execution" for pass rate everywhere: the final attempt of a test in a run.
#: A failure that passed on retry counts once, as passed (its flakiness is reported separately).
FINAL_RESULTS = ("(SELECT * FROM results r WHERE NOT EXISTS (SELECT 1 FROM results x"
                 " WHERE x.run_id=r.run_id AND x.test_id=r.test_id AND x.attempt>r.attempt))")


def _since(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def overview(days: int = 14) -> dict:
    since = _since(days)
    tests = list_tests()
    classes = Counter(t["class"] for t in tests)

    res = db.rows(f"SELECT status, COUNT(*) n FROM {FINAL_RESULTS} WHERE ts>=? GROUP BY status", (since,))
    rc = {r["status"]: r["n"] for r in res}
    executed = rc.get("passed", 0) + rc.get("failed", 0) + rc.get("error", 0)
    pass_rate = round(100.0 * rc.get("passed", 0) / executed, 1) if executed else None

    runs = db.rows("SELECT * FROM runs WHERE started_at>=? ORDER BY id", (since,))
    durations = []
    for r in runs:
        if r["finished_at"]:
            d = (datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])).total_seconds()
            durations.append(d)

    # pass-rate trend per day
    daily = db.rows(
        "SELECT substr(ts,1,10) day,"
        " SUM(status='passed') p, SUM(status IN ('failed','error')) f, SUM(status='skipped') s"
        f" FROM {FINAL_RESULTS} WHERE ts>=? GROUP BY day ORDER BY day", (since,))
    for d in daily:
        ex = d["p"] + d["f"]
        d["rate"] = round(100.0 * d["p"] / ex, 1) if ex else None

    # per suite / area / marker, using the test class
    def group(key_fn):
        g: dict[str, Counter] = defaultdict(Counter)
        for t in tests:
            for k in key_fn(t):
                g[k][t["class"]] += 1
                g[k]["total"] += 1
                if t["last_status"] in ("failed", "error"):
                    g[k]["failing"] += 1
        return [{"name": k, **v} for k, v in sorted(g.items(), key=lambda kv: -kv[1]["total"])]

    by_suite = group(lambda t: [t["suite"]])
    by_area = group(lambda t: [t["area"]])
    by_marker = group(lambda t: t["markers"] or ["(none)"])

    branches = branch_status()
    flaky = sorted((t for t in tests if t["class"] == "flaky"), key=lambda t: -t["flip_rate"])[:10]
    broken = [t for t in tests if t["class"] == "broken"][:10]
    slowest = sorted(tests, key=lambda t: -t["avg_duration"])[:8]

    top_fail = db.rows(
        f"SELECT r.test_id, COUNT(*) n, t.suite, t.area FROM {FINAL_RESULTS} r JOIN tests t USING(test_id)"
        " WHERE r.status IN ('failed','error') AND r.ts>=? GROUP BY r.test_id ORDER BY n DESC LIMIT 8", (since,))

    by_author = db.rows(
        "SELECT COALESCE(author,'—') author, COUNT(*) runs, SUM(status='failed') failed, SUM(status='passed') passed"
        " FROM runs WHERE started_at>=? GROUP BY author ORDER BY runs DESC", (since,))

    cov = coverage_summary()
    money = money_summary()
    return {
        "kpi": {
            "tests": len(tests),
            "pass_rate": pass_rate,
            "executed": executed,
            "runs": len(runs),
            "runs_failed": sum(1 for r in runs if r["status"] == "failed"),
            "active": len(active_runs()),
            "flaky": classes.get("flaky", 0),
            "broken": classes.get("broken", 0),
            "stable": classes.get("stable", 0),
            "new": classes.get("new", 0),
            "failing_branches": sum(1 for b in branches if b["new_failures"]),
            "branches": len(branches),
            "avg_run_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            "coverage": cov["total"],
            "coverage_delta": cov["delta"],
            "money_tests": len(money["tests"]),
            "money_per_example": money["abs_total"],
            "money_annual": money["annual"],
            "currency": money["currency"],
        },
        "money": money,
        "savings": impact_savings(days),
        "classes": dict(classes),
        "daily": daily,
        "by_suite": by_suite,
        "by_area": by_area,
        "by_marker": by_marker,
        "branches": branches,
        "flaky": flaky,
        "broken": broken,
        "slowest": slowest,
        "top_failures": top_fail,
        "by_author": by_author,
        "heatmap": heatmap(),
        "days": days,
    }


def branch_status() -> list[dict]:
    noisy = _noisy_tests()
    latest = db.rows(
        "SELECT * FROM runs WHERE id IN (SELECT MAX(id) FROM runs GROUP BY branch) ORDER BY started_at DESC")
    out = []
    for r in latest:
        r.pop("log", None)
        r.update(run_counts(r["id"]))
        failing = [x["test_id"] for x in db.rows(
            "SELECT DISTINCT test_id FROM results WHERE run_id=? AND status IN ('failed','error')"
            " AND test_id NOT IN (SELECT test_id FROM results WHERE run_id=? AND status='passed')",
            (r["id"], r["id"]))]
        # "new" = a failure this branch introduced; "known" = flaky/broken that fail everywhere
        r["new_failures"] = [t for t in failing if t not in noisy][:20]
        r["known_failures"] = [t for t in failing if t in noisy][:20]
        r["failing_tests"] = failing[:20]
        r["history"] = [x["status"] for x in db.rows(
            "SELECT status FROM runs WHERE branch=? ORDER BY id DESC LIMIT 10", (r["branch"],))][::-1]
        out.append(r)
    return out


def active_runs() -> list[dict]:
    out = []
    for r in db.rows("SELECT * FROM runs WHERE status IN ('queued','running') ORDER BY id DESC"):
        r.pop("log", None)
        r.update(run_counts(r["id"]))
        cur = db.row("SELECT test_id FROM results WHERE run_id=? ORDER BY id DESC LIMIT 1", (r["id"],))
        r["current"] = cur["test_id"] if cur else None
        out.append(r)
    return out


def heatmap(n_runs: int = 16, n_tests: int = 18) -> dict:
    run_ids = [r["id"] for r in db.rows("SELECT id FROM runs ORDER BY id DESC LIMIT ?", (n_runs,))][::-1]
    if not run_ids:
        return {"runs": [], "tests": [], "cells": {}}
    ph = ",".join("?" * len(run_ids))
    tests = [r["test_id"] for r in db.rows(
        f"SELECT test_id, SUM(status IN ('failed','error')) f FROM results WHERE run_id IN ({ph})"
        f" GROUP BY test_id HAVING f>0 ORDER BY f DESC LIMIT ?", (*run_ids, n_tests))]
    cells: dict[str, dict[str, str]] = defaultdict(dict)
    if tests:
        tp = ",".join("?" * len(tests))
        for r in db.rows(
            f"SELECT run_id, test_id, status, attempt FROM results WHERE run_id IN ({ph}) AND test_id IN ({tp})"
            f" ORDER BY attempt", (*run_ids, *tests)):
            prev = cells[r["test_id"]].get(str(r["run_id"]))
            st = r["status"]
            if prev in ("failed", "error") and st == "passed":
                st = "retried"
            cells[r["test_id"]][str(r["run_id"])] = st
    runs = db.rows(f"SELECT id, branch, author, status FROM runs WHERE id IN ({ph}) ORDER BY id", run_ids)
    return {"runs": runs, "tests": tests, "cells": cells}


def coverage_summary() -> dict:
    total = db.rows("SELECT percent, ts, branch FROM coverage WHERE area='total' ORDER BY id DESC LIMIT 30")[::-1]
    latest_run = db.row("SELECT MAX(run_id) r FROM coverage WHERE area!='total'")
    areas = db.rows("SELECT area, percent FROM coverage WHERE run_id=? AND area!='total' ORDER BY area",
                    (latest_run["r"],)) if latest_run and latest_run["r"] else []
    cur = total[-1]["percent"] if total else None
    prev = total[-2]["percent"] if len(total) > 1 else None
    goal = db.get_setting("coverage_goal", 85)
    return {"total": cur, "delta": round(cur - prev, 2) if cur is not None and prev is not None else None,
            "trend": total, "areas": areas, "goal": goal}


# ---------------------------------------------------------------- money at risk

def _clean_money(m: dict) -> dict:
    """Normalise a money payload. Amounts travel as strings and are summed as Decimal, never float."""
    lines = {}
    for code, v in (m.get("lines") or {}).items():
        exp, act = Decimal(str(v.get("expected", "0"))), Decimal(str(v.get("actual", "0")))
        lines[str(code).upper()] = {"expected": str(exp), "actual": str(act), "delta": str(act - exp)}
    return {"currency": m.get("currency") or "", "context": m.get("context") or "", "lines": lines}


def _final_failures(run_ids: list[int] | None) -> list[dict]:
    """Final attempt of every test that is failing *now*: latest run per branch, or the given runs."""
    if run_ids is None:
        run_ids = [r["id"] for r in db.rows(
            "SELECT MAX(id) id FROM runs WHERE status NOT IN ('queued','running') GROUP BY branch")]
    if not run_ids:
        return []
    ph = ",".join("?" * len(run_ids))
    return db.rows(
        f"SELECT * FROM (SELECT r.*, runs.branch, ROW_NUMBER() OVER (PARTITION BY r.run_id, r.test_id"
        f"  ORDER BY r.attempt DESC, r.id DESC) rn FROM results r JOIN runs ON runs.id=r.run_id"
        f"  WHERE r.run_id IN ({ph})) WHERE rn=1 AND status IN ('failed','error') AND money IS NOT NULL",
        run_ids)


def money_summary(run_ids: list[int] | None = None) -> dict:
    """What the currently failing payroll tests would cost.

    Per example = the discrepancy on one minimal timesheet. GROSS/NET are totals, so they are reported
    separately from pay-code lines and never added to them (that would double count).
    Annual = an explicit, labelled extrapolation: worst gross delta x headcount x pay periods.
    """
    fails = _final_failures(run_ids)
    by_code: dict[str, dict] = {}
    by_branch: dict[str, Decimal] = defaultdict(Decimal)
    tests: dict[str, dict] = {}
    currency = ""
    for f in fails:
        m = f["money"] or {}
        currency = currency or m.get("currency", "")
        gross = Decimal(m.get("lines", {}).get("GROSS", {}).get("delta", "0"))
        for code, v in (m.get("lines") or {}).items():
            if code in ("GROSS", "NET"):
                continue
            d = Decimal(v["delta"])
            c = by_code.setdefault(code, {"code": code, "under": Decimal(0), "over": Decimal(0), "tests": set()})
            c["under" if d < 0 else "over"] += d
            c["tests"].add(f["test_id"])
        t = tests.setdefault(f["test_id"], {"test_id": f["test_id"], "gross": Decimal(0), "branches": set(),
                                            "context": m.get("context"), "result_id": f["id"], "lines": m.get("lines")})
        # worst discrepancy wins; on a tie the newest result (it has the freshest example)
        if (abs(gross), f["id"]) > (abs(t["gross"]), t["result_id"]):
            t.update(gross=gross, result_id=f["id"], context=m.get("context"), lines=m.get("lines"))
        t["branches"].add(f["branch"])
        by_branch[f["branch"]] += abs(gross)

    headcount = int(db.get_setting("headcount", 1000))
    periods = int(db.get_setting("pay_periods", 52))
    worst = max((abs(t["gross"]) for t in tests.values()), default=Decimal(0))
    abs_total = sum((abs(t["gross"]) for t in tests.values()), Decimal(0))
    return {
        "currency": currency or db.get_setting("currency", ""),
        "abs_total": str(abs_total),
        "annual": str((worst * headcount * periods).quantize(Decimal("1"))),
        "headcount": headcount, "periods": periods,
        "by_code": [{"code": c["code"], "under": str(c["under"]), "over": str(c["over"]), "tests": len(c["tests"])}
                    for c in sorted(by_code.values(), key=lambda c: -(abs(c["under"]) + c["over"]))],
        "by_branch": [{"branch": b, "abs": str(v)} for b, v in sorted(by_branch.items(), key=lambda kv: -kv[1])],
        "tests": [{**t, "gross": str(t["gross"]), "branches": sorted(t["branches"])}
                  for t in sorted(tests.values(), key=lambda t: -abs(t["gross"]))],
    }


# ---------------------------------------------------------------- change impact history

def _noisy_tests() -> set[str]:
    """Flaky and broken tests fail regardless of the change: they are not evidence about a file."""
    return {t for t, h in test_health().items() if h["class"] in ("flaky", "broken")}


def cofailure_history(limit: int = 300) -> dict[str, dict[str, list[int]]]:
    """file -> suite -> [runs where the file changed and the suite failed, runs where the file changed]."""
    noisy = _noisy_tests()
    out: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    runs = db.rows("SELECT id, changed_files FROM runs WHERE changed_files != '[]' AND status IN ('passed','failed')"
                   " ORDER BY id DESC LIMIT ?", (limit,))
    for r in runs:
        failed = {x["suite"] for x in db.rows(
            "SELECT DISTINCT t.suite, t.test_id FROM results r JOIN tests t USING(test_id)"
            " WHERE r.run_id=? AND r.status IN ('failed','error')", (r["id"],)) if x["test_id"] not in noisy}
        ran = {x["suite"] for x in db.rows(
            "SELECT DISTINCT t.suite FROM results r JOIN tests t USING(test_id) WHERE r.run_id=?", (r["id"],))}
        for f in r["changed_files"] or []:
            for s in ran:
                out[f][s][1] += 1
                if s in failed:
                    out[f][s][0] += 1
    return out


def impact_savings(days: int = 14) -> dict:
    """What change-based selection saved, and what it missed (caught later by a full run on the branch)."""
    since = _since(days)
    avg = {r["suite"]: (r["n"], r["d"] or 0) for r in db.rows(
        "SELECT suite, COUNT(*) n, SUM(avg_d) d FROM (SELECT t.suite, AVG(r.duration) avg_d FROM results r"
        " JOIN tests t USING(test_id) GROUP BY r.test_id) GROUP BY suite")}
    total_tests = sum(n for n, _ in avg.values())
    total_secs = sum(d for _, d in avg.values())
    runs = db.rows("SELECT id, branch, suites, started_at FROM runs WHERE selection='impact' AND started_at>=?"
                   " AND status IN ('passed','failed') ORDER BY id", (since,))
    saved_tests = saved_secs = 0.0
    misses = []
    noisy = _noisy_tests()
    for r in runs:
        sel = set(r["suites"] or [])
        saved_tests += total_tests - sum(avg.get(s, (0, 0))[0] for s in sel)
        saved_secs += total_secs - sum(avg.get(s, (0, 0))[1] for s in sel)
        nxt = db.row("SELECT id FROM runs WHERE branch=? AND id>? AND selection IN ('full','release')"
                     " AND status IN ('passed','failed') ORDER BY id LIMIT 1", (r["branch"], r["id"]))
        if nxt:
            for m in db.rows("SELECT DISTINCT r.test_id, t.suite FROM results r JOIN tests t USING(test_id)"
                             " WHERE r.run_id=? AND r.status IN ('failed','error')", (nxt["id"],)):
                seen = any(x["test_id"] == m["test_id"] for x in misses)
                if m["suite"] not in sel and m["test_id"] not in noisy and not seen:
                    misses.append({**m, "impact_run": r["id"], "full_run": nxt["id"], "branch": r["branch"]})
    n = len(runs)
    return {"runs": n, "tests_skipped": int(saved_tests), "minutes_saved": round(saved_secs / 60, 1),
            "avg_share": round(100 * (1 - saved_tests / (n * total_tests)), 1) if n and total_tests else None,
            "misses": misses}


# ---------------------------------------------------------------- pass-rate drill-down

def quality(days: int = 14) -> dict:
    """Pass rate from every angle: per day, branch, suite, area, author, plus the tests dragging it down."""
    since = _since(days)

    def rate_by(expr: str, join: str = "") -> list[dict]:
        rows = db.rows(
            # GROUP BY 1, not by the alias: tests has its own "name" column, which SQLite would pick.
            f"SELECT {expr} AS name, SUM(r.status='passed') p, SUM(r.status IN ('failed','error')) f"
            f" FROM {FINAL_RESULTS} r JOIN runs ON runs.id=r.run_id {join} WHERE r.ts>=? GROUP BY 1", (since,))
        for x in rows:
            ex = x["p"] + x["f"]
            x["rate"] = round(100.0 * x["p"] / ex, 1) if ex else None
            x["executed"] = ex
        rows = [x for x in rows if x["executed"]]  # only-skipped groups have no pass rate
        return sorted(rows, key=lambda x: (x["rate"] is None, x["rate"] if x["rate"] is not None else 0))

    ov = overview(days)
    worst = sorted((t for t in list_tests() if t["pass_rate"] is not None and t["pass_rate"] < 100),
                   key=lambda t: t["pass_rate"])[:12]
    return {
        "kpi": {k: ov["kpi"][k] for k in ("pass_rate", "executed", "runs", "runs_failed")},
        "daily": ov["daily"],
        "by_branch": rate_by("runs.branch"),
        "by_suite": rate_by("t.suite", "JOIN tests t USING(test_id)"),
        "by_area": rate_by("t.area", "JOIN tests t USING(test_id)"),
        "by_author": rate_by("COALESCE(runs.author, '—')"),
        "worst": worst,
        "top_failures": ov["top_failures"],
        "days": days,
    }


# ---------------------------------------------------------------- feature coverage

FEATURES_FILE = "qa-features.toml"


def _load_catalog(repo_path: str | None) -> list[dict] | None:
    """Feature catalog from <repo>/qa-features.toml, or None when the repo has none."""
    if not repo_path or not (Path(repo_path) / FEATURES_FILE).is_file():
        return None
    try:
        import tomllib
    except ImportError:  # Python 3.10
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ImportError:
            return None
    with open(Path(repo_path) / FEATURES_FILE, "rb") as f:
        return tomllib.load(f).get("feature", [])


def _matches(test_id: str, pattern: str) -> bool:
    return test_id == pattern or test_id.startswith(pattern + "[") or fnmatch(test_id, pattern)


def feature_coverage(repo_path: str | None, catalog: list[dict] | None = None) -> dict:
    """Which product features are covered by tests, and how those tests are doing now.

    A scenario is one of:
      passing  – it has tests and their latest results all passed
      failing  – it has tests and at least one failed last time (a bug, or a broken test)
      not_run  – tests are listed but have not run yet
      gap      – no test checks it
    Feature coverage = scenarios with tests that have run / all scenarios.
    """
    catalog = catalog if catalog is not None else _load_catalog(repo_path)
    if catalog is None:
        return {"configured": False, "file": FEATURES_FILE, "features": [], "total": None}
    latest = {r["test_id"]: r["last_status"] for r in db.rows("SELECT test_id, last_status FROM tests")}
    features, counts = [], {"passing": 0, "failing": 0, "not_run": 0, "gap": 0}
    for f in catalog:
        scen, fc = [], {"passing": 0, "failing": 0, "not_run": 0, "gap": 0}
        for s in f.get("scenarios", []):
            pats = s.get("tests", [])
            tests = sorted({tid for tid in latest for p in pats if _matches(tid, p)})
            statuses = [latest[t] for t in tests if latest[t]]
            if not pats:
                state = "gap"
            elif not statuses:
                state = "not_run"
            elif any(x in ("failed", "error") for x in statuses):
                state = "failing"
            else:
                state = "passing"
            fc[state] += 1
            scen.append({"title": s["title"], "state": state,
                         "tests": [{"test_id": t, "status": latest[t]} for t in tests]})
        n = len(scen)
        covered = fc["passing"] + fc["failing"]
        for k in counts:
            counts[k] += fc[k]
        features.append({"id": f["id"], "name": f.get("name", f["id"]), "owner": f.get("owner"),
                         "scenarios": scen, "counts": fc, "total": n,
                         "percent": round(100 * covered / n, 1) if n else None,
                         "passing_percent": round(100 * fc["passing"] / n, 1) if n else None})
    n = sum(counts.values())
    return {"configured": True, "file": FEATURES_FILE, "features": features, "counts": counts, "scenarios": n,
            "total": round(100 * (counts["passing"] + counts["failing"]) / n, 1) if n else None,
            "passing_total": round(100 * counts["passing"] / n, 1) if n else None}
