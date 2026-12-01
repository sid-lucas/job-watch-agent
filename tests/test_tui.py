"""The terminal app, lot 1: home numbers and offers table, read only (temporary databases, no model)."""
import asyncio
import json
import re
from datetime import date
from pathlib import Path

import pytest
from textual.widgets import Footer

from job_watch import config
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.tui import data
from job_watch.tui import app as tui_app
from job_watch.tui.app import JobWatchApp, tone
from job_watch.tui.format import when
from job_watch.tui.table import SPINNER


def _offer(key, company, score, fetched, status="new", source="career_site"):
    return {"company": company, "key": key, "link": "https://x.ch/1", "title": f"Job [{key}]", "location": "Geneva",
            "source": source, "fetched": fetched, "score": score, "status": status, "reasons": []}


@pytest.fixture
def databases(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    storage.save_offers([_offer("a", "Bank", 50, "2026-11-01T10:00:00"), _offer("b", "Bank", 40, "2026-11-02T10:00:00"),
                         _offer("c", "Watch", 30, "2026-11-28T09:30:00", source="swissdevjobs"),
                         _offer("d", "Bank", 10, "2026-11-03"), _offer("e", "Bank", 90, "2026-11-04", status="rejected")])
    store.save("Bank", "b", {}, "m", "p", 80.0, [])
    store.save("Watch", "c", {}, "m", "p", 60.0, ["German B2: missing"])


def test_offer_rows_best_match_first_then_score(databases):
    rows = data.offer_rows()
    assert [(r.title, r.match) for r in rows] == [("Job [b]", 80.0), ("Job [c]", 60.0), ("Job [a]", None)]
    assert rows[1].blocking == ["German B2: missing"] and rows[1].fetched == "2026-11-28"
    assert [r.title for r in data.offer_rows(min_score=0)][-1] == "Job [d]"


def test_home_numbers(databases):
    numbers = data.home_numbers()
    assert (numbers.total, numbers.kept, numbers.shown, numbers.rejected, numbers.matched) == (5, 4, 3, 1, 2)
    assert numbers.best.title == "Job [b]" and numbers.best.match == 80.0
    assert numbers.last_fetched == "2026-11-28T09:30"


def test_empty_databases_are_not_created(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "none.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    numbers = data.home_numbers()
    assert (numbers.total, numbers.matched, numbers.best) == (0, 0, None)
    assert not (tmp_path / "none.db").exists() and not (tmp_path / "personal").exists()


def test_the_app_shows_home_then_the_offers_tab_keyboard_only(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            home = str(app.screen.query_one("#numbers").render())
            assert "Offers in the database" in home and "80%" in home and "Job [b] @ Bank" in home
            await pilot.press("3")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert table.row_count == 3 and [str(c) for c in table.get_row_at(0)][:4] == ["80%", "40", "Bank", "Job [b]"]
            assert str(table.get_row_at(1)[0]) == "60% !"                       # blocking gap marked
            assert str(table.get_row_at(1)[5]) == "28 Nov 2026 · " + when("2026-11-28").split(" · ")[1]
            await pilot.press("1")
            await pilot.pause()
            assert app.screen.query("#numbers")
    asyncio.run(run())


def test_the_app_refuses_a_cloud_model_in_the_match_chain(databases, monkeypatch):
    from job_watch import llm
    monkeypatch.setattr(config, "MATCH_CHAIN", [("gemini", "gemini-3.1-flash-lite", True)])
    with pytest.raises(llm.CloudModelRefused):
        data.home_numbers()


@pytest.mark.parametrize("days, text", [(0, "today"), (1, "yesterday"), (3, "3 days ago"), (7, "1 week ago"),
                                        (20, "2 weeks ago"), (45, "1 month ago"), (200, "6 months ago"),
                                        (400, "1 year ago"), (800, "2 years ago")])
def test_dates_short_and_relative(days, text):
    today = date(2026, 12, 3)
    assert when(date.fromordinal(today.toordinal() - days).isoformat() + "T10:00:00", today).endswith(" · " + text)
    assert when("2026-11-30T09:30:00", today) == "30 Nov 2026 · 3 days ago"


def test_dates_missing_unreadable_or_in_the_future():
    assert when(None) == when("") == when("soon") == "-"
    assert when("2026-12-10", date(2026, 12, 3)) == "10 Dec 2026"
    assert when("2026-12-10", date(2026, 12, 3), relative_only=True) == "10 Dec 2026"


def test_relative_only_dates():
    assert when("2026-11-19T10:00", date(2026, 12, 3), relative_only=True) == "2 weeks ago"
    assert when(None, relative_only=True) == "-"


def test_no_color_is_written_in_the_app_code():
    """Colors come from the theme variables only."""
    source = Path(tui_app.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\b(red|green|yellow|blue|cyan|magenta|white|black)\b|#[0-9a-fA-F]{6}\b", source)


def test_default_theme_then_the_chosen_one_is_kept_and_colors_follow_it(databases):
    async def run(expected_theme, new_theme=None):
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            assert app.theme == expected_theme
            if new_theme:
                app.theme = new_theme
                await pilot.pause()
            await pilot.press("3")
            await pilot.pause()
            cell = app.screen.query_one("#offers").get_row_at(0)[0]           # 80%: success
            assert str(cell.style) == tone(app, "success")
    asyncio.run(run("tokyo-night", new_theme="nord"))
    assert json.loads(config.UI_SETTINGS_PATH.read_text()) == {"theme": "nord"}
    asyncio.run(run("nord"))


def test_an_unknown_or_broken_saved_theme_falls_back_to_the_default(databases):
    config.UI_SETTINGS_PATH.write_text("{broken", encoding="utf-8")
    assert tui_app.saved_theme({"tokyo-night", "nord"}) == "tokyo-night"
    config.UI_SETTINGS_PATH.write_text('{"theme": "nope"}', encoding="utf-8")
    assert tui_app.saved_theme({"tokyo-night", "nord"}) == "tokyo-night"


def _all_themes() -> list[str]:
    async def names():
        app = JobWatchApp()
        async with app.run_test():
            return sorted(app.available_themes)
    return asyncio.run(names())


@pytest.mark.parametrize("theme", _all_themes())
def test_every_theme_draws_home_and_offers_even_after_a_change(databases, theme):
    """Saved theme at launch, then another theme chosen while the offers table is shown (ansi themes:
    terminal color names, not RGB)."""
    config.UI_SETTINGS_PATH.write_text(json.dumps({"theme": theme}), encoding="utf-8")
    other = "ansi-light" if theme != "ansi-light" else "tokyo-night"

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            assert app.theme == theme and "Offers in the database" in str(app.screen.query_one("#numbers").render())
            await pilot.press("3")
            await pilot.pause()
            assert app.screen.query_one("#offers").row_count == 3
            app.theme = other
            await pilot.pause()
            app.save_screenshot(path=str(config.UI_SETTINGS_PATH.parent), filename="shot.svg")   # full draw
            await pilot.press("1")
            await pilot.pause()
            assert app.screen.query("#numbers")
    asyncio.run(run())                    # an error in the app is raised again here
    assert json.loads(config.UI_SETTINGS_PATH.read_text()) == {"theme": other}


def test_ansi_values_give_no_color_instead_of_failing(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test() as pilot:
            app.theme = "ansi-light"
            await pilot.pause()
            assert tone(app, "foreground-muted", "dim") == "dim" and tone(app, "success") == ""
            assert tone(app, "no-such-variable", "dim") == "dim"
    asyncio.run(run())


def test_a_saved_theme_that_cannot_be_drawn_falls_back_to_the_default(databases, monkeypatch):
    config.UI_SETTINGS_PATH.write_text('{"theme": "nord"}', encoding="utf-8")
    real = tui_app.tone
    monkeypatch.setattr(tui_app, "tone", lambda app, name, fallback="": "not_a_color" if app.theme == "nord"
                        else real(app, name, fallback))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            assert app.theme == "tokyo-night" and app.screen.query("#numbers")
    asyncio.run(run())


def test_text_widths_keep_the_other_columns_visible():
    assert tui_app.text_widths(200, [6, 5, 12, 26], [20, 45]) == [20, 45]           # wide: wanted widths
    company, title = tui_app.text_widths(80, [6, 5, 12, 26], [20, 45])
    assert company < 20 and title < 45 and (6 + 5 + 12 + 26) + company + title + 6 * 2 <= 80
    assert tui_app.text_widths(10, [6, 5, 12, 26], [20, 45]) == [1, 1]               # never below 1
    widths = tui_app.text_widths(70, [6, 4], [20, 45, 40])                          # three text columns
    assert sum(widths) + (2 + 3) * 2 + 10 <= 70 and all(w >= 1 for w in widths)


@pytest.mark.parametrize("width", [160, 90, 70])
def test_long_company_and_title_are_cut_and_every_column_stays_visible(databases, width, monkeypatch):
    monkeypatch.setattr(config, "TUI_COMPANY_WIDTH", 20)
    monkeypatch.setattr(config, "TUI_TITLE_WIDTH", 45)
    storage.save_offers([_offer("long", "Very Long Company Name Holding SA", 45, "2026-11-30")
                         | {"title": "Senior Security Engineer, Cloud and Platform Protection [x] (80-100%)"}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(width, 30)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            screen, table = app.screen, app.screen.query_one("#offers")
            assert [str(c.label) for c in table.columns.values()] == ["Match", "Score", "Company", "Title", "Source",
                                                                     "First seen"]
            widths = [c.width for c in table.columns.values()]
            assert sum(widths) + 2 * table.cell_padding * len(widths) <= table.available()
            assert widths[2] <= 20 and widths[3] <= 45
            assert widths[5] == max(len(str(table.get_row_at(i)[5])) for i in range(table.row_count))  # whole dates
            row = [str(c) for c in table.get_row_at(table.get_row_index("6"))]
            assert row[2].endswith("…") and len(row[2]) == widths[2] and "Very"[:widths[2] - 1] in row[2]
            assert row[3].endswith("…") and len(row[3]) == widths[3]
            if width == 160:
                assert widths[2:4] == [20, 45]
    asyncio.run(run())


@pytest.mark.parametrize("width, relative", [(160, False), (100, False), (90, True), (70, True)])
def test_first_seen_is_relative_only_in_a_narrow_terminal(databases, width, relative):
    storage.save_offers([_offer("long", "Very Long Company Name Holding SA", 45, "2026-11-30")
                         | {"title": "Senior Security Engineer, Cloud and Platform Protection [x] (80-100%)"}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(width, 30)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            seen = str(table.get_row_at(table.get_row_index("6"))[5])
            assert seen == when("2026-11-30", relative_only=relative)
            assert (" · " in seen) is not relative
    asyncio.run(run())


def test_main_py_opens_the_terminal_app():
    import main
    assert main.main is tui_app.main


def active_tab(app) -> str:
    """The mode of the tab marked active in the bar of the screen shown; exactly one is marked, in the
    accent color and underlined, the others not."""
    labels = list(app.screen.query_one(tui_app.TabBar).query(tui_app.TabLabel))
    assert [str(label.render()) for label in labels] == ["1 Home", "2 Watch", "3 Offers", "4 Generate", "5 Settings"]
    marked = [label for label in labels if label.has_class("-active")]
    assert len(marked) == 1
    for label in labels:
        assert bool(label.styles.text_style.underline) is (label in marked)
    return marked[0].mode


def test_tabs_are_always_shown_and_a_number_jumps_to_its_tab_from_anywhere(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            for key, mode in (("2", "watch"), ("5", "settings"), ("3", "offers"), ("4", "generate"), ("1", "home"),
                              ("3", "offers")):
                await pilot.press(key)
                await pilot.pause()
                assert app.current_mode == mode and active_tab(app) == mode
            assert app.focused is app.screen.query_one("#offers")                # never the tab bar
    asyncio.run(run())


def test_esc_closes_only_a_screen_opened_on_top(databases):
    from textual.screen import Screen

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            await pilot.press("escape")                                          # a tab is never closed
            await pilot.pause()
            assert app.current_mode == "offers" and app.screen.query("#offers")
            await app.push_screen(Screen(id="on-top"))                           # e.g. the offer detail
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen.query("#offers") and app.screen.id != "on-top"
    asyncio.run(run())


def test_the_offers_tab_reads_the_offers_again_when_shown(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            assert app.screen.query_one("#offers").row_count == 3
            await pilot.press("1")
            storage.save_offers([_offer("f", "Bank", 70, "2026-11-30")])         # e.g. a collection meanwhile
            await pilot.press("3")
            await pilot.pause()
            assert app.screen.query_one("#offers").row_count == 4
    asyncio.run(run())


def test_the_marked_tab_is_the_screen_shown_after_each_key_and_a_round_trip(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            assert active_tab(app) == "home"
            for key in "12345" + "3132" + "54321":
                await pilot.press(key)
                await pilot.pause()
                mode = tui_app.TABS[int(key) - 1][0]
                assert app.current_mode == mode and active_tab(app) == mode
            await pilot.click("#tab-offers")                                    # a click: the same
            await pilot.pause()
            assert app.current_mode == "offers" and active_tab(app) == "offers"
    asyncio.run(run())


@pytest.mark.parametrize("size", [(120, 30), (80, 12), (200, 60), (60, 8), (100, 45)])
def test_the_screen_never_scrolls_only_the_table_does(databases, size):
    """Header, tab bar, body and footer fit the terminal height exactly on every tab; on Offers the
    table takes the rest of the height and scrolls by itself."""
    storage.save_offers([_offer(f"x{i}", "Bank", 30 + i % 50, "2026-11-30") for i in range(80)])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            for key, (mode, _label) in enumerate(tui_app.TABS, 1):
                await pilot.press(str(key))
                await pilot.pause()
                screen = app.screen
                assert screen.max_scroll_y == 0 and screen.virtual_size.height <= size[1], mode
                footer = screen.query_one(Footer)
                assert footer.region.bottom == size[1]                           # footer on the last line
                if mode == "offers":
                    table = screen.query_one("#offers")
                    assert table.region.bottom + 1 == footer.region.y            # 1: the margin under it
                    if size[1] >= 12:
                        assert table.max_scroll_y > 0                            # 80 offers: the table scrolls
    asyncio.run(run())


# ---------- Watch: match the N best offers ----------

def _fake_match(gate=None):
    """Stands for match_with_profile: 5 log lines and a reporter line per offer, a match for the first
    offer (with a blocking gap), no ad text for the others; gate(index) may hold an offer."""
    from job_watch import report
    from job_watch.matching.compare import Matching, Score
    from job_watch.matching.run import OfferRun

    def run(offers, log, on_start, on_done, stop, on_requirements):
        runs = []
        for index, offer in enumerate(offers):
            if stop():
                break
            on_start(index, offer)
            for number in range(5):
                log(f"line {index}.{number}")
            report.say("          LLM error (all models), attempt 1/2: overloaded")
            if gate:
                gate(index)
            on_requirements(index, OfferRun(offer=offer, status="requirements_only"))
            done = OfferRun(offer=offer, status="no_text") if index else OfferRun(
                offer=offer, status="matched", match_seconds=3,
                matching=Matching(results=[], score=Score(percent=72, blocking=["German B2: missing"]), model="m"))
            runs.append(done)
            on_done(index, done)
        return runs
    return run


async def _watch(app, pilot):
    await pilot.press("2")
    await pilot.pause()
    return app.screen


def test_watch_n_starts_from_the_config_and_changes_with_plus_and_minus(databases, monkeypatch):
    monkeypatch.setattr(config, "TUI_MATCH_TOP", 2)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _watch(app, pilot)
            assert screen.top == 2 and "Match the 2 best offers (score >= 20)" in str(screen.query_one("#match-what").render())
            await pilot.press("plus", "plus", "minus")
            assert screen.top == 3
            await pilot.press(*["minus"] * 5)
            assert screen.top == 1                                               # never below 1
    asyncio.run(run())


def test_watch_match_runs_in_a_worker_with_progress_last_three_lines_and_results(databases, monkeypatch):
    from job_watch.tui import watch
    monkeypatch.setattr(watch, "match_with_profile", _fake_match())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _watch(app, pilot)
            assert screen.check_action("stop", ()) is None and screen.check_action("match", ()) is True
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            progress = screen.query_one("#match-progress")
            assert (progress.total, progress.progress) == (3, 3)
            lines = str(screen.query_one("#match-lines").render()).splitlines()
            assert lines == ["line 2.3", "line 2.4", "LLM error (all models), attempt 1/2: overloaded"]
            table = screen.query_one("#match-results")
            assert [str(c.label) for c in table.columns.values()] == ["Match", "Company", "Title", "Time", "Note"]
            assert [str(c) for c in table.get_row_at(0)] == ["72% !", "Bank", "Job [a]", "   3s", "! German B2: missing"]
            assert [str(c) for c in table.get_row_at(1)] == ["-", "Bank", "Job [b]", "   0s", "no ad text stored"]
            assert table.row_count == 3                                          # best score first, in order
            assert table.get_row_at(0)[0].style == tone(app, "error")            # blocking gap: theme error color
            assert screen.spinner is None and "current" not in table.keys
            assert str(screen.query_one("#match-now").render()) == "Done: 1 of 3 offers matched."
            assert screen.check_action("match", ()) is True and not screen.running
    asyncio.run(run())


def test_watch_keys_are_greyed_during_a_run_and_s_stops_after_the_current_offer(databases, monkeypatch):
    import threading
    import time
    from job_watch.tui import watch
    holding = threading.Event()

    def gate(index):
        holding.set()
        deadline = time.monotonic() + 5
        while not app.screen.stop_requested.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    monkeypatch.setattr(watch, "match_with_profile", _fake_match(gate))
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _watch(app, pilot)
            await pilot.press("m")
            while not holding.is_set():
                await pilot.pause(0.01)
            assert screen.running and screen.check_action("match", ()) is None
            table = screen.query_one("#match-results")
            first = [str(c) for c in table.get_row_at(0)]
            assert table.keys[0] == "current" and first[1:3] == ["Bank", "Job [a]"]      # the offer being matched
            assert first[0] in SPINNER and first[4] == "reading the requirements..."
            assert table.get_row_at(0)[0].style == tone(app, "accent")
            frames = set()
            for _ in range(5):
                await pilot.pause(0.1)
                frames.add(str(table.get_row_at(0)[0]))
            assert len(frames) > 1 and frames <= set(SPINNER)                    # it turns
            assert screen.check_action("more", ()) is None and screen.check_action("stop", ()) is True
            await pilot.press("plus")
            assert screen.top == config.TUI_MATCH_TOP                           # no change during a run
            await pilot.press("s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert screen.query_one("#match-results").keys == ["1"]              # the current offer finished
            assert screen.spinner is None
            assert str(screen.query_one("#match-now").render()) == "Stopped after 1 of 3 offers: 1 matched."
    asyncio.run(run())


def test_watch_shows_why_a_match_cannot_run(databases, monkeypatch):
    from job_watch.tui import watch

    def refused(offers, **callbacks):
        raise llm_refused("MATCH_CHAIN must only hold local models")
    from job_watch.llm import CloudModelRefused as llm_refused
    monkeypatch.setattr(watch, "match_with_profile", refused)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _watch(app, pilot)
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#match-now").render()).startswith("Stopped: CloudModelRefused: MATCH_CHAIN")
            assert not screen.running
    asyncio.run(run())


def test_watch_match_through_the_real_run_with_fake_models(monkeypatch, tmp_path):
    """The whole path: top offers, requirements (fake cloud), comparison (fake local), stored match."""
    from job_watch import llm
    from tests.test_matching_compare import Clients
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    storage.save_offers([_offer("a", "Bank", 90, "2026-11-30") | {"description": "Strong Python skills."}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _watch(app, pilot)
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            row = [str(c) for c in screen.query_one("#match-results").get_row_at(0)]
            assert row[:3] == ["100%", "Bank", "Job [a]"] and row[4] == ""
            await pilot.press("m")                                               # again: the stored answers
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#match-results").get_row_at(0)[4]) == "stored"
    asyncio.run(run())
    assert store.scores() == {("Bank", "a"): (100.0, [])}
