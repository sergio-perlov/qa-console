"""Tests of the console: ingestion contract, classification, money, impact selection, plugin parsing."""
from __future__ import annotations

import json

import pytest

from qa_console import analytics, create_app, db, gitimpact, runner
from qa_console.pytest_plugin import _strip_e, parse_example, parse_money


@pytest.fixture()
def client(tmp_path):
    return create_app(str(tmp_path / "t.db")).test_client()


def post_run(c, branch="main", **kw):
    return c.post("/api/runs", json={"branch": branch, **kw}).get_json()["id"]


def result(test_id, status, suite="money", **kw):
    return {"test_id": test_id, "status": status, "suite": suite, "area": "core", **kw}


def test_ingest_and_finish_computes_status(client):
    rid = post_run(client)
    r = client.post(f"/api/runs/{rid}/results", json=[result("t::a", "passed"), result("t::b", "failed")])
    assert r.status_code == 201
    run = client.post(f"/api/runs/{rid}/finish", json={}).get_json()
    assert (run["status"], run["passed"], run["failed"]) == ("failed", 1, 1)


def test_only_final_attempt_counts(client):
    rid = post_run(client)
    client.post(f"/api/runs/{rid}/results", json=[result("t::a", "failed"), result("t::a", "passed", attempt=2)])
    run = client.post(f"/api/runs/{rid}/finish", json={}).get_json()
    assert (run["status"], run["passed"], run["failed"], run["retried"]) == ("passed", 1, 0, 1)


def test_unknown_status_is_rejected(client):
    rid = post_run(client)
    assert client.post(f"/api/runs/{rid}/results", json=result("t::a", "weird")).status_code == 400


def test_pass_on_retry_is_flaky_and_streak_is_broken(client):
    for _ in range(4):
        rid = post_run(client)
        client.post(f"/api/runs/{rid}/results", json=[
            result("t::retry", "failed"), result("t::retry", "passed", attempt=2),
            result("t::dead", "failed"), result("t::ok", "passed")])
        client.post(f"/api/runs/{rid}/finish", json={})
    h = analytics.test_health()
    assert h["t::retry"]["class"] == "flaky"
    assert h["t::dead"]["class"] == "broken"
    assert h["t::ok"]["class"] == "stable"


def test_feature_branch_regression_is_not_flaky(client):
    # passes on main, fails on a feature branch: that is the branch's regression, not flakiness
    for branch, st in [("main", "passed"), ("feat/x", "failed")] * 4:
        rid = post_run(client, branch)
        client.post(f"/api/runs/{rid}/results", json=result("t::a", st))
        client.post(f"/api/runs/{rid}/finish", json={})
    assert analytics.test_health()["t::a"]["class"] == "stable"
    feat = next(b for b in analytics.branch_status() if b["branch"] == "feat/x")
    assert feat["new_failures"] == ["t::a"]


MONEY = {"currency": "USD", "context": "1 shift", "lines": {
    "REG": {"expected": "3.63", "actual": "3.62"}, "GROSS": {"expected": "3.63", "actual": "3.62"}}}


def test_money_summed_as_decimal_and_gross_not_double_counted(client):
    rid = post_run(client)
    client.post(f"/api/runs/{rid}/results", json=[
        result("t::a", "failed", money=MONEY), result("t::b", "failed", money=MONEY)])
    client.post(f"/api/runs/{rid}/finish", json={})
    m = client.get("/api/money").get_json()
    assert m["abs_total"] == "0.02"            # 0.01 + 0.01 exactly, not 0.019999…
    assert [c["code"] for c in m["by_code"]] == ["REG"]
    assert m["by_code"][0]["under"] == "-0.02"


def test_money_of_a_test_fixed_on_retry_is_not_at_risk(client):
    rid = post_run(client)
    client.post(f"/api/runs/{rid}/results", json=[
        result("t::a", "failed", money=MONEY), result("t::a", "passed", attempt=2)])
    client.post(f"/api/runs/{rid}/finish", json={})
    assert client.get("/api/money").get_json()["tests"] == []


