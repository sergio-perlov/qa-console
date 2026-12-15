"""Launching test runs: real pytest in the configured repo, or the simulator when none is set."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from . import analytics, db, events, gitimpact, simulate

ROOT = Path(__file__).resolve().parent.parent
_procs: dict[int, subprocess.Popen] = {}
_slots: threading.Semaphore | None = None


def config() -> dict:
    return {
        "repo_path": db.get_setting("repo_path", ""),
        "base_branch": db.get_setting("base_branch", "main"),
        "python": db.get_setting("python", ""),
        "extra_args": db.get_setting("extra_args", "-v -p no:cacheprovider --color=no"),
        "use_worktrees": db.get_setting("use_worktrees", True),
        "max_parallel": int(db.get_setting("max_parallel", 2)),
        # the runner lives inside a console process: its runs always report back to that console.
        # The console_url setting is the address external CI uses, and only the fallback here.
        "console_url": os.environ.get("QA_CONSOLE_SELF_URL") or db.get_setting("console_url", "http://127.0.0.1:5000"),
    }


def _sem() -> threading.Semaphore:
    global _slots
    if _slots is None:
        _slots = threading.Semaphore(config()["max_parallel"])
    return _slots


def launch(*, branch: str, suites=None, test_ids=None, markers=None, trigger="manual",
           author=None, release_id=None, room_id=None, selection=None, changed_files=None, explain=None) -> dict:
    cfg = config()
    commit = None
    if cfg["repo_path"]:
        try:
            commit = gitimpact.git(cfg["repo_path"], "rev-parse", "--short", branch).strip()
        except gitimpact.GitError:
            pass
    run = analytics.create_run({
        "branch": branch, "commit": commit, "author": author, "trigger": trigger, "status": "queued",
        "suites": suites or [], "release_id": release_id, "room_id": room_id,
        "expected": len(test_ids or []),
        "selection": selection or ("tests" if test_ids else "suites" if suites else "full"),
        "changed_files": changed_files, "explain": explain,
    })
    events.publish("run", run)
    target = _run_pytest if cfg["repo_path"] else _run_simulated
    threading.Thread(target=_guard, args=(target, run["id"], cfg, suites, test_ids, markers),
                     daemon=True).start()
    return run


def _guard(fn, run_id, cfg, suites, test_ids, markers):
    with _sem():
        try:
            fn(run_id, cfg, suites, test_ids, markers)
        except Exception as e:  # never leave a run stuck in "running"
            _log(run_id, f"\n[qa-console] runner error: {e}\n")
            events.publish("run", analytics.finish_run(run_id, "failed"))


def _run_simulated(run_id, cfg, suites, test_ids, markers):
    simulate.simulate_live_run(run_id, test_ids=test_ids)


def _log(run_id: int, text: str) -> None:
    """Append to the stored log and push the text to open consoles."""
    db.execute("UPDATE runs SET log = substr(log || ?, -40000) WHERE id=?", (text, run_id))
    events.publish("log", {"run_id": run_id, "text": text})


def _workdir(cfg: dict, branch: str) -> str:
    repo = cfg["repo_path"]
    try:
        current = gitimpact.git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    except gitimpact.GitError:
        return repo
    if not cfg["use_worktrees"] or branch == current:
        return repo
    # next to the database (the data dir): an installed package must not write into site-packages
    wt = db.attachments_dir().parent / "worktrees" / re.sub(r"[^A-Za-z0-9._-]", "_", branch)
    if wt.exists():
        gitimpact.git(str(wt), "checkout", "--detach", "--force", branch)
    else:
        wt.parent.mkdir(parents=True, exist_ok=True)
        gitimpact.git(repo, "worktree", "add", "--detach", "--force", str(wt), branch)
    return str(wt)


def _selection(suites, test_ids, markers) -> list[str]:
    if test_ids:
        return list(test_ids)
    args: list[str] = []
    if suites:
        files = sorted({r["file"] for r in db.rows(
            f"SELECT DISTINCT file FROM tests WHERE file IS NOT NULL AND suite IN ({','.join('?' * len(suites))})",
            list(suites))})
        args += files or ["-k", " or ".join(s.replace("-", "_") for s in suites)]
    if markers:
        args += ["-m", " or ".join(markers)]
    return args


def pytest_command(py: str, extra_args: str, selection: list[str], prefix: list[str] | None = None) -> list[str]:
    """pytest argv that loads the reporter exactly once.

    Where qa-console is installed, its pytest11 entry point ("qa_console") already loads the plugin, and a
    second ``-p qa_console.pytest_plugin`` aborts pytest with "Plugin already registered". Blocking the entry
    point and loading the module explicitly works both where it is installed and where only PYTHONPATH has it.
    """
    plugin = ["-p", "no:qa_console", "-p", "qa_console.pytest_plugin"]
    return [py, *(prefix or []), "-m", "pytest", *plugin, *extra_args.split(), *selection]


def _has_coverage(py: str) -> bool:
    return subprocess.run([py, "-c", "import coverage"], capture_output=True).returncode == 0


def _coverage_prefix(workdir: Path, data_file: Path) -> list[str]:
    """`coverage run` over the product code only: src/ when the repo has one, else the repo."""
    source = "src" if (Path(workdir) / "src").is_dir() else "."
    return ["-m", "coverage", "run", f"--data-file={data_file}", f"--source={source}"]


def _upload_coverage(run_id: int, run: dict, py: str, workdir: Path, data_file: Path) -> None:
    from .pytest_plugin import _coverage_payload
    if not data_file.exists():
        return
    out = data_file.with_suffix(".json")
    res = subprocess.run([py, "-m", "coverage", "json", f"--data-file={data_file}", "-o", str(out), "-q"],
                         cwd=workdir, capture_output=True, text=True)
    if res.returncode != 0 or not out.exists():
        _log(run_id, f"[coverage] report failed: {res.stderr.strip()}\n")
        return
    payload = _coverage_payload(out)
    analytics.add_coverage(run_id, run["branch"], {"total": payload["total"], **payload["areas"]})
    events.publish("coverage", analytics.coverage_summary())
    _log(run_id, f"[coverage] {payload['total']}% over {len(payload['areas'])} modules\n")
    data_file.unlink(missing_ok=True)
    out.unlink(missing_ok=True)


def _run_pytest(run_id, cfg, suites, test_ids, markers):
    run = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    workdir = _workdir(cfg, run["branch"])
    py = cfg["python"] or next((str(p) for p in [Path(cfg["repo_path"]) / ".venv/bin/python"] if p.exists()),
                               sys.executable)
    data_file = Path(tempfile.gettempdir()) / f"qa-console-cov-{run_id}.data"
    measure = _has_coverage(py)
    prefix = _coverage_prefix(workdir, data_file) if measure else None
    cmd = pytest_command(py, cfg["extra_args"], _selection(suites, test_ids, markers), prefix)
    env = {**os.environ,
           "QA_CONSOLE_URL": cfg["console_url"], "QA_RUN_ID": str(run_id), "QA_BRANCH": run["branch"],
           "PYTHONUNBUFFERED": "1",  # line by line, so the live console keeps up
           # the branch's own src/ first: an editable install would otherwise import the main checkout's code
           "PYTHONPATH": os.pathsep.join(filter(None, [str(Path(workdir) / "src") if (Path(workdir) / "src").is_dir()
                                                       else None, str(ROOT), os.environ.get("PYTHONPATH")]))}
    db.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
    events.publish("run", analytics.get_run(run_id))
    _log(run_id, f"$ {' '.join(cmd)}\n(cwd {workdir})\n")
    proc = subprocess.Popen(cmd, cwd=workdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    _procs[run_id] = proc
    for line in proc.stdout:
        _log(run_id, line)
    code = proc.wait()
    _procs.pop(run_id, None)
    _log(run_id, f"\n[exit {code}]\n")
    if measure:
        try:
            _upload_coverage(run_id, run, py, workdir, data_file)
        except Exception as e:  # coverage is a bonus; never fail the run over it
            _log(run_id, f"[coverage] skipped: {e}\n")
    current = db.row("SELECT status FROM runs WHERE id=?", (run_id,))
    if current["status"] in ("queued", "running"):  # plugin did not finish it (crash, collection error)
        counts = analytics.run_counts(run_id)
        status = "failed" if code not in (0, 5) or counts["failed"] else "passed"
        events.publish("run", analytics.finish_run(run_id, status))


def abort(run_id: int) -> bool:
    proc = _procs.get(run_id)
    if proc:
        proc.terminate()
    db.execute("UPDATE runs SET status='aborted', finished_at=? WHERE id=? AND status IN ('queued','running')",
               (db.now(), run_id))
    events.publish("run", analytics.get_run(run_id))
    return True
