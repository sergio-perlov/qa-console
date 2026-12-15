"""pytest plugin: streams every test result as JSON to the QA Console.

Enable with `-p qa_console.pytest_plugin` (the console does it for runs it launches).
It does nothing unless QA_CONSOLE_URL is set. Stdlib only, so it works in any project's venv.

Environment:
  QA_CONSOLE_URL     e.g. http://127.0.0.1:5000
  QA_RUN_ID          attach to a run the console already created (set by the console runner)
  QA_BRANCH          branch name (default: current git branch)
  QA_CONSOLE_TOKEN   sent as X-QA-Token if the console requires it
  QA_COVERAGE_JSON   path to a `coverage json` report to upload at the end
  QA_ATTACH          "off" to upload no files
  QA_ARTIFACTS       folders to watch for files a test leaves, comma-separated
                     (default: pytest-playwright's --output, else test-results)

Attachments: files that appear or change in the watched folders while a test runs (pytest-playwright's
screenshots, videos and traces land there at teardown) are uploaded to that attempt of the test, as are
paths the test names itself: record_property("qa_attach", "path/to/file" or [paths]).

Payroll extras (picked up automatically from a failing test):
  money    the "Payroll discrepancies" report of payroll-testkit (or record_property("qa_money", {...}))
  example  Hypothesis' "Falsifying example: test(...)" note (or record_property("qa_example", {...}))

Classification of tests:
  suite  = test module name without "test_"   (override: @pytest.mark.suite("name"))
  area   = parent directory of the module      (override: @pytest.mark.area("name"))
  markers = every other marker on the test
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

_SKIP_MARKERS = {"parametrize", "usefixtures", "filterwarnings", "suite", "area", "owner", "skipif", "xfail", "skip"}


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except OSError:
        return None


class Reporter:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.token = os.environ.get("QA_CONSOLE_TOKEN")
        self.run_id: int | None = None
        self.meta: dict[str, dict] = {}
        self.attempts: dict[str, int] = {}
        self.q: queue.Queue = queue.Queue()
        self.worker = threading.Thread(target=self._drain, daemon=True)
        self.failed_requests = 0
        self.attach = os.environ.get("QA_ATTACH", "").lower() not in ("off", "0", "false", "no")
        self.watch: list[Path] = []
        self.before: dict[str, dict[Path, float]] = {}

    # -- http
    def call(self, method: str, path: str, payload=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=json.dumps(payload).encode() if payload is not None else None,
                                     headers={"Content-Type": "application/json",
                                              **({"X-QA-Token": self.token} if self.token else {})})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read() or b"null")

    def upload(self, path: Path, test_id: str, attempt: int) -> None:
        qs = urllib.parse.urlencode({"test_id": test_id, "name": path.name, "attempt": attempt})
        req = urllib.request.Request(f"{self.url}/api/runs/{self.run_id}/attachments?{qs}", method="POST",
                                     data=path.read_bytes(),
                                     headers={"Content-Type": "application/octet-stream",
                                              **({"X-QA-Token": self.token} if self.token else {})})
        with urllib.request.urlopen(req, timeout=60):
            pass

    def _drain(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            if "_file" in item:  # files go one by one, results in batches
                try:
                    self.upload(item["_file"], item["test_id"], item["attempt"])
                except Exception:
                    self.failed_requests += 1
                continue
            batch = [item]
            while len(batch) < 50:
                try:
                    nxt = self.q.get_nowait()
                except queue.Empty:
                    break
                if nxt is None or "_file" in nxt:
                    self.q.put(nxt)  # keep it for the next round, after this batch
                    break
                batch.append(nxt)
            try:
                self.call("POST", f"/api/runs/{self.run_id}/results", batch)
            except Exception:
                self.failed_requests += 1

    # -- hooks
    def pytest_sessionstart(self, session):
        env_run = os.environ.get("QA_RUN_ID")
        try:
            if env_run:
                self.run_id = int(env_run)
                self.call("PATCH", f"/api/runs/{self.run_id}", {"status": "running"})
            else:
                run = self.call("POST", "/api/runs", {
                    "branch": os.environ.get("QA_BRANCH") or _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
                    "commit": _git("rev-parse", "--short", "HEAD"),
                    "author": _git("log", "-1", "--format=%an"),
                    "trigger": "ci" if os.environ.get("CI") else "manual",
                })
                self.run_id = run["id"]
        except Exception as e:  # console down must never break the test session
            session.config.issue_config_time_warning(pytest.PytestWarning(f"qa-console unreachable: {e}"), 2)
            self.run_id = None
            return
        if self.attach:
            dirs = os.environ.get("QA_ARTIFACTS")
            if dirs:
                names = [d.strip() for d in dirs.split(",") if d.strip()]
            else:
                try:
                    names = [session.config.getoption("output")]  # pytest-playwright's --output
                except ValueError:
                    names = ["test-results"]
            root = Path(str(session.config.rootpath))
            self.watch = [p if p.is_absolute() else root / p for p in map(Path, names)]
        self.worker.start()

    def pytest_collection_modifyitems(self, session, config, items):
        for it in items:
            marks = {m.name: m for m in it.iter_markers()}
            path = Path(str(it.fspath))
            suite = marks["suite"].args[0] if "suite" in marks else path.stem.removeprefix("test_").replace("_", "-")
            area = marks["area"].args[0] if "area" in marks else path.parent.name
            self.meta[it.nodeid] = {
                "name": it.name, "suite": suite, "area": area, "file": it.nodeid.split("::")[0],
                "owner": marks["owner"].args[0] if "owner" in marks else None,
                "markers": sorted(n for n in marks if n not in _SKIP_MARKERS),
            }
        if self.run_id:
            try:
                self.call("PATCH", f"/api/runs/{self.run_id}", {"expected": len(items)})
            except Exception:
                pass

    def pytest_runtest_logreport(self, report):
        if not self.run_id:
            return
        if report.when == "teardown" and self.attach:  # Playwright writes video and trace while tearing down
            self._send_files(report)
        if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
            outcome = report.outcome
            if outcome == "rerun":
                outcome = "failed"
            xfail = getattr(report, "wasxfail", None)
            if xfail is not None:
                # An expected failure is a known bug, not a pass: counting it as passed would inflate the pass rate
                # and hide it. Report it as skipped with its reason, like pytest keeps it apart from "passed".
                # A non-strict XPASS is a pass (pytest does not fail the run); strict XPASS arrives as "failed".
                outcome = "skipped" if report.skipped else "passed"
            if report.when == "setup" and outcome == "failed":
                outcome = "error"
            n = self.attempts.get(report.nodeid, 0) + 1
            self.attempts[report.nodeid] = n
            msg = None
            if outcome in ("failed", "error"):
                msg = str(report.longrepr)[-3000:]
            elif xfail is not None:
                msg = f"XFAIL: {xfail}" if report.skipped else f"XPASS: {xfail}"
            elif outcome == "skipped" and isinstance(report.longrepr, tuple):
                msg = report.longrepr[2]
            payload = {"test_id": report.nodeid, "status": outcome, "duration": round(report.duration, 4),
                       "attempt": n, "message": msg, **self.meta.get(report.nodeid, {})}
            if outcome in ("failed", "error"):
                props = dict(report.user_properties)
                text = getattr(report, "_qa_text", None) or _strip_e(str(report.longrepr))
                payload["money"] = props.get("qa_money") or parse_money(text)
                payload["example"] = props.get("qa_example") or parse_example(text)
            self.q.put(payload)

    # -- attachments
    def _snapshot(self) -> dict[Path, float]:
        out = {}
        for d in self.watch:
            if d.is_dir():
                for p in d.rglob("*"):
                    try:
                        if p.is_file():
                            out[p] = p.stat().st_mtime
                    except OSError:
                        pass
        return out

    def pytest_runtest_logstart(self, nodeid, location):
        if self.run_id and self.watch:
            self.before[nodeid] = self._snapshot()

    def _send_files(self, report):
        before = self.before.pop(report.nodeid, None)
        files = [p for p, m in self._snapshot().items() if before is not None and before.get(p) != m]
        for key, value in report.user_properties:
            if key == "qa_attach":
                files += [Path(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
        attempt = self.attempts.get(report.nodeid, 1)
        for p in dict.fromkeys(files):  # unique, in order
            if p.is_file():
                self.q.put({"_file": p, "test_id": report.nodeid, "attempt": attempt})

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        if call.excinfo is not None:  # the exception itself is cleaner than the formatted traceback
            exc = call.excinfo.value
            outcome.get_result()._qa_text = "\n".join([str(exc), *getattr(exc, "__notes__", [])])

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        if not self.run_id:
            return
        self.q.put(None)
        self.worker.join(timeout=30)
        cov = os.environ.get("QA_COVERAGE_JSON")
        try:
            if cov and Path(cov).exists():
                self.call("POST", f"/api/runs/{self.run_id}/coverage", _coverage_payload(Path(cov)))
            status = "failed" if exitstatus not in (0, 5) else None
            self.call("POST", f"/api/runs/{self.run_id}/finish", {"status": status} if status else {})
        except Exception:
            self.failed_requests += 1


_REPORT = re.compile(r"Payroll discrepancies(?: for (?P<ctx>[^\n]*?))?:\n(?P<body>(?:[ \t]+\S+\s+expected.*\n?)+)")
_LINE = re.compile(r"^\s+(?P<code>\S+)\s+expected\s+(?P<exp>-?[\d.]+)\s+actual\s+(?P<act>-?[\d.]+)", re.M)


def _strip_e(text: str) -> str:
    return re.sub(r"^E {1,3}", "", text, flags=re.M)


def parse_money(text: str) -> dict | None:
    """Read payroll-testkit's discrepancy report (diff.format_report). Amounts stay strings: no float."""
    m = _REPORT.search(text)
    if not m:
        return None
    lines = {x["code"]: {"expected": x["exp"], "actual": x["act"]} for x in _LINE.finditer(m["body"])}
    return {"context": m["ctx"] or "", "lines": lines, "currency": os.environ.get("QA_CURRENCY", "")}