def test_money_blocks_release_even_above_gate(client):
    rel = client.post("/api/releases", json={"version": "1.0", "gate": 50}).get_json()["id"]
    rid = post_run(client, release_id=rel)
    client.post(f"/api/runs/{rid}/results", json=[result(f"t::{i}", "passed") for i in range(9)]
                + [result("t::m", "failed", money=MONEY)])
    client.post(f"/api/runs/{rid}/finish", json={})
    assert db.row("SELECT status FROM releases WHERE id=?", (rel,))["status"] == "blocked"


def test_repro_snippet(client):
    rid = post_run(client)
    ex = {"test": "test_x", "call": "timesheet=Timesheet(hourly_rate=Decimal('7.25'), "
                                    "shifts=(Shift(start=datetime.datetime(2024, 1, 1, 0, 0)),))"}
    saved = client.post(f"/api/runs/{rid}/results", json=result("t.py::test_x", "failed", example=ex)).get_json()
    res_id = db.row("SELECT id FROM results WHERE run_id=?", (rid,))["id"]
    code = client.get(f"/api/results/{res_id}").get_json()["repro"]["code"]
    assert saved["saved"] == 1
    for line in ("import datetime", "from decimal import Decimal", "from hypothesis import example",
                 "from payroll_testkit.model import Shift", "from payroll_testkit.model import Timesheet", "@example("):
        assert line in code


def test_impact_rules_module_and_fallback(client):
    rid = post_run(client)
    client.post(f"/api/runs/{rid}/results", json=[
        result("tests/test_money.py::a", "passed", file="tests/test_money.py"),
        result("tests/test_rules.py::a", "passed", suite="rules")])
    sel = gitimpact.select_suites(["src/pkg/money.py", "README.md", "src/pkg/unknown.py"],
                                  rules=[{"pattern": "*.md", "suites": []}], history={})
    assert sel["suites"] == ["money", "smoke"]
    kinds = {e["file"]: e["kind"] for e in sel["files"]}
    assert kinds == {"src/pkg/money.py": "module", "README.md": "rule_none", "src/pkg/unknown.py": "fallback"}
    full = gitimpact.select_suites(["pyproject.toml"], history={},
                                   rules=[{"pattern": "pyproject.toml", "suites": ["*"]}])
    assert full["full"] and full["suites"] == ["money", "rules"]


def test_history_does_not_repeat_a_rule_pick(client):
    sel = gitimpact.select_suites(["web/a.tsx"], rules=[{"pattern": "web/*", "suites": ["ui"]}],
                                  history={"web/a.tsx": {"ui": [5, 5], "api": [3, 4]}})
    assert [(e["kind"], e["suites"]) for e in sel["files"]] == [("rule", ["ui"]), ("history", ["api"])]


@pytest.mark.parametrize("fails,seen,picked", [(1, 1, False), (2, 7, False), (2, 6, True), (3, 3, True)])
def test_history_threshold(client, fails, seen, picked):
    # boundaries: needs >= 2 co-failures and >= 30% of the runs where the file changed
    sel = gitimpact.select_suites(["src/a.py"], rules=[], history={"src/a.py": {"reports": [fails, seen]}})
    assert ("reports" in sel["suites"]) is picked


def test_plugin_parses_payroll_report_and_hypothesis_example():
    text = _strip_e("E   AssertionError: Payroll discrepancies for 5 shifts, 40.0167h at 7.25/h:\n"
                    "E     OT150      expected       0.18  actual          0  diff -0.18\n"
                    "E     GROSS      expected     290.12  actual     289.94  diff -0.18\n")
    m = parse_money(text)
    assert m["context"] == "5 shifts, 40.0167h at 7.25/h"
    assert m["lines"]["OT150"] == {"expected": "0.18", "actual": "0"}
    ex = parse_example("Falsifying example: test_t(\n    timesheet=Timesheet(employee_id='e'),\n)")
    assert ex == {"test": "test_t", "call": "timesheet=Timesheet(employee_id='e')", "source": "hypothesis"}
    assert parse_money("AssertionError: 1 != 2") is None
    newer = parse_example("Failing test case: test_t(\n    timesheet=Timesheet(\n     employee_id='e'),\n)")
    assert newer["test"] == "test_t" and newer["call"] == "timesheet=Timesheet(\n employee_id='e')"


def test_settings_roundtrip_and_index(client):
    client.put("/api/settings", json={"theme": {"--c-accent": "#ff0000"}, "not_a_key": 1})
    s = client.get("/api/settings").get_json()
    assert s["theme"] == {"--c-accent": "#ff0000"} and "not_a_key" not in s
    assert b"QA Console" in client.get("/").data


