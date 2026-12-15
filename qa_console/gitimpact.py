"""Change-impact analysis: `git diff base...branch` -> which test suites must run."""
from __future__ import annotations

import fnmatch
import subprocess
from pathlib import PurePosixPath

from . import db

DEFAULT_RULES = [
    # Changing shared infrastructure means a full regression.
    {"pattern": "pyproject.toml", "suites": ["*"]},
    {"pattern": "**/conftest.py", "suites": ["*"]},
    {"pattern": "docs/**", "suites": []},
    {"pattern": "*.md", "suites": []},
]


class GitError(RuntimeError):
    pass


def git(repo: str, *args: str) -> str:
    try:
        out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(str(e)) from e
    if out.returncode != 0:
        raise GitError(out.stderr.strip() or f"git {' '.join(args)} failed")
    return out.stdout


def list_branches(repo: str) -> list[dict]:
    fmt = "%(refname:short)\t%(objectname:short)\t%(authorname)\t%(committerdate:iso-strict)\t%(subject)"
    out = []
    for line in git(repo, "for-each-ref", f"--format={fmt}", "--sort=-committerdate", "refs/heads").splitlines():
        name, sha, author, date, subject = (line.split("\t") + [""] * 5)[:5]
        out.append({"branch": name, "commit": sha, "author": author, "date": date, "subject": subject})
    return out


def changed_files(repo: str, base: str, branch: str) -> list[str]:
    return [f for f in git(repo, "diff", "--name-only", f"{base}...{branch}").splitlines() if f.strip()]


def _match(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(PurePosixPath(path).name, pattern)


HISTORY_MIN_FAILS = 2       # a file "drags in" a suite after it failed together this many times...
HISTORY_MIN_RATIO = 0.3     # ...and in at least this share of the runs where the file changed


def select_suites(files: list[str], rules: list[dict] | None = None, history: dict | None = None) -> dict:
    """Map changed files to suites, with a human-readable reason for every pick.

    Order of evidence: explicit rule > module name > co-failure history > smoke safety net.
    History never removes a suite, it only adds ones the static mapping would miss.
    """
    from .analytics import cofailure_history

    rules = rules if rules is not None else db.get_setting("impact_rules", DEFAULT_RULES)
    history = history if history is not None else cofailure_history()
    known = {r["suite"]: r for r in db.rows(
        "SELECT suite, GROUP_CONCAT(DISTINCT file) files FROM tests GROUP BY suite")}
    suites: set[str] = set()
    explain = []
    full = False

    def pick(f, ss, why, kind, **args):
        suites.update(s for s in ss if s != "*")
        explain.append({"file": f, "suites": list(ss), "why": why, "kind": kind, "args": args})

    for f in files:
        rule = next((r for r in rules if _match(f, r["pattern"])), None)
        if rule is not None:
            full = full or "*" in rule["suites"]
            pick(f, rule["suites"], f"rule {rule['pattern']}", "rule" if rule["suites"] else "rule_none",
                 pattern=rule["pattern"])
            if not rule["suites"]:
                continue
        stem = PurePosixPath(f).stem.removeprefix("test_")
        by_name = sorted(s for s, info in known.items()
                         if s.replace("-", "_") == stem or stem in s.split("-")
                         or (info["files"] and f in info["files"].split(",")))
        if by_name and rule is None:
            pick(f, by_name, f"module name {stem}", "module", stem=stem)
        for suite, (fails, seen) in sorted((history.get(f) or {}).items()):
            already = set(by_name) | set(rule["suites"] if rule else [])
            if fails >= HISTORY_MIN_FAILS and fails / seen >= HISTORY_MIN_RATIO and suite not in already:
                pick(f, [suite], f"co-failed {fails}/{seen}", "history", fails=fails, seen=seen)
        if rule is None and not by_name and not any(e["file"] == f for e in explain):
            if f.endswith(".py"):
                pick(f, ["smoke"], "no mapping: smoke", "fallback")
            else:
                explain.append({"file": f, "suites": [], "why": "not code", "kind": "ignored", "args": {}})
    if full:
        suites = set(known)
    return {"suites": sorted(suites), "full": full, "files": explain,
            "total_suites": len(known)}


def impact(repo: str, base: str, branch: str) -> dict:
    files = changed_files(repo, base, branch)
    res = select_suites(files)
    res.update({"branch": branch, "base": base, "changed": len(files), "changed_files": files})
    return res
