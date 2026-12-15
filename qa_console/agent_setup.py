"""`qa-console init-agent [repo]`: connect a coding agent in that repository to the QA Console.

Writes (merging with what is there):
  .mcp.json                            the qa-console MCP server, for Claude Code and other MCP clients
  .claude/skills/qa-console/SKILL.md   how to do QA with it: what to run, how to add and keep a check
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

SKILL = """---
name: qa-console
description: >-
  Do QA through the project's QA Console - pick and run the tests a change affects, read failures with
  screenshots and Playwright traces, write a check for an uncovered product scenario and keep it in the
  feature catalog. Use before saying a change is done, when asked to test or verify a feature, and when a
  test fails.
---

# QA with the QA Console

The console (MCP server `qa-console`) knows every run of this project: which tests are flaky, which are broken,
which product scenarios have no tests, and what a failure looked like in the browser.

## Before you say a change is done
1. `tests_for_change` with the branch (or the changed files) -> the suites it affects and why.
2. `run_tests` with those suites (`branch` if it is not checked out). Wait for the result.
3. For each failure: `failure_details` -> message, money discrepancy, minimal example, screenshots, video, trace.
   - A test marked flaky in `list_tests` that also fails on the base branch is not your regression: say so.
   - Otherwise fix the code, not the test, unless the test is wrong; then run again.
4. Report pass/fail counts and the run link. Never claim green without a run.

## Add a check for a product scenario
1. `coverage_gaps` -> scenarios with no tests (`gap`), failing or never run.
2. Write a pytest test. For UI use pytest-playwright (`page` fixture), stable locators (role, label, test id),
   synthetic data only, one scenario per test. Put it where the project keeps that feature's tests.
3. `run_tests` with its node id. Screenshots, video and trace of the attempt are attached:
   read them with `failure_details` when it fails. Make it pass for the right reason; check it fails when the
   behaviour is broken (e.g. assert on the wrong value once) so it is not a test that cannot fail.
4. `link_test_to_scenario` (feature id, scenario title, test node id) so it counts in feature coverage.
5. Commit the test and qa-features.toml together.

## Rules
- The console is the source of truth for results: do not paste pass counts you did not get from `run_tests`.
- Never delete or skip a failing test to get green. Known product bugs: `xfail(strict=True)` with the reason.
- Money is Decimal, never float.
"""


def write_setup(repo: Path, url: str, command: list[str]) -> list[str]:
    done = []
    mcp_path = repo / ".mcp.json"
    cfg = json.loads(mcp_path.read_text()) if mcp_path.exists() else {}
    cfg.setdefault("mcpServers", {})["qa-console"] = {
        "command": command[0], "args": [*command[1:], "mcp", "--url", url]}
    mcp_path.write_text(json.dumps(cfg, indent=2) + "\n")
    done.append(str(mcp_path))
    skill = repo / ".claude" / "skills" / "qa-console" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(SKILL)
    done.append(str(skill))
    return done


def _command() -> list[str]:
    exe = shutil.which("qa-console")
    return [exe] if exe else [sys.executable, "-m", "qa_console"]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="qa-console init-agent",
                                 description="Connect Claude Code (or another MCP client) in a repo to the console")
    ap.add_argument("repo", nargs="?", default=".", help="the project repository (default: current directory)")
    ap.add_argument("--url", default="http://127.0.0.1:5000", help="where the console runs")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    if not repo.is_dir():
        sys.exit(f"{repo} is not a directory")
    for f in write_setup(repo, a.url, _command()):
        print("wrote", f)
    print("Restart Claude Code in that repository and approve the qa-console MCP server.")