def test_runner_loads_plugin_once():
    cmd = runner.pytest_command("python", "-v --color=no", ["tests/test_a.py"])
    assert cmd[cmd.index("no:qa_console") - 1] == "-p"
    assert cmd.count("qa_console.pytest_plugin") == 1
    assert cmd.index("no:qa_console") < cmd.index("qa_console.pytest_plugin")
    assert cmd[-3:] == ["-v", "--color=no", "tests/test_a.py"]


def _report(nodeid, when, outcome, **kw):
    from types import SimpleNamespace
    return SimpleNamespace(nodeid=nodeid, when=when, outcome=outcome, duration=0.01, longrepr=None, user_properties=[],
                           skipped=outcome == "skipped", passed=outcome == "passed", failed=outcome == "failed", **kw)


def test_plugin_reports_xfail_as_skipped_not_passed():
    from qa_console.pytest_plugin import Reporter
    r = Reporter("http://unused")
    r.run_id = 1
    r.pytest_runtest_logreport(_report("t.py::known_bug", "call", "skipped", wasxfail="demo: float money"))
    r.pytest_runtest_logreport(_report("t.py::xpass", "call", "passed", wasxfail="flaky fix"))
    r.pytest_runtest_logreport(_report("t.py::ok", "call", "passed"))
    got = {p["test_id"]: (p["status"], p["message"]) for p in [r.q.get_nowait() for _ in range(3)]}
    assert got["t.py::known_bug"] == ("skipped", "XFAIL: demo: float money")
    assert got["t.py::xpass"] == ("passed", "XPASS: flaky fix")
    assert got["t.py::ok"] == ("passed", None)


def test_pass_rate_has_one_definition_everywhere(client):
    """Final attempt per test per run, skipped excluded — same number on every page."""
    rid = post_run(client)
    client.post(f"/api/runs/{rid}/results", json=[
        result("t::a", "failed"), result("t::a", "passed", attempt=2),   # counts once, as passed
        result("t::b", "failed"), result("t::c", "passed"), result("t::d", "skipped")])
    client.post(f"/api/runs/{rid}/finish", json={})
    ov = analytics.overview()
    q = analytics.quality()
    assert ov["kpi"]["pass_rate"] == q["kpi"]["pass_rate"] == round(100 * 2 / 3, 1)
    assert ov["kpi"]["executed"] == 3
    assert [d["rate"] for d in ov["daily"]] == [ov["kpi"]["pass_rate"]]
    assert {x["name"]: x["rate"] for x in q["by_suite"]} == {"money": ov["kpi"]["pass_rate"]}


def test_history_shows_the_retry_that_makes_a_test_flaky(client):
    for _ in range(3):
        rid = post_run(client)
        client.post(f"/api/runs/{rid}/results", json=result("t::ok", "passed"))
        client.post(f"/api/runs/{rid}/finish", json={})
    rid = post_run(client, "feat/x")
    client.post(f"/api/runs/{rid}/results", json=[result("t::ok", "failed"), result("t::ok", "passed", attempt=2)])
    client.post(f"/api/runs/{rid}/finish", json={})
    h = analytics.test_health()["t::ok"]
    assert h["class"] == "flaky"
    assert h["flaky_reason"] == {"kind": "retry", "run": rid}


def test_coverage_is_grouped_by_feature_module(tmp_path):
    import json

    from qa_console.pytest_plugin import _coverage_payload
    def f(c, n):
        return {"summary": {"covered_lines": c, "num_statements": n}}
    rep = tmp_path / "c.json"
    rep.write_text(json.dumps({"totals": {"percent_covered": 75.0}, "files": {
        "src/pkg/__init__.py": f(1, 1), "src/pkg/money.py": f(3, 4),
        "src/pkg/rules/a.py": f(1, 2), "src/pkg/rules/b.py": f(1, 2)}}))
    p = _coverage_payload(rep)
    assert p["areas"] == {"pkg": 100.0, "money": 75.0, "rules": 50.0}


