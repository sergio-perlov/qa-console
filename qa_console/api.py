"""JSON API. Test runners POST results here; the dashboard reads and listens on /api/stream."""
from __future__ import annotations

import json
import os
from functools import wraps

from flask import Blueprint, Response, abort, jsonify, request, send_file

from . import analytics, attachments, db, events, gitimpact, repro, runner

bp = Blueprint("api", __name__, url_prefix="/api")


def body() -> dict:
    return request.get_json(silent=True) or {}


def ingest(fn):
    """Endpoints used by CI/pytest. Guarded by QA_CONSOLE_TOKEN when it is set."""
    @wraps(fn)
    def wrapper(*a, **kw):
        token = os.environ.get("QA_CONSOLE_TOKEN")
        if token and request.headers.get("X-QA-Token") != token:
            abort(401)
        return fn(*a, **kw)
    return wrapper


@bp.errorhandler(ValueError)
@bp.errorhandler(gitimpact.GitError)
def bad_request(e):
    return jsonify(error=str(e)), 400


# ---------------------------------------------------------------- read

@bp.get("/overview")
def overview():
    return jsonify(analytics.overview(int(request.args.get("days", 14))))


@bp.get("/tests")
def tests():
    return jsonify(analytics.list_tests())


@bp.get("/tests/history")
def test_history():
    tid = request.args["id"]
    out = db.rows(
        "SELECT r.*, runs.branch, runs.author, (SELECT COUNT(*) FROM attachments a WHERE a.run_id=r.run_id"
        " AND a.test_id=r.test_id AND a.attempt=r.attempt) attachments FROM results r JOIN runs ON runs.id=r.run_id"
        " WHERE r.test_id=? ORDER BY r.id DESC LIMIT 50", (tid,))
    return jsonify(out)


@bp.get("/runs")
def runs():
    q, params = "SELECT * FROM runs", []
    if b := request.args.get("branch"):
        q += " WHERE branch=?"
        params.append(b)
    q += " ORDER BY id DESC LIMIT ?"
    params.append(int(request.args.get("limit", 50)))
    out = db.rows(q, params)
    for r in out:
        r.pop("log", None)
        r.update(analytics.run_counts(r["id"]))
    return jsonify(out)


@bp.get("/runs/<int:run_id>")
def run_detail(run_id):
    run = analytics.get_run(run_id) or abort(404)
    run["results"] = db.rows(
        "SELECT r.*, t.suite, t.area FROM results r LEFT JOIN tests t USING(test_id)"
        " WHERE run_id=? ORDER BY r.id", (run_id,))
    files = attachments.counts_of_run(run_id)
    for r in run["results"]:
        r["attachments"] = files.get((r["test_id"], r["attempt"]), 0)
    return jsonify(run)


@bp.get("/runs/<int:run_id>/log")
def run_log(run_id):
    r = db.row("SELECT log FROM runs WHERE id=?", (run_id,)) or abort(404)
    return Response(r["log"], mimetype="text/plain")


@bp.get("/quality")
def quality():
    return jsonify(analytics.quality(int(request.args.get("days", 14))))


@bp.get("/money")
def money():
    return jsonify(analytics.money_summary())


@bp.get("/savings")
def savings():
    return jsonify(analytics.impact_savings(int(request.args.get("days", 14))))


@bp.get("/results/<int:result_id>")
def result_detail(result_id):
    r = db.row("SELECT r.*, t.name, t.file, t.suite, runs.branch, runs.commit_sha FROM results r"
               " LEFT JOIN tests t USING(test_id) JOIN runs ON runs.id=r.run_id WHERE r.id=?",
               (result_id,)) or abort(404)
    r["repro"] = repro.snippet(r) if r.get("example") else None
    r["attachments"] = attachments.of_result(r["run_id"], r["test_id"], r["attempt"])
    return jsonify(r)


@bp.post("/runs/<int:run_id>/attachments")
@ingest
def post_attachment(run_id):
    """Raw file body; test_id, name and attempt in the query string (stdlib-friendly for the plugin)."""
    db.row("SELECT id FROM runs WHERE id=?", (run_id,)) or abort(404)
    test_id, name = request.args.get("test_id"), request.args.get("name")
    if not test_id or not name:
        abort(400, "test_id and name are required")
    try:
        a = attachments.save(run_id, test_id, int(request.args.get("attempt", 1)), name, request.get_data())
    except ValueError as e:
        abort(413, str(e))
    return jsonify(a), 201


