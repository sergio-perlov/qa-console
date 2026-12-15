"""Launch scenarios end to end through the API: a live console runs real pytest in a small git repository.

Nothing is simulated: the runner starts pytest, the plugin streams results back over HTTP to this console.
"""
from __future__ import annotations

import pytest

from .conftest import MONEY, PAYSLIP_BAD, PAYSLIP_OK, git, launch, ran, wait


def full_run(c) -> dict:
    run = launch(c)
    assert ran(run) == {**dict.fromkeys(MONEY, "passed"), PAYSLIP_OK: "passed", PAYSLIP_BAD: "failed"}
    return run


def test_full_run_fills_the_catalog_and_fails_on_a_real_failure(console):
    run = full_run(console)
    assert (run["status"], run["passed"], run["failed"], run["selection"]) == ("failed", 3, 1, "full")
    suites = {t["test_id"]: t["suite"] for t in console.get("/api/tests").get_json()}
    assert suites[PAYSLIP_BAD] == "payslip" and suites[min(MONEY)] == "money"
    detail = console.get(f"/api/results/{[x for x in run['results'] if x['test_id'] == PAYSLIP_BAD][0]['id']}")
    assert "net pay is wrong" in detail.get_json()["message"]


def test_one_test(console):
    run = launch(console, test_ids=[PAYSLIP_OK])
    assert ran(run) == {PAYSLIP_OK: "passed"}
    assert (run["status"], run["expected"], run["selection"]) == ("passed", 1, "tests")


def test_suite_runs_only_its_files(console):
    full_run(console)  # the catalog maps suites to files
    run = launch(console, suites=["money"])
    assert ran(run) == dict.fromkeys(MONEY, "passed")
    assert run["status"] == "passed" and run["selection"] == "suites"


def test_markers(console):
    run = launch(console, markers=["critical"])
    assert ran(run) == {"tests/money/test_money.py::test_rounds_half_up": "passed", PAYSLIP_OK: "passed"}


def test_retest_after_a_fix_turns_the_test_green_and_keeps_its_history(console, repo):
    full_run(console)
    (repo / "tests/payslip/fixed.flag").write_text("")
    run = launch(console, test_ids=[PAYSLIP_BAD], branch="main")
    assert ran(run) == {PAYSLIP_BAD: "passed"} and run["status"] == "passed"
    history = [h["status"] for h in console.get(f"/api/tests/history?id={PAYSLIP_BAD}").get_json()]
    assert history == ["passed", "failed"]  # newest first
    test = {t["test_id"]: t for t in console.get("/api/tests").get_json()}[PAYSLIP_BAD]
    assert test["last_status"] == "passed"


@pytest.mark.parametrize("suites, status", [(["money"], "approved"), (["payslip"], "blocked")])
def test_release_verification_gates_on_its_suites(console, suites, status):
    full_run(console)
    rel = console.post("/api/releases", json={"version": "2.5.0", "branch": "main", "gate": 95, "suites": suites})
    rid = rel.get_json()["id"]
    r = console.post(f"/api/releases/{rid}/verify", json={})
    assert r.status_code == 201
    run = wait(console, r.get_json()["id"])
    assert run["release_id"] == rid and run["selection"] == "release"
    assert set(ran(run)) == (MONEY if suites == ["money"] else {PAYSLIP_OK, PAYSLIP_BAD})
    release = {x["id"]: x for x in console.get("/api/releases").get_json()}[rid]
    assert release["status"] == status and release["last_run"]["id"] == run["id"]


def test_testing_room_plays_its_tests(console):
    room = console.post("/api/rooms", json={"name": "Payslip QA", "test_ids": [PAYSLIP_OK, PAYSLIP_BAD]})
    rid = room.get_json()["id"]
    r = console.post(f"/api/rooms/{rid}/play", json={})
    assert r.status_code == 201
    run = wait(console, r.get_json()["id"])
    assert ran(run) == {PAYSLIP_OK: "passed", PAYSLIP_BAD: "failed"} and run["room_id"] == rid


def test_push_hook_runs_the_suites_the_diff_selects_in_a_worktree(console, repo, tmp_path):
    full_run(console)
    git(repo, "checkout", "-qb", "feature/tax")
    (repo / "src/payroll/pay.py").write_text("def net(gross, tax):\n    return round(gross - tax, 2)\n")
    git(repo, "commit", "-qam", "round net pay")
    git(repo, "checkout", "-q", "main")  # the branch is not checked out: the runner needs a worktree
    console.put("/api/settings", json={"use_worktrees": True})
    r = console.post("/api/hooks/push", json={"branch": "feature/tax", "author": "maria"})
    assert r.status_code == 201, r.get_data(as_text=True)
    body = r.get_json()
    assert body["impact"]["suites"] == ["payslip"] and body["impact"]["changed_files"] == ["src/payroll/pay.py"]
    run = wait(console, body["run"]["id"])
    assert set(ran(run)) == {PAYSLIP_OK, PAYSLIP_BAD}
    assert (run["branch"], run["trigger"], run["selection"]) == ("feature/tax", "push", "impact")
    assert (tmp_path / "data" / "worktrees" / "feature_tax").is_dir()  # next to the database, not in the package


def test_push_hook_with_no_relevant_change_runs_nothing(console, repo):
    console.put("/api/settings", json={"impact_rules": [{"pattern": "*.md", "suites": []}]})
    git(repo, "checkout", "-qb", "docs/readme")
    (repo / "README.md").write_text("# product\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "docs")
    r = console.post("/api/hooks/push", json={"branch": "docs/readme"})
    assert r.get_json()["run"] is None and r.get_json()["impact"]["suites"] == []
