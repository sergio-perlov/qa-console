"""Shared fixtures: a live console on a real port, wired to a small git repository with real pytest tests."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from qa_console import create_app

REPO_FILES = {
    "pytest.ini": "[pytest]\nmarkers =\n    critical: must pass before a release\n",
    "src/payroll/pay.py": "def net(gross, tax):\n    return gross - tax\n",
    "tests/money/test_money.py": '''import pytest


@pytest.mark.critical
def test_rounds_half_up():
    assert round(2.675 * 100) / 100 in (2.67, 2.68)


def test_adds_cents():
    assert 10 + 5 == 15
''',
    "tests/payslip/test_payslip.py": '''from pathlib import Path

import pytest


@pytest.mark.critical
def test_net_is_shown():
    assert True


def test_net_after_fix():
    # fails until the "fix" lands: lets a retest turn red into green
    assert Path(__file__).with_name("fixed.flag").exists(), "net pay is wrong"
''',
}
MONEY = {"tests/money/test_money.py::test_rounds_half_up", "tests/money/test_money.py::test_adds_cents"}
PAYSLIP_OK = "tests/payslip/test_payslip.py::test_net_is_shown"
PAYSLIP_BAD = "tests/payslip/test_payslip.py::test_net_after_fix"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=qa", "-c", "user.email=qa@example.test", *args],
                          cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "product"
    for name, text in REPO_FILES.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_text(text)
    git(r, "init", "-q", "-b", "main")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


@pytest.fixture()
def live(tmp_path, repo, monkeypatch):
    """(test client, base URL) of a console on a real port, wired to the repo, running pytest with this Python."""
    app = create_app(str(tmp_path / "data" / "qa.db"))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("QA_CONSOLE_SELF_URL", url)
    c = app.test_client()
    c.put("/api/settings", json={
        "repo_path": str(repo), "python": sys.executable, "use_worktrees": False, "base_branch": "main",
        "extra_args": "-p no:cacheprovider -q --color=no",
        "impact_rules": [{"pattern": "src/payroll/*", "suites": ["payslip"]}],
    })
    yield c, url
    server.shutdown()


@pytest.fixture()
def console(live):
    return live[0]


def wait(c, run_id: int, timeout: float = 90) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = c.get(f"/api/runs/{run_id}").get_json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.2)
    raise AssertionError(f"run {run_id} still {run['status']} after {timeout}s:\n"
                         + c.get(f"/api/runs/{run_id}/log").get_data(as_text=True)[-2000:])


def launch(c, **body) -> dict:
    r = c.post("/api/launch", json=body)
    assert r.status_code == 201, r.get_data(as_text=True)
    return wait(c, r.get_json()["id"])


def ran(run: dict) -> dict[str, str]:
    """test id -> final status of every test the run executed."""
    out = {}
    for x in run["results"]:
        out[x["test_id"]] = x["status"]
    return out