def parse_example(text: str) -> dict | None:
    """Extract Hypothesis' shrunk example: 'Falsifying example: test_x(\n    arg=...,\n)'."""
    # "Falsifying example:" (older Hypothesis) or "Failing test case:" (newer)
    m = re.search(r"(?:Falsifying (?:explicit )?example|Failing test case): (?P<test>\w+)\(\n(?P<args>.*?)\n\)",
                  text, re.S)
    if not m:
        return None
    args = "\n".join(line.removeprefix("    ") for line in m["args"].splitlines()).strip().rstrip(",")
    return {"test": m["test"], "call": args, "source": "hypothesis"}


def _coverage_payload(path: Path) -> dict:
    """Total + per-module percentage from a `coverage json` report.

    Grouped by feature module: src/<pkg>/money.py -> "money", src/<pkg>/rules/... -> "rules".
    Without src/, the first path part is the group."""
    data = json.loads(path.read_text())
    areas: dict[str, list[int]] = {}
    for fname, f in data.get("files", {}).items():
        parts = Path(fname).parts
        if parts[0] == "src" and len(parts) > 2:
            pkg, parts = parts[1], parts[2:]
        else:
            pkg = parts[0]
        key = Path(parts[0]).stem
        key = pkg if key == "__init__" else key
        s = f["summary"]
        a = areas.setdefault(key, [0, 0])
        a[0] += s["covered_lines"]
        a[1] += s["num_statements"]
    return {"total": round(data["totals"]["percent_covered"], 2),
            "areas": {k: round(100 * c / n, 2) for k, (c, n) in areas.items() if n}}


def pytest_configure(config):
    config.addinivalue_line("markers", "suite(name): QA Console suite")
    config.addinivalue_line("markers", "area(name): QA Console product area")
    config.addinivalue_line("markers", "owner(name): QA Console owner")
    url = os.environ.get("QA_CONSOLE_URL")
    if url and not config.pluginmanager.has_plugin("qa-console-reporter"):
        config.pluginmanager.register(Reporter(url), "qa-console-reporter")