@bp.get("/attachments/<int:aid>")
def get_attachment(aid):
    a = attachments.get(aid) or abort(404)
    return send_file(attachments.file_of(a), mimetype=a["mime"], download_name=a["name"],
                     as_attachment=request.args.get("download") == "1", conditional=True)


@bp.get("/active")
def active():
    return jsonify(analytics.active_runs())


@bp.get("/coverage")
def coverage():
    return jsonify(analytics.coverage_summary())


@bp.get("/features")
def features():
    return jsonify(analytics.feature_coverage(runner.config()["repo_path"]))


@bp.get("/branches")
def branches():
    cfg = runner.config()
    known = {b["branch"]: b for b in analytics.branch_status()}
    git_branches = []
    if cfg["repo_path"]:
        try:
            git_branches = gitimpact.list_branches(cfg["repo_path"])
        except gitimpact.GitError as e:
            return jsonify(branches=list(known.values()), git=[], error=str(e), base=cfg["base_branch"])
    return jsonify(branches=list(known.values()), git=git_branches, base=cfg["base_branch"])


@bp.get("/stream")
def stream():
    q = events.subscribe()
    return Response(events.stream(q), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- ingest (pytest plugin / CI)

@bp.post("/runs")
@ingest
def create_run():
    run = analytics.create_run(body())
    events.publish("run", run)
    return jsonify(run), 201


@bp.patch("/runs/<int:run_id>")
@ingest
def patch_run(run_id):
    d = body()
    for col in ("expected", "status", "commit_sha", "author"):
        if col in d:
            db.execute(f"UPDATE runs SET {col}=? WHERE id=?", (d[col], run_id))
    run = analytics.get_run(run_id) or abort(404)
    events.publish("run", run)
    return jsonify(run)


@bp.post("/runs/<int:run_id>/results")
@ingest
def post_results(run_id):
    db.row("SELECT id FROM runs WHERE id=?", (run_id,)) or abort(404)
    payload = request.get_json(silent=True)
    items = payload if isinstance(payload, list) else [payload or {}]
    saved = [analytics.ingest_result(run_id, it) for it in items]
    run = analytics.get_run(run_id)
    for s in saved:
        events.publish("result", {**s, "run": run})
    return jsonify(saved=len(saved), run=run), 201


@bp.post("/runs/<int:run_id>/finish")
@ingest
def finish(run_id):
    run = analytics.finish_run(run_id, body().get("status")) or abort(404)
    events.publish("run", run)
    return jsonify(run)


@bp.post("/runs/<int:run_id>/coverage")
@ingest
def post_coverage(run_id):
    d = body()
    run = db.row("SELECT branch FROM runs WHERE id=?", (run_id,)) or abort(404)
    items = dict(d.get("areas") or {})
    if "total" in d:
        items["total"] = d["total"]
    analytics.add_coverage(run_id, run["branch"], items)
    events.publish("coverage", analytics.coverage_summary())
    return jsonify(ok=True), 201


@bp.post("/hooks/push")
@ingest
def push_hook():
    """Call from CI on every push: diff the branch, pick suites, run them."""
    d = body()
    cfg = runner.config()
    branch = d["branch"]
    imp = gitimpact.impact(cfg["repo_path"], d.get("base") or cfg["base_branch"], branch)
    if not imp["suites"]:
        return jsonify(impact=imp, run=None)
    run = runner.launch(branch=branch, suites=imp["suites"], trigger="push", author=d.get("author"),
                        selection="full" if imp["full"] else "impact", changed_files=imp["changed_files"],
                        explain=imp["files"])
    return jsonify(impact=imp, run=run), 201


# ---------------------------------------------------------------- control (UI)

@bp.post("/runs/<int:run_id>/abort")
def abort_run(run_id):
    return jsonify(ok=runner.abort(run_id))


@bp.post("/launch")
def launch():
    d = body()
    run = runner.launch(branch=d.get("branch") or runner.config()["base_branch"], suites=d.get("suites"),
                        test_ids=d.get("test_ids"), markers=d.get("markers"), room_id=d.get("room_id"),
                        trigger=d.get("trigger") or "manual", author=d.get("author"),
                        selection=d.get("selection"), changed_files=d.get("changed_files"), explain=d.get("explain"))
    return jsonify(run), 201


@bp.post("/impact")
def impact():
    d = body()
    cfg = runner.config()
    if d.get("files") is not None:  # what-if mode: paste a file list
        return jsonify(gitimpact.select_suites(d["files"]))
    if not cfg["repo_path"]:
        raise ValueError("Repository path is not set (Settings → Runner)")
    return jsonify(gitimpact.impact(cfg["repo_path"], d.get("base") or cfg["base_branch"], d["branch"]))


@bp.post("/impact/all")
def impact_all():
    cfg = runner.config()
    if not cfg["repo_path"]:
        raise ValueError("Repository path is not set (Settings → Runner)")
    out = []
    for b in gitimpact.list_branches(cfg["repo_path"]):
        if b["branch"] == cfg["base_branch"]:
            continue
        imp = gitimpact.impact(cfg["repo_path"], cfg["base_branch"], b["branch"])
        imp.update(author=b["author"], commit=b["commit"], subject=b["subject"])
        if body().get("launch") and imp["suites"]:
            imp["run"] = runner.launch(branch=b["branch"], suites=imp["suites"], trigger="push", author=b["author"],
                                       selection="full" if imp["full"] else "impact",
                                       changed_files=imp["changed_files"], explain=imp["files"])
        out.append(imp)
    return jsonify(out)


# releases ------------------------------------------------------------

@bp.get("/releases")
def releases():
    out = db.rows("SELECT * FROM releases ORDER BY id DESC")
    for r in out:
        last = db.row("SELECT id FROM runs WHERE release_id=? ORDER BY id DESC LIMIT 1", (r["id"],))
        r["last_run"] = analytics.get_run(last["id"]) if last else None
    return jsonify(out)


@bp.post("/releases")
def create_release():
    d = body()
    if not d.get("version"):
        raise ValueError("version is required")
    rid = db.execute(
        "INSERT INTO releases(version, branch, status, target_date, gate, suites, notes, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (d["version"], d.get("branch") or "main", "planned", d.get("target_date"), float(d.get("gate") or 95),
         json.dumps(d.get("suites") or []), d.get("notes") or "", db.now()))
    events.publish("release", {"id": rid})
    return jsonify(db.row("SELECT * FROM releases WHERE id=?", (rid,))), 201