def test_feature_coverage_states(tmp_path):
    from qa_console import analytics, db
    db.init(str(tmp_path / "f.db"))
    for tid, st in [("t.py::a", "passed"), ("t.py::b[1]", "passed"), ("t.py::b[2]", "failed"), ("t.py::c", None)]:
        db.execute("INSERT INTO tests(test_id, name, last_status) VALUES(?,?,?)", (tid, tid, st))
    cat = [{"id": "f", "name": "F", "scenarios": [
        {"title": "ok", "tests": ["t.py::a"]},
        {"title": "bug", "tests": ["t.py::b"]},          # parametrized cases match; one failed
        {"title": "never ran", "tests": ["t.py::c"]},
        {"title": "gap", "tests": []}]}]
    r = analytics.feature_coverage(None, cat)
    assert [s["state"] for s in r["features"][0]["scenarios"]] == ["passing", "failing", "not_run", "gap"]
    assert r["total"] == 50.0 and r["passing_total"] == 25.0
    assert analytics.feature_coverage(None)["configured"] is False


# ---------------------------------------------------------------- installation
def test_installed_package_keeps_data_outside_site_packages(monkeypatch, tmp_path):
    import qa_console
    monkeypatch.delenv("QA_CONSOLE_DATA", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(qa_console, "__file__", str(tmp_path / "site-packages" / "qa_console" / "__init__.py"))
    assert qa_console.data_dir() == tmp_path / "xdg" / "qa-console"


def test_data_dir_env_wins(monkeypatch, tmp_path):
    import qa_console
    monkeypatch.setenv("QA_CONSOLE_DATA", str(tmp_path / "d"))
    assert qa_console.data_dir() == tmp_path / "d"


def test_demo_seed_fills_a_fresh_database(tmp_path):
    from qa_console.demo import seed
    path = tmp_path / "nested" / "demo.db"
    seed(path)
    create_app(str(path))
    assert db.row("SELECT COUNT(*) n FROM tests")["n"] > 50
    runs = db.row("SELECT COUNT(*) n FROM runs")["n"]
    seed(path)  # re-seeding wipes instead of doubling the history
    create_app(str(path))
    assert db.row("SELECT COUNT(*) n FROM runs")["n"] == runs


def test_cli_version(capsys):
    from qa_console.__main__ import main
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "qa-console" in capsys.readouterr().out


# ---------------------------------------------------------------- attachments
def attach(c, run_id, test_id, name, data=b"x", attempt=1, **headers):
    return c.post(f"/api/runs/{run_id}/attachments?test_id={test_id}&name={name}&attempt={attempt}",
                  data=data, headers=headers)


def test_attachment_upload_lists_on_result_and_serves_bytes(client):
    run = post_run(client)
    client.post(f"/api/runs/{run}/results", json=result("tests/ui/test_pay.py::test_slip", "failed"))
    png = b"\x89PNG\r\n\x1a\nfake"
    a = attach(client, run, "tests/ui/test_pay.py::test_slip", "screenshot.png", png).get_json()
    attach(client, run, "tests/ui/test_pay.py::test_slip", "trace.zip", b"PK")
    assert (a["kind"], a["mime"], a["size"]) == ("image", "image/png", len(png))
    res_id = client.get(f"/api/runs/{run}").get_json()["results"][0]
    assert res_id["attachments"] == 2
    detail = client.get(f"/api/results/{res_id['id']}").get_json()
    assert [x["kind"] for x in detail["attachments"]] == ["image", "trace"]
    got = client.get(f"/api/attachments/{a['id']}")
    assert got.data == png and got.mimetype == "image/png"
    assert "attachment" in client.get(f"/api/attachments/{a['id']}?download=1").headers["Content-Disposition"]


def test_attachment_belongs_to_its_attempt(client):
    run = post_run(client)
    tid = "tests/ui/test_pay.py::test_flaky"
    client.post(f"/api/runs/{run}/results", json=[result(tid, "failed", attempt=1), result(tid, "passed", attempt=2)])
    attach(client, run, tid, "video.webm", attempt=1)
    hist = {h["attempt"]: h["attachments"] for h in client.get(f"/api/tests/history?id={tid}").get_json()}
    assert hist == {1: 1, 2: 0}


@pytest.mark.parametrize("name, stored", [
    ("../../etc/passwd", "passwd"), ("C:\\\\x\\\\shot.png", "shot.png"), ("a b?.png", "a_b_.png"), ("..", "file"),
])
def test_attachment_name_cannot_escape_storage(client, name, stored):
    run = post_run(client)
    a = attach(client, run, "t::x", name).get_json()
    assert a["name"] == stored and ".." not in a["path"]


def test_attachment_kinds():
    from qa_console.attachments import kind_of
    assert [kind_of(n) for n in ["s.PNG", "v.webm", "trace.zip", "other.zip", "console.log", "x.bin"]] == \
        ["image", "video", "trace", "file", "text", "file"]
    from qa_console.attachments import _mime
    assert [_mime(n) for n in ["console.log", "net.har", "r.json", "s.png"]] == \
        ["text/plain", "text/plain", "application/json", "image/png"]


def test_attachment_size_limit_and_required_fields(client, monkeypatch):
    from qa_console import attachments
    run = post_run(client)
    monkeypatch.setattr(attachments, "MAX_MB", 0.001)
    assert attach(client, run, "t::x", "big.png", b"x" * 2000).status_code == 413
    assert client.post(f"/api/runs/{run}/attachments?name=a.png", data=b"x").status_code == 400
    assert attach(client, 999, "t::x", "a.png").status_code == 404


def test_attachment_upload_needs_token_when_set(client, monkeypatch):
    run = post_run(client)
    monkeypatch.setenv("QA_CONSOLE_TOKEN", "s3cret")
    assert attach(client, run, "t::x", "a.png").status_code == 401
    assert attach(client, run, "t::x", "a.png", **{"X-QA-Token": "s3cret"}).status_code == 201


def test_plugin_sends_files_that_appeared_during_the_test_and_named_ones(tmp_path):
    from types import SimpleNamespace

    from qa_console.pytest_plugin import Reporter
    out = tmp_path / "test-results"
    out.mkdir()
    (out / "old.png").write_bytes(b"old")  # left by an earlier test: not this test's file
    named = tmp_path / "console.log"
    named.write_text("log")
    rep = Reporter("http://console")
    rep.run_id, rep.watch, rep.attempts = 1, [out], {"t::a": 2}
    rep.pytest_runtest_logstart("t::a", None)
    (out / "t-a").mkdir()
    (out / "t-a" / "video.webm").write_bytes(b"v")
    (out / "t-a" / "trace.zip").write_bytes(b"z")
    rep._send_files(SimpleNamespace(nodeid="t::a", user_properties=[("qa_attach", [str(named), str(named)])]))
    sent = []
    while not rep.q.empty():
        sent.append(rep.q.get())
    assert sorted(x["_file"].name for x in sent) == ["console.log", "trace.zip", "video.webm"]
    assert {(x["test_id"], x["attempt"]) for x in sent} == {("t::a", 2)}


def test_plugin_attachments_can_be_switched_off(monkeypatch):
    from qa_console.pytest_plugin import Reporter
    monkeypatch.setenv("QA_ATTACH", "off")
    assert Reporter("http://console").attach is False


# ---------------------------------------------------------------- MCP server for coding agents
def mcp_session(lines, console=None):
    import io

    from qa_console import mcp
    out = io.StringIO()
    if console:
        orig = mcp.Console
        mcp.Console = lambda url, token=None: console
    try:
        mcp.serve("http://x", stdin=io.StringIO("\n".join(json.dumps(m) for m in lines) + "\n"), stdout=out)
    finally:
        if console:
            mcp.Console = orig
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_mcp_handshake_and_tool_list():
    r = mcp_session([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},  # notification: no reply
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "nope"},
    ])
    assert [x["id"] for x in r] == [1, 2, 3]
    assert r[0]["result"]["serverInfo"]["name"] == "qa-console" and "tools" in r[0]["result"]["capabilities"]
    names = {t["name"] for t in r[1]["result"]["tools"]}
    assert {"run_tests", "tests_for_change", "coverage_gaps", "failure_details", "link_test_to_scenario"} <= names
    assert all(t["inputSchema"]["type"] == "object" for t in r[1]["result"]["tools"])
    assert r[2]["error"]["code"] == -32601


