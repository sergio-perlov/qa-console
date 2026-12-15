"""Fill the console with two weeks of synthetic history: 5 developers, feature branches, nightly runs,
flaky and broken tests, money discrepancies, coverage, releases and testing rooms.

    python scripts/seed_demo.py            # into data/demo.db (wiped first)
    qa-console --db data/demo.db           # browse it; data/qa.db stays for real runs
All names and numbers are invented.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qa_console import analytics, create_app, db  # noqa: E402
from qa_console.simulate import build_catalog, outcome  # noqa: E402

rnd = random.Random(42)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
CAT = build_catalog()
BY_SUITE: dict[str, list[dict]] = {}
for t in CAT:
    BY_SUITE.setdefault(t["suite"], []).append(t)

RULES = [
    {"pattern": "pyproject.toml", "suites": ["*"]},
    {"pattern": "**/conftest.py", "suites": ["*"]},
    {"pattern": "web/payslip/*", "suites": ["payslip-ui"]},
    {"pattern": "web/auth/*", "suites": ["login-ui", "smoke"]},
    {"pattern": "docs/**", "suites": []},
    {"pattern": "*.md", "suites": []},
]

# branch -> (author, changed files, suites the diff selects, tests it breaks, extra suites it secretly breaks)
BRANCHES = {
    "feature/overtime-minutes": ("maria.s", ["src/payroll/overtime.py", "tests/payroll-core/test_overtime.py"],
                                 ["overtime"], ("overtime", 2), None),
    "fix/float-rounding": ("dan.r", ["src/payroll/money.py"], ["money"], ("money", 1), "reports"),
    "feature/payslip-redesign": ("olga.v", ["web/payslip/view.tsx", "web/payslip/styles.css"],
                                 ["payslip-ui"], ("payslip-ui", 1), None),
    "feature/api-pagination": ("alex.k", ["src/api/timesheets_api.py"], ["timesheets-api"], None, None),
    "chore/bump-deps": ("tim.b", ["pyproject.toml"], list(BY_SUITE), None, None),
}

MONEY_BUGS = [  # (context, lines) for payroll-core failures: shrunk examples a real run would report
    ("5 shifts, 40.0167h at 7.25/h", {"OT150": ("0.18", "0"), "GROSS": ("290.12", "289.94")},
     "timesheet=Timesheet(employee_id='emp-1', hourly_rate=Decimal('7.25'), shifts=(Shift(start=datetime.datetime("
     "2024, 1, 1, 9, 0), end=datetime.datetime(2024, 1, 1, 17, 1)), Shift(start=datetime.datetime(2024, 1, 2, 9, 0), "
     "end=datetime.datetime(2024, 1, 2, 17, 0)), Shift(start=datetime.datetime(2024, 1, 3, 9, 0), "
     "end=datetime.datetime(2024, 1, 3, 17, 0)), Shift(start=datetime.datetime(2024, 1, 4, 9, 0), "
     "end=datetime.datetime(2024, 1, 4, 17, 0)), "
     "Shift(start=datetime.datetime(2024, 1, 5, 9, 0), end=datetime.datetime(2024, 1, 5, 17, 0))))"),
    ("1 shifts, 0.5000h at 7.25/h", {"REG": ("3.63", "3.62"), "GROSS": ("3.63", "3.62"), "NET": ("3.63", "3.62")},
     "timesheet=Timesheet(employee_id='emp-2', hourly_rate=Decimal('7.25'), shifts=(Shift(start=datetime.datetime("
     "2024, 1, 1, 0, 0), end=datetime.datetime(2024, 1, 1, 0, 30)),))"),
    ("3 shifts, 26.0000h at 31.45/h (overnight)", {"REG": ("817.70", "786.25"), "OT125": ("0", "39.31"),
                                                    "GROSS": ("817.70", "825.56")},
     "timesheet=Timesheet(employee_id='emp-3', hourly_rate=Decimal('31.45'), shifts=(Shift(start=datetime.datetime("
     "2024, 1, 1, 22, 0), end=datetime.datetime(2024, 1, 2, 8, 0)),))"),
]


def money_for(test: dict, idx: int) -> tuple[dict | None, dict | None]:
    if test["area"] != "payroll-core":
        return None, None
    ctx, lines, call = MONEY_BUGS[idx % len(MONEY_BUGS)]
    money = {"context": ctx, "currency": "USD",
             "lines": {k: {"expected": e, "actual": a} for k, (e, a) in lines.items()}}
    return money, {"test": test["name"], "call": call, "source": "hypothesis"}


def make_run(branch, author, suites, when, *, trigger, selection, changed=(), explain=(), bug=None,
             secret=None, release_id=None, days_ago=0.0):
    run = analytics.create_run({"branch": branch, "author": author, "trigger": trigger, "status": "running",
                                "suites": suites, "selection": selection, "changed_files": list(changed),
                                "explain": list(explain), "release_id": release_id,
                                "commit": f"{rnd.getrandbits(28):07x}", "started_at": when.isoformat()})
    tests = [t for s in suites for t in BY_SUITE.get(s, [])]
    broken = set()
    if bug:
        broken |= {t["test_id"] for t in BY_SUITE[bug[0]][: bug[1]]}
    if secret:
        broken |= {BY_SUITE[secret][0]["test_id"]}
    db.execute("UPDATE runs SET expected=? WHERE id=?", (len(tests), run["id"]))
    ts = when
    for i, t in enumerate(tests):
        ts += timedelta(seconds=t["base_duration"] + rnd.uniform(0.05, 0.3))
        st = outcome(t, rnd, broken, days_ago)
        dur = round(t["base_duration"] * rnd.uniform(0.7, 1.4), 3)
        money = example = None
        if st == "failed" and t["test_id"] in broken:
            money, example = money_for(t, i)
        analytics.ingest_result(run["id"], {**t, "status": st, "duration": dur, "ts": ts.isoformat(),
                                            "money": money, "example": example,
                                            "message": "AssertionError: see report" if st == "failed" else None})
        if st == "failed" and t.get("flake"):  # rerun once, like pytest-rerunfailures
            st2 = "passed" if rnd.random() > t["flake"] else "failed"
            analytics.ingest_result(run["id"], {**t, "status": st2, "duration": dur, "attempt": 2,
                                                "ts": ts.isoformat()})
    counts = analytics.run_counts(run["id"])
    status = "failed" if counts["failed"] else "passed"
    db.execute("UPDATE runs SET status=?, finished_at=? WHERE id=?", (status, ts.isoformat(), run["id"]))
    if release_id:
        analytics.evaluate_release(release_id, analytics.get_run(run["id"]))
    return run["id"], status


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "demo.db"
    for p in (path, path.with_suffix(".db-wal"), path.with_suffix(".db-shm")):
        p.unlink(missing_ok=True)
    create_app(str(path))
    db.set_setting("impact_rules", RULES)
    db.set_setting("currency", "USD")

    rel_old = db.execute("INSERT INTO releases(version, branch, status, target_date, gate, suites, notes, created_at)"
                         " VALUES(?,?,?,?,?,?,?,?)", ("2.3.0", "main", "planned", (NOW - timedelta(days=9)).date()
                                                      .isoformat(), 95, "[]", "Ночные смены, отчёт по переработкам",
                                                      (NOW - timedelta(days=14)).isoformat()))
    rel_new = db.execute("INSERT INTO releases(version, branch, status, target_date, gate, suites, notes, created_at)"
                         " VALUES(?,?,?,?,?,?,?,?)", ("2.4.0", "release/2.4", "planned", (NOW + timedelta(days=3))
                                                      .date().isoformat(), 95, "[]",
                                                      "Округление денег, новая расчётка, пагинация API",
                                                      (NOW - timedelta(days=4)).isoformat()))
    db.execute("INSERT INTO releases(version, branch, status, target_date, gate, suites, notes, created_at)"
               " VALUES(?,?,?,?,?,?,?,?)", ("2.5.0", "main", "planned", (NOW + timedelta(days=17)).date().isoformat(),
                                            97, json.dumps(["overtime", "rules", "oracle", "money"]),
                                            "Калифорнийские сверхурочные", NOW.isoformat()))

    cov = 78.4
    for day in range(14, 0, -1):
        base = NOW - timedelta(days=day)
        # nightly full regression on main
        rid, _ = make_run("main", None, list(BY_SUITE), base.replace(hour=2, minute=0), trigger="ci",
                          selection="full", days_ago=day)
        cov = min(88.0, cov + rnd.uniform(-0.6, 0.9))
        areas = {"payroll-core": cov + 6, "integrations": cov - 3, "web-ui": cov - 12, "reporting": cov - 8,
                 "platform": cov + 2}
        per_area = {k: round(min(v, 99), 2) for k, v in areas.items()}
        analytics.add_coverage(rid, "main", {"total": round(cov, 2), **per_area})
        db.execute("UPDATE coverage SET ts=? WHERE run_id=?", ((base.replace(hour=3)).isoformat(), rid))
        if day == 9:
            make_run("main", None, list(BY_SUITE), base.replace(hour=11), trigger="release", selection="release",
                     release_id=rel_old, days_ago=day)
            db.execute("UPDATE releases SET status='shipped' WHERE id=?", (rel_old,))

        # developer pushes: each branch is pushed on some days, the diff picks suites
        for branch, (author, files, suites, bug, secret) in BRANCHES.items():
            if rnd.random() > 0.45 and day > 2:
                continue
            hour = rnd.randint(9, 18)
            explain = [{"file": f, "suites": suites, "why": "module name", "kind": "module",
                        "args": {"stem": Path(f).stem}} for f in files]
            full = "pyproject.toml" in files
            rid, st = make_run(branch, author, suites, base.replace(hour=hour, minute=rnd.randint(0, 59)),
                               trigger="push", selection="full" if full else "impact", changed=files,
                               explain=explain, bug=bug if day <= 6 else None, secret=secret if day <= 6 else None,
                               days_ago=day)
            # the secret co-failure only surfaces in a full run of the branch afterwards
            if secret and day <= 6 and day % 2 == 0:
                make_run(branch, author, list(BY_SUITE), base.replace(hour=min(hour + 2, 23)), trigger="ci",
                         selection="full", changed=files, bug=bug, secret=secret, days_ago=day)

    # release 2.4 branch: verification found the money bug -> blocked
    make_run("release/2.4", "tim.b", list(BY_SUITE), NOW - timedelta(hours=5), trigger="release",
             selection="release", release_id=rel_new, bug=("money", 1), days_ago=0)

    ids = [t["test_id"] for t in BY_SUITE["overtime"][:6]]
    r1 = db.execute("INSERT INTO rooms(name, description, branch, created_at) VALUES(?,?,?,?)",
                    ("Сверхурочные: граница 40 часов", "Ручная проверка порога и ночных смен перед 2.4",
                     "release/2.4", NOW.isoformat()))
    r2 = db.execute("INSERT INTO rooms(name, description, branch, created_at) VALUES(?,?,?,?)",
                    ("Смоук перед релизом", "Короткий набор для go/no-go", "main", NOW.isoformat()))
    for i, tid in enumerate(ids):
        db.execute("INSERT INTO room_tests(room_id, test_id, ticket) VALUES(?,?,?)",
                   (r1, tid, "PAY-231" if i < 3 else "PAY-238" if i < 5 else None))
    for t in BY_SUITE["smoke"] + BY_SUITE["login-ui"][:3]:
        db.execute("INSERT INTO room_tests(room_id, test_id, ticket) VALUES(?,?,?)",
                   (r2, t["test_id"], "AUTH-17" if t["suite"] == "login-ui" else None))

    n_runs = db.row("SELECT COUNT(*) n FROM runs")["n"]
    n_res = db.row("SELECT COUNT(*) n FROM results")["n"]
    print(f"seeded {len(CAT)} tests, {n_runs} runs, {n_res} results into {path}")


if __name__ == "__main__":
    main()