@bp.patch("/releases/<int:rid>")
def patch_release(rid):
    d = body()
    for col in ("version", "branch", "status", "target_date", "gate", "notes"):
        if col in d:
            db.execute(f"UPDATE releases SET {col}=? WHERE id=?", (d[col], rid))
    if "suites" in d:
        db.execute("UPDATE releases SET suites=? WHERE id=?", (json.dumps(d["suites"]), rid))
    events.publish("release", {"id": rid})
    return jsonify(db.row("SELECT * FROM releases WHERE id=?", (rid,)))


@bp.delete("/releases/<int:rid>")
def delete_release(rid):
    db.execute("DELETE FROM releases WHERE id=?", (rid,))
    return jsonify(ok=True)


@bp.post("/releases/<int:rid>/verify")
def verify_release(rid):
    rel = db.row("SELECT * FROM releases WHERE id=?", (rid,)) or abort(404)
    db.execute("UPDATE releases SET status='verifying' WHERE id=?", (rid,))
    run = runner.launch(branch=rel["branch"], suites=rel["suites"] or None, trigger="release", release_id=rid,
                        selection="release", room_id=body().get("room_id"))
    events.publish("release", {"id": rid})
    return jsonify(run), 201


# testing rooms -------------------------------------------------------

@bp.get("/rooms")
def rooms():
    out = db.rows("SELECT * FROM rooms ORDER BY id DESC")
    tests = {t["test_id"]: t for t in analytics.list_tests()}
    for r in out:
        rt = db.rows("SELECT test_id, ticket FROM room_tests WHERE room_id=? ORDER BY ticket, test_id", (r["id"],))
        r["tests"] = [{**tests.get(x["test_id"], {"test_id": x["test_id"], "name": x["test_id"], "class": "new",
                                                  "last_status": None, "suite": None}), "ticket": x["ticket"]}
                      for x in rt]
        last = db.row("SELECT id FROM runs WHERE room_id=? ORDER BY id DESC LIMIT 1", (r["id"],))
        r["last_run"] = analytics.get_run(last["id"]) if last else None
    return jsonify(out)


