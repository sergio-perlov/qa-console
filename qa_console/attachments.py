"""Files a test leaves behind (Playwright screenshots, videos, traces, logs), stored on disk next to the database."""
from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path

from . import db

MAX_MB = float(os.environ.get("QA_CONSOLE_MAX_ATTACH_MB", 100))
_KINDS = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp"},
    "video": {".webm", ".mp4"},
    "text": {".txt", ".log", ".json", ".har", ".html", ".xml"},
}


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext == ".zip" and "trace" in name.lower():
        return "trace"
    return next((k for k, exts in _KINDS.items() if ext in exts), "file")


def safe_name(name: str) -> str:
    """Base name only, no path tricks, bounded length."""
    base = re.sub(r"[^\w.\-]+", "_", Path(name.replace("\\", "/")).name).strip("._") or "file"
    return base[-120:]


def _mime(name: str) -> str:
    guessed = mimetypes.guess_type(name)[0]
    if kind_of(name) == "text" and (not guessed or not guessed.startswith(("text/", "application/json"))):
        return "text/plain"  # .log, .har: show in the browser instead of downloading blindly
    return guessed or "application/octet-stream"


def save(run_id: int, test_id: str, attempt: int, name: str, data: bytes) -> dict:
    if len(data) > MAX_MB * 1024 * 1024:
        raise ValueError(f"attachment is larger than {MAX_MB:g} MB")
    name = safe_name(name)
    aid = db.execute("INSERT INTO attachments(run_id, test_id, attempt, name, kind, mime, size, path, ts)"
                     " VALUES(?,?,?,?,?,?,?,?,?)",
                     (run_id, test_id, attempt, name, kind_of(name),
                      _mime(name), len(data), "", db.now()))
    rel = f"{run_id}/{aid}-{name}"
    dest = db.attachments_dir() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    db.execute("UPDATE attachments SET path=? WHERE id=?", (rel, aid))
    return get(aid)


def get(aid: int) -> dict | None:
    return db.row("SELECT * FROM attachments WHERE id=?", (aid,))


def file_of(a: dict) -> Path:
    path = (db.attachments_dir() / a["path"]).resolve()
    if db.attachments_dir().resolve() not in path.parents:
        raise ValueError("attachment path escapes the attachments dir")
    return path


def of_result(run_id: int, test_id: str, attempt: int) -> list[dict]:
    return db.rows("SELECT id, name, kind, mime, size FROM attachments WHERE run_id=? AND test_id=? AND attempt=?"
                   " ORDER BY id", (run_id, test_id, attempt))


def counts_of_run(run_id: int) -> dict[tuple[str, int], int]:
    return {(r["test_id"], r["attempt"]): r["n"] for r in db.rows(
        "SELECT test_id, attempt, COUNT(*) n FROM attachments WHERE run_id=? GROUP BY test_id, attempt", (run_id,))}