class FakeConsole:
    """Answers like the console: one run that finishes on the second poll with one failure and a screenshot."""
    url = "http://console"

    def __init__(self):
        self.polls, self.launched = 0, None

    def link(self, p):
        return self.url + p

    def call(self, method, path, payload=None, timeout=30):
        if path == "/launch":
            self.launched = payload
            return {"id": 7, "status": "queued"}
        if path == "/runs/7":
            self.polls += 1
            return {"id": 7, "status": "running" if self.polls < 2 else "failed", "branch": "main", "passed": 1,
                    "failed": 1, "skipped": 0, "duration": 3.2,
                    "results": [{"id": 70, "test_id": "t::ok", "status": "passed"},
                                {"id": 71, "test_id": "t::bad", "status": "failed"}]}
        if path == "/results/71":
            return {"id": 71, "test_id": "t::bad", "status": "failed", "run_id": 7, "attempt": 1,
                    "message": "AssertionError: net pay", "attachments": [{"id": 5, "name": "s.png", "kind": "image",
                                                                        "size": 9}]}
        raise AssertionError(path)


def test_mcp_run_tests_waits_and_returns_failures_with_evidence(monkeypatch):
    from qa_console import mcp
    monkeypatch.setattr(mcp.time, "sleep", lambda s: None)
    fake = FakeConsole()
    r = mcp_session([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "run_tests", "arguments": {"test_ids": ["t::ok", "t::bad"]}}}], fake)
    res = r[0]["result"]
    assert not res.get("isError")
    data = res["structuredContent"]
    assert fake.launched == {"test_ids": ["t::ok", "t::bad"], "trigger": "agent", "author": "qa-agent"}
    assert (data["status"], data["passed"], data["failed"]) == ("failed", 1, 1)
    assert data["failures"][0]["attachments"][0]["url"] == "http://console/api/attachments/5"
    assert json.loads(res["content"][0]["text"])["run_id"] == 7