@bp.patch("/rooms/<int:rid>/tests")
def set_room_ticket(rid):
    d = body()
    for tid in d.get("test_ids") or []:
        db.execute("UPDATE room_tests SET ticket=? WHERE room_id=? AND test_id=?",
                   ((d.get("ticket") or "").strip() or None, rid, tid))
    return jsonify(ok=True)


@bp.post("/rooms")
def create_room():
    d = body()
    rid = db.execute("INSERT INTO rooms(name, description, branch, created_at) VALUES(?,?,?,?)",
                     (d.get("name") or "New room", d.get("description") or "", d.get("branch") or "main", db.now()))
    for tid in d.get("test_ids") or []:
        db.execute("INSERT OR IGNORE INTO room_tests(room_id, test_id) VALUES(?,?)", (rid, tid))
    return jsonify(id=rid), 201


@bp.patch("/rooms/<int:rid>")
def patch_room(rid):
    d = body()
    for col in ("name", "description", "branch"):
        if col in d:
            db.execute(f"UPDATE rooms SET {col}=? WHERE id=?", (d[col], rid))
    return jsonify(ok=True)


@bp.delete("/rooms/<int:rid>")
def delete_room(rid):
    db.execute("DELETE FROM rooms WHERE id=?", (rid,))
    return jsonify(ok=True)


@bp.post("/rooms/<int:rid>/tests")
def add_room_tests(rid):
    ticket = (body().get("ticket") or "").strip() or None
    for tid in body().get("test_ids") or []:
        tid = tid.strip()
        if tid:
            db.execute("INSERT INTO room_tests(room_id, test_id, ticket) VALUES(?,?,?)"
                       " ON CONFLICT(room_id, test_id) DO UPDATE SET ticket=COALESCE(excluded.ticket, ticket)",
                       (rid, tid, ticket))
    return jsonify(ok=True)


@bp.delete("/rooms/<int:rid>/tests")
def remove_room_tests(rid):
    for tid in body().get("test_ids") or []:
        db.execute("DELETE FROM room_tests WHERE room_id=? AND test_id=?", (rid, tid))
    return jsonify(ok=True)


@bp.post("/rooms/<int:rid>/play")
def play_room(rid):
    room = db.row("SELECT * FROM rooms WHERE id=?", (rid,)) or abort(404)
    ids = body().get("test_ids") or [x["test_id"] for x in db.rows(
        "SELECT test_id FROM room_tests WHERE room_id=?", (rid,))]
    if not ids:
        raise ValueError("Room has no tests")
    run = runner.launch(branch=body().get("branch") or room["branch"], test_ids=ids, trigger="room", room_id=rid)
    return jsonify(run), 201


# settings ------------------------------------------------------------

SETTING_KEYS = ("theme", "theme_locked", "repo_path", "base_branch", "python", "extra_args", "use_worktrees",
                "max_parallel", "console_url", "impact_rules", "coverage_goal", "headcount", "pay_periods", "currency")


@bp.get("/settings")
def get_settings():
    cfg = runner.config()
    cfg.update({k: db.get_setting(k) for k in ("theme", "theme_locked")})
    cfg.update(coverage_goal=db.get_setting("coverage_goal", 85), headcount=db.get_setting("headcount", 1000),
               pay_periods=db.get_setting("pay_periods", 52), currency=db.get_setting("currency", ""))
    cfg["impact_rules"] = db.get_setting("impact_rules", gitimpact.DEFAULT_RULES)
    return jsonify(cfg)


@bp.put("/settings")
def put_settings():
    for k, v in body().items():
        if k in SETTING_KEYS:
            db.set_setting(k, v)
    events.publish("settings", {"keys": list(body())})
    return get_settings()
