"""UI end to end: a real browser clicks the console's launch controls; the console runs real pytest.

    pip install -e ".[dev,e2e]" && playwright install chromium
    pytest -m e2e                            # add --browser-channel chrome to use an installed Chrome

Each test starts from the UI control a person would use, then checks what the console shows afterwards.
"""
from __future__ import annotations

import re

import pytest

from ..conftest import MONEY, PAYSLIP_BAD, PAYSLIP_OK, launch, ran, wait

pytest.importorskip("pytest_playwright")
expect = pytest.importorskip("playwright.sync_api").expect

pytestmark = pytest.mark.e2e


@pytest.fixture()
def ui(live, page):
    """(page, console client, base url) with the catalog filled by one full run and the UI in English."""
    c, url = live
    launch(c)  # fills the catalog: suites, markers, the failing test
    page.set_default_timeout(15_000)

    def go(path: str):
        page.goto(f"{url}/?lang=en#/{path}")
        expect(page.locator("#page h1")).to_be_visible()

    return page, c, go


def drawer_run_id(page) -> int:
    head = page.locator("#drawer-body h2").first
    expect(head).to_contain_text(re.compile(r"#\d+"))
    return int(re.search(r"#(\d+)", head.inner_text())[1])


def started(page, c, matches) -> dict:
    """The run a click started: the browser's request may land a moment after the click returns."""
    for _ in range(100):
        runs = [r for r in c.get("/api/runs?limit=5").get_json() if matches(r)]
        if runs:
            return runs[0]
        page.wait_for_timeout(100)
    raise AssertionError("the click did not start a run")


def open_run(page, go, run_id: int):
    go(f"runs?run={run_id}")
    expect(page.locator("#drawer-body h2")).to_contain_text(f"#{run_id}")


def test_run_one_test_from_the_tests_page(ui):
    page, c, go = ui
    go("tests")
    expect(page.locator("#t-num")).to_have_text("4")
    page.locator(f'[data-play="{PAYSLIP_OK}"]').click()
    run = wait(c, drawer_run_id(page))
    assert ran(run) == {PAYSLIP_OK: "passed"}
    open_run(page, go, run["id"])
    expect(page.locator("#drawer-body h2 .pill")).to_have_text(re.compile("passed", re.I))
    expect(page.locator("#drawer-body tbody tr")).to_have_count(1)


def test_run_a_suite_from_the_runs_page(ui):
    page, c, go = ui
    go("runs")
    page.locator('#l-suites .chip[data-v="money"]').click()
    page.locator("#l-go").click()
    run = wait(c, drawer_run_id(page))
    assert ran(run) == dict.fromkeys(MONEY, "passed")
    open_run(page, go, run["id"])
    expect(page.locator("#drawer-body tbody tr")).to_have_count(2)


def test_retest_a_failure_from_its_failure_page(ui, repo):
    page, c, go = ui
    failed = c.get("/api/runs?limit=1").get_json()[0]
    open_run(page, go, failed["id"])
    page.locator("#drawer-body [data-result]").first.click()
    expect(page.locator("#drawer-body")).to_contain_text("net pay is wrong")
    (repo / "tests/payslip/fixed.flag").write_text("")  # the fix lands
    page.locator("#drawer-body [data-rerun]").click()
    run = wait(c, drawer_run_id(page))
    assert ran(run) == {PAYSLIP_BAD: "passed"}
    go("tests")
    page.locator(f'#t-body [data-test="{PAYSLIP_BAD}"]').first.click()
    expect(page.locator("#drawer-body tbody tr").first).to_contain_text("passed")
    expect(page.locator("#drawer-body tbody tr").nth(1)).to_contain_text("failed")


@pytest.mark.parametrize("suites, verdict", [(["money"], "approved"), (["payslip"], "blocked")])
def test_verify_a_release_from_the_releases_page(ui, suites, verdict):
    page, c, go = ui
    rid = c.post("/api/releases", json={"version": "3.0.0", "gate": 95, "suites": suites}).get_json()["id"]
    go("releases")
    page.locator("[data-verify]").first.click()
    wait(c, started(page, c, lambda r: r.get("release_id") == rid)["id"])
    go("releases")
    expect(page.locator("#page")).to_contain_text(re.compile(verdict, re.I))


def test_play_a_testing_room(ui):
    page, c, go = ui
    rid = c.post("/api/rooms", json={"name": "Payslip QA", "test_ids": [PAYSLIP_OK, PAYSLIP_BAD]}).get_json()["id"]
    go("rooms")
    page.locator("[data-play-all]").first.click()
    run = wait(c, started(page, c, lambda r: r.get("room_id") == rid)["id"])
    assert ran(run) == {PAYSLIP_OK: "passed", PAYSLIP_BAD: "failed"}