def test_mcp_tool_errors_are_reported_to_the_agent_not_raised():
    r = mcp_session([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "run_tests", "arguments": {}}}], FakeConsole())
    assert r[0]["result"]["isError"] and "test_ids" in r[0]["result"]["content"][0]["text"]


CATALOG = """# features
[[feature]]
id = "pay"
name = "Pay"
scenarios = [
  { title = "Net pay shown", tests = ["a.py::t1"] },
  { title = "Empty", tests = [] },
]

[[feature]]
id = "other"
name = "Other"
scenarios = [
  { title = "Net pay shown", tests = [] },
]
"""


@pytest.mark.parametrize("feature, scenario, test_id, what, expect", [
    ("pay", "Net pay shown", "b.py::t2", "linked", '{ title = "Net pay shown", tests = ["a.py::t1", "b.py::t2"] },'),
    ("pay", "Empty", "b.py::t2", "linked", '{ title = "Empty", tests = ["b.py::t2"] },'),
    ("pay", "Net pay shown", "a.py::t1", "already linked", '"a.py::t1"] },'),
    ("pay", 'Payslip "PDF"', "c.py::t3", "scenario added", r'{ title = "Payslip \"PDF\"", tests = ["c.py::t3"] },'),
    ("other", "Net pay shown", "z.py::t", "linked", '{ title = "Net pay shown", tests = ["z.py::t"] },'),
])
def test_link_test_edits_only_the_right_feature(feature, scenario, test_id, what, expect):
    try:
        import tomllib
    except ImportError:  # Python 3.10: same fallback as the app, tomli is a dependency there
        import tomli as tomllib

    from qa_console.mcp import link_test
    text, got = link_test(CATALOG, feature, scenario, test_id)
    assert got == what and expect in text
    feats = {f["id"]: f for f in tomllib.loads(text)["feature"]}
    other = "other" if feature == "pay" else "pay"
    assert feats[other] == {f["id"]: f for f in tomllib.loads(CATALOG)["feature"]}[other]


def test_link_test_unknown_feature():
    from qa_console.mcp import ConsoleError, link_test
    with pytest.raises(ConsoleError):
        link_test(CATALOG, "nope", "x", "y")


def test_init_agent_writes_mcp_config_and_skill(tmp_path):
    from qa_console.agent_setup import write_setup
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    write_setup(tmp_path, "http://qa:5000", ["/usr/bin/qa-console"])
    cfg = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]
    assert cfg["other"] == {"command": "x"}
    assert cfg["qa-console"] == {"command": "/usr/bin/qa-console", "args": ["mcp", "--url", "http://qa:5000"]}
    assert (tmp_path / ".claude/skills/qa-console/SKILL.md").read_text().startswith("---\nname: qa-console")
