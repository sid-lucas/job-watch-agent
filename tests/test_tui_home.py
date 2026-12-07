"""The Home tab: To do (only the lines that are not zero, each with the tab that does it), the company lists
and their last readings, the Gemini quota of today, the offers by status (Hidden for "dismissed")."""
import asyncio
from datetime import datetime, timezone

from job_watch import config, quota
from job_watch.offers import storage
from job_watch.offers.career_sites import ListsState, lists_state
from job_watch.offers.listed import connect as connect_listed, save_reading
from job_watch.registry.store import load_registry
from job_watch.tui import data
from job_watch.tui.app import JobWatchApp
from job_watch.tui.data import HomeNumbers
from job_watch.tui.home import TODO_WIDTH, home_text, todo_lines

NUMBERS = dict(total=10, kept=6, shown=5, rejected=4, matched=3)


def test_to_do_says_only_what_is_not_zero_the_most_urgent_first():
    numbers = HomeNumbers(**NUMBERS, new_apply=2, redo=1, waiting=0)
    assert todo_lines(numbers, ticked=1) == [
        ("●", "2 new Apply offers, not opened yet", "[2] Offers"),
        ("↻", "1 match to redo: requirements or profile changed", "[4] Match, [R]"),
        ("✓", "1 offer ticked for Generate", "[5] Generate")]
    assert todo_lines(HomeNumbers(**NUMBERS, waiting=14), ticked=0) == [
        ("…", "14 offers waiting to be matched", "[4] Match, [r]")]
    assert todo_lines(HomeNumbers(**NUMBERS), ticked=0) == []


def test_home_reads_its_numbers_locally(databases):
    """b Apply (new), c Check, a not matched and without ad text; Bank and Watch to collect, Gone blocked."""
    numbers = data.home_numbers()
    assert (numbers.new_apply, numbers.redo, numbers.waiting) == (1, 0, 0)
    assert numbers.lists == ListsState(lists=2, recent=0, incomplete=2, blocked=1)


def test_the_company_lists_by_their_last_reading_with_no_database_created(databases, monkeypatch, tmp_path):
    registry = load_registry()
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "none.db")
    assert lists_state(registry) == ListsState(lists=2, incomplete=2, blocked=1) and not config.DB_PATH.exists()
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    now = datetime.now(timezone.utc).isoformat()
    conn = connect_listed()
    with conn:
        save_reading(conn, "Bank", now, "finish: last_page_reached", None, 3, 0)            # complete, now
        save_reading(conn, "Watch", now, "max_steps", None, 3, 0)                           # stopped before the end
    conn.close()
    assert lists_state(registry) == ListsState(lists=2, recent=1, incomplete=1, blocked=1)
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)                                     # every list read each time
    assert lists_state(registry).recent == 0


def test_the_home_screen_says_to_do_then_where_things_stand(databases, monkeypatch):
    quota.record("gemini-3.5-flash-lite")
    quota.record("gemini-3.5-flash-lite")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            lines = str(app.screen.query_one("#numbers").render()).splitlines()
            assert lines[:3] == ["To do", "  ● " + "1 new Apply offer, not opened yet".ljust(TODO_WIDTH) + " [2] Offers", ""]
            assert lines[4] == "Company lists     0 of 2 read completely less than 20 h ago · 2 left   [3] Collect, [r]"
            assert lines[5] == " " * 18 + "2 not read completely at their last reading · 1 blocked"
            assert lines[6] == f"Gemini today      3.5-lite 2/500 · resets in {quota.hours_to_reset()} h"
            assert lines[7] == "Offers            5 stored · 4 kept · 3 with score >= 20 · 1 rejected by the criteria"
            assert "By status         3 new · 0 seen · 0 hidden · 0 closed" in lines
            await pilot.press("2", "space", "1")                                 # one offer ticked
            await pilot.pause()
            assert "  ✓ 1 offer ticked for Generate" in str(app.screen.query_one("#numbers").render())
    asyncio.run(run())


def test_nothing_to_do_and_no_gemini_request_yet(databases):
    class App:
        theme_variables: dict = {}
        selection: set = set()
        setup = None
    text = str(home_text(App(), HomeNumbers(**NUMBERS)))
    assert "  Nothing to do: every offer shown is matched and looked at." in text
    assert f"Gemini today      no request yet · resets in {quota.hours_to_reset()} h" in text


def test_kept_offers_count_with_no_database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "none.db")
    assert storage.summary()["total"] == 0 and not config.DB_PATH.exists()
