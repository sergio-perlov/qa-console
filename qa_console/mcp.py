"""MCP server: lets a coding agent (Claude Code, Cursor, Codex) work with the QA Console like a QA engineer.

    qa-console mcp [--url http://127.0.0.1:5000]       # stdio; the agent starts it

The agent asks which tests a change touches, which product scenarios have no tests yet, runs tests through
the console and reads the failure with its screenshots and traces, then links the test it wrote to a
scenario of qa-features.toml, so the check stays in the catalog and in feature coverage.

A thin client of the console's HTTP API, stdlib only: JSON-RPC 2.0, one message per line on stdin/stdout.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__

PROTOCOL = "2025-06-18"
DONE = {"passed", "failed", "aborted", "error"}


class ConsoleError(Exception):
    pass


class Console:
    def __init__(self, url: str, token: str | None = None):
        self.url = url.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, payload=None, timeout: float = 30):
        req = urllib.request.Request(self.url + "/api" + path, method=method,
                                     data=json.dumps(payload).encode() if payload is not None else None,
                                     headers={"Content-Type": "application/json",
                                              **({"X-QA-Token": self.token} if self.token else {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raise ConsoleError(f"{method} {path}: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from e
        except OSError as e:
            raise ConsoleError(f"QA Console is not reachable at {self.url} ({e}). Start it with `qa-console`, "
                               "or pass --url / QA_CONSOLE_URL.") from e

    def link(self, path: str) -> str:
        return self.url + path


# ------------------------------------------------------------------ tools
def _first_line(text: str | None, n: int = 200) -> str:
    return (text or "").strip().splitlines()[0][:n] if (text or "").strip() else ""


def t_overview(c: Console, a: dict) -> dict:
    o = c.call("GET", "/overview?days=" + str(int(a.get("days", 14))))
    k = o["kpi"]
    return {
        "pass_rate": k["pass_rate"], "tests": k["tests"], "flaky": k["flaky"], "broken": k["broken"],
        "new": k["new"], "coverage": k["coverage"], "runs": k["runs"], "failing_branches": k["failing_branches"],
        "money_at_risk": {"per_example": k["money_per_example"], "annual": k["money_annual"],
                          "currency": k["currency"], "tests": k["money_tests"]},
        "branches": [{"branch": b["branch"], "status": b.get("status"),
                      "failing_tests": b.get("failing_tests", [])[:10],
                      "known_failures": b.get("known_failures", [])[:10]} for b in o.get("branches", [])[:10]],
        "dashboard": c.link("/#/overview"),
    }


def t_list_tests(c: Console, a: dict) -> dict:
    rows = c.call("GET", "/tests")
    q = (a.get("query") or "").lower()
    keep = [t for t in rows
            if (not q or q in t["test_id"].lower())
            and (not a.get("class") or t["class"] == a["class"])
            and (not a.get("status") or t["last_status"] == a["status"])
            and (not a.get("suite") or t["suite"] == a["suite"])]
    limit = int(a.get("limit", 50))
    return {"total": len(keep), "tests": [
        {k: t.get(k) for k in ("test_id", "suite", "area", "class", "last_status", "pass_rate", "flip_rate",
                               "flaky_reason", "markers", "owner")} for t in keep[:limit]]}


def t_test_history(c: Console, a: dict) -> dict:
    h = c.call("GET", "/tests/history?" + urllib.parse.urlencode({"id": a["test_id"]}))
    return {"test_id": a["test_id"], "attempts": [
        {"result_id": r["id"], "run_id": r["run_id"], "branch": r["branch"], "status": r["status"],
         "attempt": r["attempt"], "when": r["ts"], "attachments": r.get("attachments", 0),
         "message": _first_line(r.get("message"))} for r in h[:int(a.get("limit", 20))]]}


def t_tests_for_change(c: Console, a: dict) -> dict:
    body = {"files": a["files"]} if a.get("files") else {"branch": a.get("branch")}
    if not body.get("files") and not body.get("branch"):
        raise ConsoleError("give `branch` or `files`")
    imp = c.call("POST", "/impact", body)
    return {"suites": imp["suites"], "full_run": imp.get("full", False), "of_suites": imp.get("total_suites"),
            "why": [{"file": f["file"], "suites": f["suites"], "reason": f.get("why")} for f in imp.get("files", [])]}


def t_coverage_gaps(c: Console, a: dict) -> dict:
    f = c.call("GET", "/features")
    if not f.get("configured"):
        return {"configured": False, "hint": f"No {f.get('file', 'qa-features.toml')} in the repository: "
                "add features and their scenarios there, then link tests to them."}
    want = set(a.get("states") or ["gap", "failing", "not_run"])
    gaps = []
    for feat in f["features"]:
        if a.get("feature") and a["feature"] not in (feat.get("id"), feat["name"]):
            continue
        for s in feat["scenarios"]:
            if s["state"] in want:
                gaps.append({"feature_id": feat.get("id"), "feature": feat["name"], "scenario": s["title"],
                             "state": s["state"], "tests": [t["test_id"] for t in s["tests"]]})
    return {"feature_coverage": f["total"], "scenarios": f["scenarios"], "counts": f["counts"], "gaps": gaps}


def _run_summary(c: Console, run_id: int, max_failures: int) -> dict:
    r = c.call("GET", f"/runs/{run_id}")
    final: dict[str, dict] = {}
    for x in r["results"]:
        final[x["test_id"]] = x
    bad = [x for x in final.values() if x["status"] in ("failed", "error")]
    out = {"run_id": run_id, "status": r["status"], "branch": r["branch"], "passed": r["passed"],
           "failed": r["failed"], "skipped": r["skipped"], "retried": r.get("retried", 0),
           "duration_s": r.get("duration"), "link": c.link(f"/#/runs?run={run_id}"), "failures": []}
    for x in bad[:max_failures]:
        d = c.call("GET", f"/results/{x['id']}")
        out["failures"].append({
            "test_id": x["test_id"], "result_id": x["id"], "status": x["status"],
            "message": (d.get("message") or "")[-1500:], "money": d.get("money"),
            "attachments": [{"name": f["name"], "kind": f["kind"], "url": c.link(f"/api/attachments/{f['id']}")}
                            for f in d.get("attachments", [])]})
    if len(bad) > max_failures:
        out["more_failures"] = len(bad) - max_failures
    return out


def t_run_tests(c: Console, a: dict) -> dict:
    if not any(a.get(k) for k in ("test_ids", "suites", "markers")) and not a.get("all"):
        raise ConsoleError("give test_ids, suites or markers (or all=true for a full run)")
    body = {k: a[k] for k in ("test_ids", "suites", "markers", "branch") if a.get(k)}
    body["trigger"] = "agent"
    body["author"] = a.get("author") or "qa-agent"
    run = c.call("POST", "/launch", body)
    if a.get("wait", True) is False:
        return {"run_id": run["id"], "status": run["status"], "link": c.link(f"/#/runs?run={run['id']}")}
    deadline = time.monotonic() + float(a.get("timeout_s", 900))
    status = run["status"]
    while status not in DONE and time.monotonic() < deadline:
        time.sleep(1.0)
        status = c.call("GET", f"/runs/{run['id']}")["status"]
    out = _run_summary(c, run["id"], int(a.get("max_failures", 10)))
    if status not in DONE:
        out["note"] = "still running when the wait ran out: call run_status later"
    return out


def t_run_status(c: Console, a: dict) -> dict:
    return _run_summary(c, int(a["run_id"]), int(a.get("max_failures", 10)))


def t_failure_details(c: Console, a: dict) -> dict:
    d = c.call("GET", f"/results/{int(a['result_id'])}")
    return {"test_id": d["test_id"], "status": d["status"], "run_id": d["run_id"], "branch": d.get("branch"),
            "attempt": d["attempt"], "message": d.get("message"), "money": d.get("money"),
            "minimal_example": d.get("repro"),
            "attachments": [{"name": f["name"], "kind": f["kind"], "size": f["size"],
                             "url": c.link(f"/api/attachments/{f['id']}")} for f in d.get("attachments", [])]}


# -- qa-features.toml: keep the agent's check in the feature catalog
def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a TOML basic string is a JSON string for our purposes


def link_test(text: str, feature_id: str, scenario: str, test_id: str) -> tuple[str, str]:
    """Add test_id to the scenario of the feature (creating the scenario if needed). Returns (text, what)."""
    blocks = [m.start() for m in re.finditer(r"^\[\[feature\]\]\s*$", text, re.M)] + [len(text)]
    for start, end in zip(blocks, blocks[1:], strict=False):
        block = text[start:end]
        if not re.search(rf'^id\s*=\s*{re.escape(_toml_str(feature_id))}\s*$', block, re.M):
            continue
        line = re.search(rf'^(?P<pre>\s*\{{\s*title\s*=\s*{re.escape(_toml_str(scenario))}\s*,\s*tests\s*=\s*\[)'
                         r'(?P<tests>[^\]]*)(?P<post>\].*)$', block, re.M)
        if line:
            tests = re.findall(r'"((?:[^"\\]|\\.)*)"', line["tests"])
            if test_id in tests:
                return text, "already linked"
            inner = ", ".join(_toml_str(t) for t in [*tests, test_id])
            new_block = block[:line.start()] + line["pre"] + inner + line["post"] + block[line.end():]
            return text[:start] + new_block + text[end:], "linked"
        close = re.search(r"^\]\s*$", block[block.find("scenarios"):] if "scenarios" in block else "", re.M)
        if not close:
            raise ConsoleError(f"feature {feature_id!r} has no `scenarios = [ ... ]` list to add to")
        at = start + block.find("scenarios") + close.start()
        entry = f"  {{ title = {_toml_str(scenario)}, tests = [{_toml_str(test_id)}] }},\n"
        return text[:at] + entry + text[at:], "scenario added"
    raise ConsoleError(f"no feature with id {feature_id!r} in the catalog")


def t_link_test(c: Console, a: dict) -> dict:
    settings = c.call("GET", "/settings")
    repo = a.get("repo_path") or settings.get("repo_path")
    if not repo:
        raise ConsoleError("the console has no repository configured (Settings → Runner); pass repo_path")
    path = Path(repo) / "qa-features.toml"
    if not path.exists():
        raise ConsoleError(f"{path} does not exist")
    text, what = link_test(path.read_text(encoding="utf-8"), a["feature_id"], a["scenario"], a["test_id"])
    if what != "already linked":
        path.write_text(text, encoding="utf-8")
    return {"result": what, "file": str(path), "feature_id": a["feature_id"], "scenario": a["scenario"],
            "test_id": a["test_id"]}


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, **({"required": required} if required else {})}


S, INT, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
LIST = {"type": "array", "items": S}
TOOLS = {
    "qa_overview": (t_overview, "Quality at a glance: pass rate, flaky and broken tests, money at risk, coverage, "
                    "and the latest run of every branch with its new and known failures.",
                    _schema({"days": INT})),
    "list_tests": (t_list_tests, "Tests in the catalog with their health. Filter by class (stable, flaky, broken, "
                   "new), last status (passed, failed, error, skipped), suite, or a substring of the test id.",
                   _schema({"query": S, "class": S, "status": S, "suite": S, "limit": INT})),
    "test_history": (t_test_history, "Last attempts of one test: run, branch, status, message, files attached.",
                     _schema({"test_id": S, "limit": INT}, ["test_id"])),
    "tests_for_change": (t_tests_for_change, "Which test suites a change affects, with the reason for each file: "
                         "give a branch (diffed against the base branch) or a list of changed files.",
                         _schema({"branch": S, "files": LIST})),
    "coverage_gaps": (t_coverage_gaps, "Product scenarios from qa-features.toml that have no tests (gap), whose "
                      "tests fail (failing) or never ran (not_run). Write tests for these first.",
                      _schema({"feature": S, "states": LIST})),
    "run_tests": (t_run_tests, "Run tests through the QA Console and wait for the result: pytest node ids (a new "
                  "test file works too), suites or markers, optionally on a branch. Returns counts and every "
                  "failure with its message and links to screenshots, video and Playwright trace.",
                  _schema({"test_ids": LIST, "suites": LIST, "markers": LIST, "branch": S, "all": B,
                           "wait": B, "timeout_s": INT, "max_failures": INT})),
    "run_status": (t_run_status, "Status and failures of a run started earlier.",
                   _schema({"run_id": INT, "max_failures": INT}, ["run_id"])),
    "failure_details": (t_failure_details, "Everything about one failed result: full message, payroll money "
                        "discrepancy, minimal failing example with a repro snippet, attached files.",
                        _schema({"result_id": INT}, ["result_id"])),
    "link_test_to_scenario": (t_link_test, "Record in qa-features.toml that a test checks a scenario of a feature "
                              "(the scenario is created if missing), so the check counts in feature coverage.",
                              _schema({"feature_id": S, "scenario": S, "test_id": S, "repo_path": S},
                                      ["feature_id", "scenario", "test_id"])),
}

INSTRUCTIONS = """QA Console holds the history of every test run of this project.
Before saying a change is done: call tests_for_change, then run_tests on those suites and read the failures
(known flaky tests are marked in list_tests; do not chase them). To add a check for a product scenario: find it
with coverage_gaps, write a pytest (pytest-playwright for UI) test, run it with run_tests, inspect failures with
failure_details (screenshots and traces are attached), and when it is right call link_test_to_scenario."""


# ------------------------------------------------------------------ JSON-RPC over stdio
def handle(c: Console, msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:  # notification (initialized, cancelled): no answer
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "qa-console", "version": __version__},
                   "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in TOOLS.items()]})
    if method == "tools/call":
        name = params.get("name")
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        try:
            data = TOOLS[name][0](c, params.get("arguments") or {})
            return ok({"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}],
                       "structuredContent": data})
        except (ConsoleError, KeyError, ValueError) as e:
            msg_ = f"missing argument {e}" if isinstance(e, KeyError) else str(e)
            return ok({"content": [{"type": "text", "text": msg_}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def serve(url: str, token: str | None = None, stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    c = Console(url, token)
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = handle(c, msg)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


def main(argv: list[str] | None = None) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="qa-console mcp", description="MCP server for coding agents (stdio)")
    ap.add_argument("--url", default=os.environ.get("QA_CONSOLE_URL", "http://127.0.0.1:5000"))
    a = ap.parse_args(argv)
    serve(a.url, os.environ.get("QA_CONSOLE_TOKEN"))
