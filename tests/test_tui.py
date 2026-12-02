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
from job_watch.tui import data as tui_data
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
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 10_000)                 # the table alone (see preview tests)
    from job_watch import quota
    quota.forget_current()
    config.REGISTRY_PATH.write_text(json.dumps({                                   # 2 career sites to collect
        "Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs", "aliases": ["Banque de Genève"]},
        "Gone": {"status": "blocked", "jobs_url": "https://gone.example/jobs"},
        "Watch": {"status": "ok", "jobs_url": "https://watch.example/jobs"}}))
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


def test_too_few_requirements_after_the_offers_matched_well_and_never_the_best_match(databases, monkeypatch):
    monkeypatch.setattr(data, "must_count", lambda offer: 1 if offer["key"] == "b" else 5)
    rows = data.offer_rows()
    assert [(r.title, r.musts) for r in rows] == [("Job [c]", 5), ("Job [b]", 1), ("Job [a]", None)]
    assert data.home_numbers().best.title == "Job [c]"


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
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert table.row_count == 3 and [str(c).strip() for c in table.get_row_at(0)][:5] == ["●", "80%", "40", "Bank", "Job [b]"]
            assert str(table.get_row_at(1)[1]) == "60% !"                       # blocking gap marked
            assert str(table.get_row_at(1)[7]) == "28 Nov 2026 · " + when("2026-11-28").split(" · ")[1]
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
            await pilot.press("2")
            await pilot.pause()
            cell = app.screen.query_one("#offers").get_row_at(0)[1]           # 80%: success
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
            await pilot.press("2")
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
            await pilot.press("2")
            await pilot.pause()
            screen, table = app.screen, app.screen.query_one("#offers")
            assert [str(c.label) for c in table.columns.values()] == [" ", "Match", "Score", "Company", "Title", "Docs", "Source",
                                                                     "First seen"]
            widths = [c.width for c in table.columns.values()]
            assert sum(widths) + 2 * table.cell_padding * len(widths) <= table.available()
            assert widths[3] <= 20 and widths[4] <= 45
            assert widths[7] == max(len(str(table.get_row_at(i)[7])) for i in range(table.row_count))  # whole dates
            row = [str(c) for c in table.get_row_at(table.get_row_index("6"))]
            assert row[3].endswith("…") and len(row[3]) == widths[3] and "Very"[:widths[3] - 1] in row[3]
            assert row[4].endswith("…") and len(row[4]) == widths[4]
            if width == 160:
                assert widths[3:5] == [20, 45]
    asyncio.run(run())


@pytest.mark.parametrize("width, relative", [(160, False), (120, False), (90, True), (70, True)])
def test_first_seen_is_relative_only_in_a_narrow_terminal(databases, width, relative):
    storage.save_offers([_offer("long", "Very Long Company Name Holding SA", 45, "2026-11-30")
                         | {"title": "Senior Security Engineer, Cloud and Platform Protection [x] (80-100%)"}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(width, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            seen = str(table.get_row_at(table.get_row_index("6"))[7])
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
    assert [str(label.render()) for label in labels] == ["[1] Home", "[2] Offers", "[3] Collect", "[4] Match", "[5] Generate"]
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
            for key, mode in (("3", "collect"), ("5", "generate"), ("2", "offers"), ("4", "match"), ("1", "home"),
                              ("2", "offers")):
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
            await pilot.press("2")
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
            await pilot.press("2")
            await pilot.pause()
            assert app.screen.query_one("#offers").row_count == 3
            await pilot.press("1")
            storage.save_offers([_offer("f", "Bank", 70, "2026-11-30")])         # e.g. a collection meanwhile
            await pilot.press("2")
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
                    bar = screen.query_one("#task-bar")
                    assert table.region.bottom == bar.region.y                   # the task bar under it
                    assert bar.region.bottom == footer.region.y                  # the task bar, then the footer
                    if size[1] >= 12:
                        assert table.max_scroll_y > 0                            # 80 offers: the table scrolls
    asyncio.run(run())


# ---------- Match: the N best offers ----------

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


async def _match(app, pilot):
    await pilot.press("4")
    await pilot.pause()
    return app.screen


async def _collect(app, pilot):
    await pilot.press("3")
    await pilot.pause()
    return app.screen


@pytest.fixture
def three_waiting(monkeypatch):
    """Match sees the 3 shown offers as waiting (the fake match below does not read their ad text)."""
    from job_watch.tui import runs
    monkeypatch.setattr(runs, "waiting_offers", lambda: (storage.kept_offers(min_score=config.MIN_SCORE)[:3], 0))


def test_match_counts_the_offers_waiting_and_greys_m_when_all_are_matched(databases, monkeypatch):
    """Shown: a (50, no ad text), b and c (matched); f (60, with ad text) is added: 1 waiting."""
    storage.save_offers([_offer("f", "Bank", 60, "2026-11-30") | {"description": "Strong Python skills."}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _match(app, pilot)
            what = str(screen.query_one("#run-what").render())
            assert what.splitlines() == [
                "1 offer waiting to be matched (score >= 20); 1 without ad text cannot be matched",
                "[m] Match them, best score first, against your profile (local models only)"]
            assert screen.check_action("match", ()) is True and not screen.query_one("#run-blocked").display
            assert [o["key"] for o in screen.waiting] == ["f"]
            store.save("Bank", "f", {}, "m", "p", 75.0, [])                      # matched meanwhile
            await pilot.press("1", "4")                                          # read again when shown
            await pilot.pause()
            assert str(screen.query_one("#run-what").render()).startswith("0 offers waiting to be matched")
            blocked = screen.query_one("#run-blocked")
            assert screen.check_action("match", ()) is None and blocked.display
            assert str(blocked.render()) == "All offers with score >= 20 are matched."
            assert tone(app, "success").lower() in str(blocked.render().spans[0].style).lower()
            await pilot.press("m")
            await pilot.pause()
            assert not screen.running and [n.message for n in app._notifications] == [
                "All offers with score >= 20 are matched."]
    asyncio.run(run())


def test_match_match_runs_in_a_worker_with_progress_last_three_lines_and_results(databases, three_waiting, monkeypatch):
    from job_watch.tui import runs
    monkeypatch.setattr(runs, "match_with_profile", _fake_match())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            assert screen.check_action("stop", ()) is None and screen.check_action("match", ()) is True
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            progress = screen.query_one("#run-progress")
            assert (progress.total, progress.progress) == (3, 3)
            lines = str(screen.query_one("#run-lines").render()).splitlines()
            assert lines == ["line 2.3", "line 2.4", "LLM error (all models), attempt 1/2: overloaded"]
            table = screen.query_one("#run-results")
            assert [str(c.label) for c in table.columns.values()] == ["Match", "Company", "Title", "Time", "Note"]
            assert [str(c) for c in table.get_row_at(0)] == ["72% !", "Bank", "Job [a]", "   3s", "! German B2: missing"]
            assert [str(c) for c in table.get_row_at(1)] == ["-", "Bank", "Job [b]", "   0s", "no ad text stored"]
            assert table.row_count == 3                                          # best score first, in order
            assert table.get_row_at(0)[0].style == tone(app, "error")            # blocking gap: theme error color
            assert screen.spinner is None and "current" not in table.keys
            assert str(screen.query_one("#run-now").render()) == "Done: 1 of 3 offers matched."
            assert screen.check_action("match", ()) is True and not screen.running
    asyncio.run(run())


def test_match_keys_are_greyed_during_a_run_and_s_stops_after_the_current_offer(databases, three_waiting, monkeypatch):
    import threading
    import time
    from job_watch.tui import runs
    holding = threading.Event()

    def gate(index):
        holding.set()
        deadline = time.monotonic() + 5
        while not app.screen.stop_requested.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    monkeypatch.setattr(runs, "match_with_profile", _fake_match(gate))
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("m")
            while not holding.is_set():
                await pilot.pause(0.01)
            assert screen.running and screen.check_action("match", ()) is None
            table = screen.query_one("#run-results")
            first = [str(c) for c in table.get_row_at(0)]
            assert table.keys[0] == "current" and first[1:3] == ["Bank", "Job [a]"]      # the offer being matched
            assert first[0] in SPINNER and first[4] == "reading the requirements..."
            assert table.get_row_at(0)[0].style == tone(app, "accent")
            frames = set()
            for _ in range(5):
                await pilot.pause(0.1)
                frames.add(str(table.get_row_at(0)[0]))
            assert len(frames) > 1 and frames <= set(SPINNER)                    # it turns
            assert screen.check_action("stop", ()) is True
            await pilot.press("s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert screen.query_one("#run-results").keys == ["1"]              # the current offer finished
            assert screen.spinner is None
            assert str(screen.query_one("#run-now").render()) == "Stopped after 1 of 3 offers: 1 matched."
    asyncio.run(run())


def test_match_shows_why_a_match_cannot_run(databases, three_waiting, monkeypatch):
    from job_watch.tui import runs

    def refused(offers, **callbacks):
        raise llm_refused("MATCH_CHAIN must only hold local models")
    from job_watch.llm import CloudModelRefused as llm_refused
    monkeypatch.setattr(runs, "match_with_profile", refused)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#run-now").render()).startswith("Stopped: CloudModelRefused: MATCH_CHAIN")
            assert not screen.running
    asyncio.run(run())


def test_match_match_through_the_real_run_with_fake_models(monkeypatch, tmp_path):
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
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)        # 1 must requirement: a percent shown
    storage.save_offers([_offer("a", "Bank", 90, "2026-11-30") | {"description": "Strong Python skills."}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            row = [str(c) for c in screen.query_one("#run-results").get_row_at(0)]
            assert row[:3] == ["100%", "Bank", "Job [a]"] and row[4] == ""
            assert str(screen.query_one("#run-what").render()).startswith("0 offers waiting")    # read again
            assert screen.check_action("match", ()) is None                      # nothing left to match
    asyncio.run(run())
    assert store.scores() == {("Bank", "a"): (100.0, [])}


# ---------- Collect ----------

def _fake_graph(gate=None):
    """Stands for build_graph(): an RSS feed, two companies (the second fails), the criteria and the
    save, with reporter lines; the companies left are skipped when stop() says so, the rest still runs."""
    from types import SimpleNamespace
    from job_watch import report
    seen = {}

    def invoke(state):
        seen.update(state)
        on_step = state["on_step"]
        if "rss" in state["sources"]:
            on_step("rss:jobs", "RSS jobs", "running", "reading the feed...")
            on_step("rss:jobs", "RSS jobs", "done", "10 offers",
                    {"listed": 10, "known": 10, "filtered": {}, "deferred": 0, "to_store": 0})
        for company, fails in (("Bank", False), ("Watch", True)):
            if "career_sites" not in state["sources"] or state["stop"]():
                break
            on_step(f"site:{company}", company, "running", "reading the job list...")
            report.say(f"  [1/2] {company}: https://x.ch")
            if gate:
                gate(company)
            if fails:
                on_step(f"site:{company}", company, "failed", "RuntimeError: no job list")
            else:
                on_step(f"site:{company}", company, "done", "13 listed, 13 new, 2 kept, 2 detailed",
                        {"listed": 13, "known": 0, "filtered": {"domain": 11, "criteria": 0}, "deferred": 0,
                         "to_store": 2})
        for key, label in (("score", "Criteria"), ("save", "Save")):
            on_step(key, label, "running", "")
            on_step(key, label, "done", "")
        known = [{"company": "Old", "key": f"k{i}", "source": "jobs", "status": "new"} for i in range(10)]
        return {"new_offers": [("Bank", "a"), ("Bank", "b")],
                "offers": [{"company": "Bank", "key": "a", "source": "career_site", "status": "new"},
                           {"company": "Bank", "key": "b", "source": "career_site", "status": "rejected"}, *known]}
    return SimpleNamespace(invoke=invoke), seen


def test_collect_sources_are_checkboxes_and_c_is_greyed_with_nothing_ticked(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            rss, sites = screen.query_one("#source-rss"), screen.query_one("#source-sites")
            assert rss.value and sites.value and str(rss.label) == "RSS [r]" and str(sites.label) == "Career sites [w]:"
            assert str(screen.query_one("#companies-count").render()) == \
                "2 of 2 companies [o]"                                               # "ok" companies only
            assert screen.ticked_sources() == ["rss", "career_sites"] and screen.check_action("collect", ()) is True
            await pilot.press("r")
            assert not rss.value and screen.ticked_sources() == ["career_sites"]
            await pilot.press("w")
            await pilot.pause()
            blocked = screen.query_one("#run-blocked")
            assert screen.check_action("collect", ()) is None and blocked.display
            assert str(blocked.render()) == "Nothing to collect: tick RSS or Career sites."
            assert screen.check_action("rss", ()) is True                       # the settings stay usable
            await pilot.press("c")
            await pilot.pause()
            assert not screen.running and [n.message for n in app._notifications] == [
                "Nothing to collect: tick RSS or Career sites."]
            rss.focus()
            await pilot.press("space")                                           # a checkbox with the keyboard
            assert rss.value and screen.check_action("collect", ()) is True
    asyncio.run(run())


def test_collect_companies_are_ticked_in_a_list_on_top_of_the_tab(databases):
    from job_watch.tui.companies import CompaniesScreen

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("o")
            await pilot.pause()
            assert isinstance(app.screen, CompaniesScreen)
            companies = app.screen.query_one("#companies")
            assert [str(companies.get_option_at_index(i).prompt) for i in range(companies.option_count)] == \
                ["Bank", "Watch"] and set(companies.selected) == {"Bank", "Watch"}  # all ticked by default
            await pilot.press("down", "space")                                   # the list, untick Bank
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is screen and screen.unticked == {"Bank"} and screen.ticked_companies() == ["Watch"]
            assert str(screen.query_one("#companies-count").render()) == "1 of 2 companies [o]"
            await pilot.press("o")
            await pilot.pause()
            assert set(app.screen.query_one("#companies").selected) == {"Watch"}     # kept in memory
            await pilot.press("ctrl+n", "escape")                                # untick all
            await pilot.pause()
            assert screen.ticked_companies() == [] and screen.ticked_sources() == ["rss"]
            await pilot.press("r")
            await pilot.pause()
            assert str(screen.query_one("#run-blocked").render()) == \
                "Nothing to collect: no company ticked (o to choose them)."
            await pilot.press("o", "ctrl+a", "escape")                           # tick all again
            await pilot.pause()
            assert screen.ticked_companies() == ["Bank", "Watch"] and screen.check_action("collect", ()) is True
    asyncio.run(run())


def test_collect_reads_only_the_ticked_sources_and_companies(databases, monkeypatch):
    from job_watch.tui import runs
    graph, seen = _fake_graph()
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    planned = []
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: planned.append(companies) or 4)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            screen.unticked = {"Bank"}
            await pilot.press("r", "c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert seen["sources"] == ["career_sites"] and seen["companies"] == ["Watch"]
            assert planned == [["Watch"]]
            assert screen.query_one("#source-rss").disabled is False                 # usable again after the task
    asyncio.run(run())


def test_collect_collect_shows_each_step_with_the_indicator_and_writes_the_journal(databases, monkeypatch):
    from job_watch import report
    from job_watch.tui import runs
    graph, seen = _fake_graph()
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 5)
    monkeypatch.setattr(config, "LOG_DIR", config.DB_PATH.parent / "logs")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = screen.query_one("#run-results")
            assert [str(c.label) for c in table.columns.values()] == ["State", "Source", "Time", "Note"]
            rows = [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]
            assert [(r[0], r[1], r[3]) for r in rows] == [
                ("✓", "RSS jobs", "10 listed, 0 new stored: 0 scored, 0 rejected (10 already known)"),
                ("✓", "Bank", "13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)"),
                ("✗", "Watch", "RuntimeError: no job list")]                        # the sources only
            assert table.get_row_at(0)[0].style == tone(app, "success")
            assert table.get_row_at(2)[0].style == tone(app, "error")
            progress = screen.query_one("#run-progress")
            assert (progress.total, progress.progress) == (5, 5)
            assert str(screen.query_one("#run-now").render()) == "Done."
            assert str(screen.query_one("#run-summary").render()) == \
                "Done: 23 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (10 already known)"
            assert "[1/2] Watch: https://x.ch" in str(screen.query_one("#run-lines").render())
            assert screen.spinner is None and not screen.running
    asyncio.run(run())
    assert seen["sources"] == ["rss", "career_sites"]
    journal = report.log_path().read_text(encoding="utf-8")
    assert "run: terminal app, collect --sources rss,career_sites" in journal and "[1/2] Bank" in journal
    assert not report.LOGGER.handlers                                            # closed at the end


def test_collect_collect_stop_finishes_the_current_company_then_saves(databases, monkeypatch):
    import threading
    import time
    from job_watch.tui import runs
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    graph, seen = _fake_graph(gate)
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 4)
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("r")                                               # career sites only
            await pilot.press("c")
            while not holding.is_set():
                await pilot.pause(0.01)
            table = screen.query_one("#run-results")
            assert table.keys[0] == "current" and str(table.get_row_at(0)[1]) == "Bank"
            assert str(table.get_row_at(0)[0]) in SPINNER and str(table.get_row_at(0)[3]) == "reading the job list..."
            for key in ("collect", "rss", "sites", "companies"):
                assert screen.check_action(key, ()) is None                     # one run at a time
            assert screen.query_one("#source-rss").disabled                     # no change of the sources
            await pilot.press("s")
            assert str(screen.query_one("#run-now").render()) == "Stopping after the current company..."
            assert screen.check_action("stop", ()) is None                     # asked once
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [str(table.get_row_at(i)[1]) for i in range(table.row_count)] == ["Bank"]
            assert str(screen.query_one("#run-now").render()) == \
                "Stopped after the current company: the companies left wait for the next run."
            assert str(screen.query_one("#run-summary").render()) == \
                "Stopped: 13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)"
    asyncio.run(run())
    assert seen["sources"] == ["career_sites"]


def test_collect_collect_through_the_real_graph_without_network(databases, monkeypatch):
    """The real graph and nodes, RSS only, feeds read as empty: the steps reach the table."""
    from types import SimpleNamespace
    from job_watch.offers import nodes
    monkeypatch.setattr(nodes.feedparser, "parse", lambda url: SimpleNamespace(entries=[]))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("w")                                               # RSS only
            await pilot.press("c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = screen.query_one("#run-results")
            labels = [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            feeds = [f"RSS {feed.name}" for feed in config.SETTINGS.rss_feeds]
            assert labels == feeds
            assert str(screen.query_one("#run-summary").render()) == \
                "Done: 0 listed, 0 new stored: 0 scored, 0 rejected (0 already known)"
            progress = screen.query_one("#run-progress")
            assert progress.progress == progress.total == len(feeds) + 4         # links and ad texts
    asyncio.run(run())


def test_the_palette_is_shown_as_settings_at_the_right_of_the_footer(databases):
    from textual.widgets._footer import FooterKey

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            for key in "12345":
                await pilot.press(key)
                await pilot.pause()
                palette = [k for k in app.screen.query(FooterKey) if k.has_class("-command-palette")]
                assert [k.description for k in palette] == ["Settings"]
            await pilot.press("ctrl+p")                                          # the palette opens
            await pilot.pause()
            from textual.command import CommandPalette
            assert isinstance(app.screen, CommandPalette)
    asyncio.run(run())


def test_one_long_task_at_a_time_in_the_whole_app(databases, three_waiting, monkeypatch):
    import threading
    import time
    from job_watch.tui import runs
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    graph, _seen = _fake_graph(gate)
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 4)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("c")
            while not holding.is_set():
                await pilot.pause(0.01)
            match = await _match(app, pilot)
            assert app.task == "collect" and match.check_action("match", ()) is None
            assert match.check_action("stop", ()) is None                       # not its task
            await pilot.press("m")
            assert not match.running                                            # nothing started
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.task is None and match.check_action("match", ()) is True
            assert not collect.running
    asyncio.run(run())


def test_a_blocked_action_is_greyed_explained_and_notified_and_the_task_bar_shows_the_task(databases, three_waiting, monkeypatch):
    import threading
    import time
    from textual.widgets._footer import FooterKey
    from job_watch.tui import runs
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    graph, _seen = _fake_graph(gate)
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 4)
    reason = "A collect is running — wait for it or stop it in Collect"

    def footer_key(app, key):
        return next(k for k in app.screen.query(FooterKey) if k.key == key)

    def label_color(app, key):
        return footer_key(app, key).get_component_rich_style("footer-key--description").color

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            match = await _match(app, pilot)
            enabled = label_color(app, "m")
            assert not match.query_one("#run-blocked").display and str(app.screen.query_one("#task-bar").render()) == ""
            await _collect(app, pilot)
            await pilot.press("c")
            while not holding.is_set():
                await pilot.pause(0.01)
            await pilot.pause(0.2)
            for key in "12345":                                                  # the task bar on every tab
                await pilot.press(key)
                await pilot.pause(0.1)
                bar = str(app.screen.query_one("#task-bar").render())
                assert bar[0] in SPINNER and bar[1:] == " Collecting… 1/4", key
            match = await _match(app, pilot)
            key = footer_key(app, "m")
            assert key.has_class("-disabled") and label_color(app, "m") != enabled       # visibly greyed
            blocked = match.query_one("#run-blocked")
            assert blocked.display and str(blocked.render()) == reason                   # the reason in clear
            assert tone(app, "warning").lower() in str(blocked.render().spans[0].style).lower()  # theme warning
            await pilot.press("m")
            await pilot.pause()
            assert not match.running and [n.message for n in app._notifications] == [reason]    # said again
            collect = await _collect(app, pilot)
            assert not collect.query_one("#run-blocked").display                 # its own task: no reason
            await _match(app, pilot)
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert not match.query_one("#run-blocked").display                   # updated at once in Match
            assert not footer_key(app, "m").has_class("-disabled") and label_color(app, "m") == enabled
            assert str(app.screen.query_one("#task-bar").render()) == ""
    asyncio.run(run())


def test_offers_says_what_it_shows_and_how_many_are_hidden(databases, monkeypatch):
    """5 offers stored: 3 shown (kept, score >= 20), 2 hidden (one below the score, one rejected)."""
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            line = str(app.screen.query_one("#count").render())
            assert line == ("Showing 3 offers with score >= 20 (2 hidden) — 2 matched, best match first; "
                            "! = blocking gap · f: active")
            monkeypatch.setattr(config, "MIN_SCORE", 45)
            await pilot.press("1", "2")                                          # read again when shown
            await pilot.pause()
            assert str(app.screen.query_one("#count").render()).startswith(
                "Showing 1 offer with score >= 45 (4 hidden) — 0 matched")
    asyncio.run(run())


def test_the_showing_line_with_no_database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "none.db")
    assert data.showing_line(0, 0).startswith("Showing 0 offers with score >= ")
    assert "(0 hidden)" in data.showing_line(0, 0) and not (tmp_path / "none.db").exists()


def test_collect_companies_search_by_name_or_alias_with_counter(databases):
    from textual.widgets import Input
    from job_watch.tui.companies import CompaniesScreen, matches

    assert matches("geneve", "Bank", ["Banque de Genève"]) and matches("WAT", "Watch", [])
    assert matches("", "Bank", []) and not matches("rolex", "Bank", ["Banque de Genève"])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("o")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, CompaniesScreen) and isinstance(screen.focused, Input)   # type at once
            counter = lambda: str(screen.query_one("#companies-selected").render())            # noqa: E731
            shown = lambda: [str(o.prompt) for o in screen.query_one("#companies")._options]   # noqa: E731
            assert counter() == "2 of 2 selected"
            await pilot.press(*"GENÈVE")                                         # an alias, other case and accent
            await pilot.pause()
            assert shown() == ["Bank"] and counter() == "1 shown, 2 of 2 selected"
            await pilot.press("ctrl+n")                                          # the companies shown only
            await pilot.pause()
            assert counter() == "1 shown, 1 of 2 selected"
            await pilot.press("escape")                                          # clears the search, stays open
            await pilot.pause()
            assert app.screen is screen and shown() == ["Bank", "Watch"] and counter() == "1 of 2 selected"
            assert set(screen.query_one("#companies").selected) == {"Watch"}
            await pilot.press("space")                                           # in the search: a space, no tick
            assert screen.query_one("#company-search").value == " " and counter() == "1 of 2 selected"
            await pilot.press("backspace", "down", "space")                      # the list: tick Bank again
            await pilot.pause()
            assert counter() == "2 of 2 selected"
            await pilot.press("w")                                               # a letter in the list: the search
            await pilot.pause()
            assert isinstance(screen.focused, Input) and screen.query_one("#company-search").value == "w"
            assert shown() == ["Watch"]
            await pilot.press("down", "up")                                      # up on the first line: the search
            assert isinstance(screen.focused, Input)
            await pilot.press("ctrl+a")                                          # never "go to start" of the input
            await pilot.press("escape", "escape")                                # clear, then close
            await pilot.pause()
            assert app.screen is collect and collect.unticked == set()
    asyncio.run(run())


def has_color(app, widget, name: str) -> bool:
    """Whether a part of the widget's text has this theme color (written as hex or rgb)."""
    from textual.color import Color
    wanted = Color.parse(tone(app, name))
    for span in widget.render().spans:
        for word in str(span.style).replace("rgb(", " rgb(").split(" "):
            try:
                if word and Color.parse(word) == wanted:
                    return True
            except Exception:
                continue
    return False


def test_the_gemini_badge_shows_the_first_model_with_quota_of_the_tab_chain(databases, three_waiting, monkeypatch):
    from job_watch import quota
    from job_watch.tui import runs
    monkeypatch.setattr(config, "MODEL_CHAIN", [("gemini", "gemini-a-flash-lite", True), ("gemini", "gemini-b", True),
                                                ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "gemini-b", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "GEMINI_DAILY_LIMITS", {"gemini-a-flash-lite": 500, "gemini-b": 20})
    for _ in range(400):
        quota.record("gemini-a-flash-lite")
    for _ in range(19):
        quota.record("gemini-b")

    def fake_match(offers, **callbacks):
        quota.using("gemini-b")
        quota.record("gemini-b")                                                 # one more request in the run
        return _fake_match()(offers[:1], **callbacks)
    monkeypatch.setattr(runs, "match_with_profile", fake_match)

    def badge(app):
        return app.screen.query_one("#gemini-badge")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", config.MODEL_CHAIN)   # Generate: the letter chain
            for key in "1235":                                                   # MODEL_CHAIN...
                await pilot.press(key)
                await pilot.pause()
                assert str(badge(app).render()) == "Gemini a-lite 400/500"
            assert has_color(app, badge(app), "warning")                         # 80 % and more
            await _match(app, pilot)                                             # ...Match: its own chain
            assert str(badge(app).render()) == "Gemini b 19/20" and has_color(app, badge(app), "warning")
            await pilot.press("m")
            await app.workers.wait_for_complete()
            await pilot.pause()
            badge(app).draw()
            assert str(badge(app).render()) == "Gemini b 20/20"                  # all spent: the last one
            assert has_color(app, badge(app), "error")
            region = badge(app).region
            assert region.right == app.screen.query_one("TabBar").region.right   # at the right of the tabs
    asyncio.run(run())


def test_the_badge_shows_the_model_used_now_during_a_task(databases, monkeypatch):
    from job_watch import quota
    monkeypatch.setattr(config, "MODEL_CHAIN", [("gemini", "gemini-a", True), ("gemini", "gemini-c", True)])
    monkeypatch.setattr(config, "GEMINI_DAILY_LIMITS", {"gemini-a": 500, "gemini-c": 20})

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            app.set_task("collect", 3)
            quota.using("gemini-c")                                              # a request of the task
            quota.record("gemini-c")
            badge = app.screen.query_one("#gemini-badge")
            badge.draw()
            assert str(badge.render()) == "Gemini c 1/20"
            app.set_task(None)                                                   # ended: the chain again
            assert str(badge.render()) == "Gemini a 0/500"
    asyncio.run(run())


def test_no_gemini_badge_without_gemini_in_the_chain(databases, monkeypatch):
    monkeypatch.setattr(config, "MODEL_CHAIN", [("ollama", "qwen3:8b", True)])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.pause()
            assert not app.screen.query_one("#gemini-badge").display
    asyncio.run(run())


def test_the_palette_has_a_gemini_quotas_command(databases, monkeypatch):
    from job_watch import quota
    from job_watch.tui.quotas import QuotasScreen
    monkeypatch.setattr(config, "GEMINI_DAILY_LIMITS", {"gemini-3.5-flash-lite": 500, "gemini-3.8-flash": 20})
    for _ in range(20):
        quota.record("gemini-3.8-flash")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            commands = {c.title: c for c in app.get_system_commands(app.screen)}
            assert "Gemini quotas" in commands and "Theme" in " ".join(commands)
            commands["Gemini quotas"].callback()
            await pilot.pause()
            assert isinstance(app.screen, QuotasScreen)
            lines = str(app.screen.query_one("#quotas").render()).splitlines()
            assert lines[0].startswith("Requests today; the quotas reset at midnight Pacific time, in ")
            assert [line.split() for line in lines[2:]] == [["3.5-lite", "0/500"], ["3.8-flash", "20/20"]]
            assert has_color(app, app.screen.query_one("#quotas"), "error")
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, QuotasScreen)
    asyncio.run(run())


def test_no_gemini_line_in_the_run_tabs_any_more(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            for screen in (await _collect(app, pilot), await _match(app, pilot)):
                assert not screen.query("#gemini")
    asyncio.run(run())


def test_collect_says_the_steps_after_the_sources_on_the_progress_line(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            for key, said in (("triage", "Triaging new RSS offers…"), ("score", "Scoring new offers…"),
                              ("save", "Saving…")):
                screen.step_event(key, key, "running", "")
                assert str(screen.query_one("#run-now").render()) == said
                screen.step_event(key, key, "done", "")
            assert screen.query_one("#run-results").row_count == 0                   # no row: not a source
    asyncio.run(run())


def test_where_offers_go_in_the_same_words_for_a_source_and_the_summary():
    from job_watch.tui.runs import after_save, total_counts, where_offers_go
    bcf = {"listed": 13, "known": 0, "filtered": {"domain": 11, "criteria": 0}, "deferred": 0, "to_store": 2}
    assert where_offers_go(bcf) == "13 listed, 11 filtered out (domain), 2 new to score (0 already known)"
    assert where_offers_go(bcf, (1, 1)) == \
        "13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)"
    rss = {"listed": 20, "known": 15, "filtered": {}, "deferred": 0, "to_store": 5}
    rss = after_save(rss, (2, 1))                                            # 2 not stored: deferred
    assert where_offers_go(rss, (2, 1)) == \
        "20 listed, 2 deferred to the next run, 3 new stored: 2 scored, 1 rejected (15 already known)"
    other = {"listed": 4, "known": 1, "filtered": {"domain": 1, "criteria": 2}, "deferred": 0, "to_store": 0}
    assert where_offers_go(total_counts([bcf, other]), (1, 1)) == \
        "17 listed, 14 filtered out (12 domain, 2 criteria), 2 new stored: 1 scored, 1 rejected (1 already known)"


@pytest.mark.parametrize("ending", ["done", "stopped", "error"])
def test_the_footer_keys_are_normal_again_as_soon_as_a_collect_ends(databases, monkeypatch, ending):
    import threading
    import time
    from types import SimpleNamespace
    from textual.widgets._footer import FooterKey
    from job_watch.tui import runs
    holding, release = threading.Event(), threading.Event()

    def invoke(state):
        state["on_step"]("site:Bank", "Bank", "running", "reading the job list...")
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        if ending == "error":
            raise RuntimeError("the graph failed")
        return {"offers": [], "new_offers": []}
    monkeypatch.setattr(runs, "build_graph", lambda: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 3)

    def greyed(app):
        return {k.key: k.has_class("-disabled") for k in app.screen.query(FooterKey)}

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await _collect(app, pilot)
            await pilot.press("c")
            while not holding.is_set():
                await pilot.pause(0.01)
            await pilot.pause()
            assert greyed(app)["c"] and not greyed(app)["s"]                     # during the task
            if ending == "stopped":
                await pilot.press("s")
            app.app_focus = False                                    # the keyboard is in another window
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.pause()
            keys = greyed(app)                                                   # still in the other window
            assert not keys["c"] and not keys["r"] and not keys["w"] and not keys["o"] and keys["s"]
    asyncio.run(run())


def test_the_sources_fit_on_one_line(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(80, 24)) as pilot:
            screen = await _collect(app, pilot)
            line = screen.query_one("#sources")
            assert line.region.height == 1
            parts = [str(w.render()) if w.id != "source-rss" and w.id != "source-sites" else str(w.label)
                     for w in line.children]
            assert parts == ["Sources:", "RSS [r]", "Career sites [w]:", "2 of 2 companies [o]"]
            assert all(w.region.y == line.region.y for w in line.children)      # side by side
    asyncio.run(run())


@pytest.mark.parametrize("size", [(80, 24), (100, 30), (120, 30)])
def test_collect_and_match_never_scroll_at_usual_sizes(databases, three_waiting, monkeypatch, size):
    """Idle, after a collection (summary under the table, two lines in 80 columns), and with a reason
    shown next to the actions: neither the screen nor the body of the tab scrolls."""
    from job_watch.tui import runs
    graph, _seen = _fake_graph()
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 5)

    def no_scroll(screen):
        return screen.max_scroll_y == 0 and screen.query_one(".run-body").max_scroll_y == 0

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            match = await _match(app, pilot)
            assert no_scroll(match)
            collect = await _collect(app, pilot)
            assert no_scroll(collect)
            await pilot.press("c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(collect.query_one("#run-summary").render()).startswith("Done: ")
            assert no_scroll(collect) and collect.query_one("#run-results").region.height >= 4
            await pilot.press("r", "w")                                          # a reason is shown
            await pilot.pause()
            assert collect.query_one("#run-blocked").display and no_scroll(collect)
    asyncio.run(run())


def _proposal(name, site, listed_as=None, status="likely", parent=""):
    from job_watch.registry.identify import Proposal
    return Proposal(name=name, description=f"{name} makes things in Geneva.", website=site, website_status=status,
                    source=f"https://www.{site or 'example.org'}/about", listed_as=listed_as, parent_group=parent)


def _fake_identify(monkeypatch, *answers):
    """Stands for registry.identify.identify: the given Identified, one per call; the requests asked."""
    from job_watch.tui import add_company
    asked = []

    def identify(request, registry, on_stage=None):
        asked.append(request)
        on_stage("Searching the web…")
        return answers[min(len(asked), len(answers)) - 1]
    monkeypatch.setattr(add_company, "identify", identify)
    return asked


async def _add_form(app, pilot):
    from job_watch.tui.add_company import AddCompanyScreen
    await _collect(app, pilot)
    await pilot.press("a")
    await pilot.pause()
    assert isinstance(app.screen, AddCompanyScreen)
    return app.screen


async def _submit(app, pilot, name, context=""):
    from textual.widgets import Input
    screen = app.screen
    screen.query_one("#add-name", Input).value = name
    screen.query_one("#add-context", Input).value = context
    screen.query_one("#add-name", Input).focus()
    await pilot.press("enter")
    await app.workers.wait_for_complete()
    await pilot.pause()
    return str(screen.query_one("#add-result").render()), str(screen.query_one("#add-usage").render())


def _fake_careers(monkeypatch, *pages):
    """Stands for registry.careers.find_careers_page: the given CareersPage, one per call; the proposals asked."""
    from job_watch.tui import add_company
    asked = []

    def find(proposal, on_stage=None):
        asked.append(proposal)
        on_stage("checking the site…")
        return pages[min(len(asked), len(pages)) - 1]
    monkeypatch.setattr(add_company, "find_careers_page", find)
    return asked


def _page(url, owner="company", serper=0, pages=2, reason="a job list"):
    from job_watch.registry.careers import CareersPage
    return CareersPage(url=url, owner=owner, reason=reason, serper_requests=serper, pages=pages,
                       trail=[{"url": url, "page_type": "job_list", "owner": "yes", "reason": reason}])


async def _settled(app, pilot):
    """Wait for the worker threads of the form (identification, then careers page)."""
    screen = app.screen
    for _ in range(200):
        await app.workers.wait_for_complete()
        await pilot.pause()
        if getattr(screen, "state", "") != "busy":
            break
    return str(screen.query_one("#add-result").render()), str(screen.query_one("#add-usage").render())


async def _ask(app, pilot, name, context=""):
    from textual.widgets import Input
    screen = app.screen
    screen.query_one("#add-name", Input).value = name
    screen.query_one("#add-context", Input).value = context
    screen.query_one("#add-name", Input).focus()
    await pilot.press("enter")
    return await _settled(app, pilot)


def _question(screen) -> str:
    line = screen.query_one("#add-question")
    return str(line.render()) if line.display else ""


def _registry():
    return json.loads(config.REGISTRY_PATH.read_text())


def _waits_for_a_key(screen) -> bool:
    """A question waits: the fields are disabled and have no focus (the answer is never typed)."""
    from textual.widgets import Input
    return screen.focused is None and all(field.disabled for field in screen.query(Input))


def test_add_a_company_found_in_the_registry_needs_no_web_search(databases, monkeypatch):
    asked = _fake_identify(monkeypatch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            collect = await _collect(app, pilot)
            screen = await _add_form(app, pilot)
            assert screen.focused.id == "add-name"
            assert (await _ask(app, pilot, ""))[0] == "A name is needed."
            result, usage = await _ask(app, pilot, "banque de geneve")             # an alias, no case or accents
            assert result == ("Already in your list as “Bank” (matched its alias “Banque de Genève”). "
                              "Another company with this name? Add context and press [ENTER].") and usage == ""
            result, _ = await _ask(app, pilot, "Gone")
            assert "Its registry status is “blocked”: it is not collected." in result
            assert asked == [] and _question(screen) == ""                       # no Serper request, no question
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is collect
            app.set_task("match", 3)
            assert collect.check_action("add", ()) is None                       # greyed during a task
    asyncio.run(run())


def test_add_a_company_listed_with_a_context_asks_if_it_is_the_same_before_any_search(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    asked = _fake_identify(monkeypatch, Identified(serper_requests=1, failure="no model answered"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "Bank", "informatique Lausanne")
            assert result == "Bank is already in your list." and usage == ""
            assert _question(screen) == "▶ Is it the same company?   [y] Yes, nothing to add   [n] No, search the web"
            assert asked == [] and _waits_for_a_key(screen)                      # no request before the answer
            await pilot.press("y")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == "Nothing to add: Bank is already in your list."
            assert asked == [] and screen.focused.id == "add-context"
            await _ask(app, pilot, "Bank", "informatique Lausanne")
            await pilot.press("n")                                               # only n searches the web
            result, usage = await _settled(app, pilot)
            assert [r.context for r in asked] == ["informatique Lausanne"] and usage == "1 Serper request used"
    asyncio.run(run())


def test_add_a_company_one_proposal_goes_straight_to_its_careers_page_then_one_final_question(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.tui import runs
    asked = _fake_identify(monkeypatch, Identified(proposals=[_proposal("Nespresso", "nespresso.com", status="confirmed")],
                                                   serper_requests=1, model="gemini:g"))
    looked = _fake_careers(monkeypatch, _page("https://www.nespresso.com/ch/en/jobs", pages=3))
    graph, seen = _fake_graph()
    monkeypatch.setattr(runs, "build_graph", lambda: graph)
    monkeypatch.setattr(runs, "planned_steps", lambda sources, companies=None: 3)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            collect = await _collect(app, pilot)
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "nespresso", "coffee")
            assert [r.context for r in asked] == ["coffee"] and [p.name for p in looked] == ["Nespresso"]   # no y between
            assert result.splitlines() == [
                "“nespresso” → Nespresso (nespresso.com · website confirmed).",
                "It will be added as “Nespresso” (careers page: https://www.nespresso.com/ch/en/jobs)."]
            assert _question(screen) == "▶ Add Nespresso to your list?   [y] Yes   [n] No"
            assert has_color(app, screen.query_one("#add-question"), "accent") and _waits_for_a_key(screen)
            assert usage == "1 Serper request used · 3 pages opened"
            assert "Nespresso" not in _registry()                               # nothing before y
            await pilot.press("y")
            await pilot.pause()
            entry = _registry()["Nespresso"]
            assert (entry["status"], entry["jobs_url"], entry["aliases"], entry["website"], entry["context"]) == \
                ("ok", "https://www.nespresso.com/ch/en/jobs", [], "nespresso.com", "coffee")
            assert entry["resolved_by"] == "add company (app)" and entry["verified"]["trail"][0]["page_type"] == "job_list"
            assert str(screen.query_one("#add-result").render()) == \
                "✓ Nespresso added to your company list (careers page: https://www.nespresso.com/ch/en/jobs)."
            assert has_color(app, screen.query_one("#add-result"), "success")
            assert _question(screen) == "▶ Collect its offers now?   [y] Yes ([ENTER])   [n] No" and _waits_for_a_key(screen)
            await pilot.press("enter")                                           # Enter = y
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.screen is collect
            assert seen["sources"] == ["career_sites"] and seen["companies"] == ["Nespresso"]   # that one alone
            assert collect.unticked == set()                                     # the ticks unchanged
    asyncio.run(run())


def test_add_a_company_whose_offers_are_published_by_its_group(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, _page("https://jobs.nestle.com/search", owner="group", serper=1, pages=5))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "nespresso")
            assert result.splitlines() == [
                "“nespresso” → Nespresso (nespresso.com · website confirmed), part of Nestlé.",
                "Its job offers are published by Nestlé: it will be added as “Nestlé” "
                "(careers page: https://jobs.nestle.com/search)."]
            assert _question(screen) == "▶ Add Nestlé to your list?   [y] Yes   [n] No"
            assert usage == "2 Serper requests used · 5 pages opened"
            await pilot.press("y")
            await pilot.pause()
            entry = _registry()["Nestlé"]
            assert entry["aliases"] == ["Nespresso"] and entry["added_for"] == "Nespresso"   # brand and typed name
            assert str(screen.query_one("#add-result").render()).startswith("✓ Nestlé added to your company list")
            await pilot.press("n")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == \
                "✓ Nestlé is in your company list. It will be collected with the others."
            assert _question(screen) == "" and screen.focused.id == "add-context"
    asyncio.run(run())


def test_add_a_company_whose_group_is_already_listed_offers_an_alias_only(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.registry.store import save_registry
    registry = _registry() | {"Nestlé": {"status": "ok", "jobs_url": "https://jobs.nestle.com/search", "aliases": []}}
    save_registry(registry)
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, _page("https://jobs.nestle.com/search", owner="group"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "Nespresso")
            assert result.splitlines()[1] == "Nestlé is already in your list: its job list covers Nespresso."
            assert _question(screen) == "▶ Add “Nespresso” as an alias of Nestlé?   [y] Yes   [n] No"
            await pilot.press("n")
            await pilot.pause()
            assert _registry()["Nestlé"]["aliases"] == [] and set(_registry()) == set(registry)   # nothing written
            await _ask(app, pilot, "Nespresso")
            await pilot.press("y")
            await pilot.pause()
            assert _registry()["Nestlé"]["aliases"] == ["Nespresso"] and set(_registry()) == set(registry)
            assert str(screen.query_one("#add-result").render()) == "✓ “Nespresso” added to Nestlé in your company list."
    asyncio.run(run())


def test_add_a_company_no_at_the_final_question_writes_nothing(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.tui.add_company import NOTHING_WRITTEN
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Kaffee Shop", "kaffee-shop.ch", status="unconfirmed")]))
    _fake_careers(monkeypatch, _page("https://www.kaffee-shop.ch/jobs"))
    before = _registry()

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "kaffee")
            assert result.splitlines()[:2] == ["“kaffee” → Kaffee Shop (kaffee-shop.ch · website not confirmed).",
                                               "Its website is not confirmed: check the careers page before saying yes."]
            assert has_color(app, screen.query_one("#add-result"), "warning")    # in the final question, no extra one
            await pilot.press("n")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == NOTHING_WRITTEN
            assert screen.focused.id == "add-context" and not screen.query_one("#add-context").disabled
            assert _registry() == before
    asyncio.run(run())


def test_add_a_company_without_a_careers_page_says_why_site_by_site_and_writes_nothing(databases, monkeypatch):
    from job_watch.registry.careers import CareersPage
    from job_watch.registry.identify import Identified
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, CareersPage(serper_requests=1, pages=0, failures=[
        "nespresso.com: page failed to load: connection closed by the site (bot protection?)",
        "nestle.ch: robots.txt unreadable (site unreachable, network unreachable): not opened, by caution"]))
    before = _registry()

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "Nespresso")
            assert result.splitlines() == [
                "No careers page found for Nespresso:",
                "  nespresso.com: page failed to load: connection closed by the site (bot protection?)",
                "  nestle.ch: robots.txt unreadable (site unreachable, network unreachable): not opened, by caution",
                "Nothing written."]
            assert usage == "2 Serper requests used" and _registry() == before
    asyncio.run(run())


def test_add_a_company_several_proposals_choose_one_then_its_careers_page(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    three = Identified(serper_requests=1, proposals=[
        _proposal("Acme SA", "acme.ch"), _proposal("Acme Watches", "acme-watches.ch", status="unknown"),
        _proposal("Acme Bank", "acmebank.ch", listed_as="Bank")])
    asked = _fake_identify(monkeypatch, three, three)
    looked = _fake_careers(monkeypatch, _page("https://jobs.acme-watches.ch/"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "Acme")
            lines = result.splitlines()
            assert lines[0].startswith("1. Acme SA — ") and lines[2].startswith("2. Acme Watches — ")
            assert lines[2].endswith("(acme-watches.ch · website unknown)")
            assert lines[6] == "   This is “Bank”, already in your list."
            assert _question(screen) == ("▶ Which company?   [1] Acme SA   [2] Acme Watches   [3] Acme Bank   "
                                         "[n] None, add context")
            assert looked == [] and _waits_for_a_key(screen)                     # waits for a choice
            await pilot.press("3")                                               # already listed
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == \
                "Acme Bank is “Bank”, already in your list: nothing to add." and looked == []
            await _ask(app, pilot, "Acme", "watches")
            await pilot.press("2")
            result, _ = await _settled(app, pilot)
            assert [p.name for p in looked] == ["Acme Watches"] and len(asked) == 2
            assert result.splitlines()[1] == "Its website is unknown: check the careers page before saying yes."
    asyncio.run(run())


def test_add_a_company_says_when_the_local_model_answered_or_nothing_was_found(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.tui.add_company import LOCAL_MODEL, NOT_IDENTIFIED
    _fake_identify(monkeypatch, Identified(proposals=[_proposal("Acme SA", "acme.ch")], serper_requests=1,
                                           model="ollama:qwen3:8b", local=True),
                   Identified(serper_requests=1, refused=2, model="gemini:g"),
                   Identified(serper_requests=1, failure="web search failed (ConnectionError)"))
    _fake_careers(monkeypatch, _page("https://www.acme.ch/jobs", pages=1))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            _, usage = await _ask(app, pilot, "Acme")
            assert usage.splitlines() == ["1 Serper request used · 1 page opened", LOCAL_MODEL]
            await pilot.press("n")                                               # no to the final question
            result, usage = await _ask(app, pilot, "Acme")
            assert result == NOT_IDENTIFIED and usage == "1 Serper request used"
            assert screen.focused.id == "add-context"
            result, _ = await _ask(app, pilot, "Acme")
            assert result == NOT_IDENTIFIED + " (web search failed (ConnectionError))"
    asyncio.run(run())


def test_offers_preview_at_the_right_from_110_columns_and_p_shows_or_hides_it(databases, monkeypatch):
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)

    async def run():
        for width, shown in ((120, True), (100, False)):
            app = JobWatchApp()
            async with app.run_test(size=(width, 30)) as pilot:
                await pilot.press("2")
                await pilot.pause()
                panel, table = app.screen.query_one("#preview"), app.screen.query_one("#offers")
                assert panel.display is shown, width
                if shown:
                    row = app.screen.query_one("#offers-row").region
                    assert panel.region.x > table.region.x and abs(panel.region.width - 0.4 * row.width) <= 2
                await pilot.press("p")                                           # by hand
                await pilot.pause()
                assert panel.display is not shown
                assert app.screen.max_scroll_y == 0
    asyncio.run(run())


def test_offers_preview_follows_the_selection_with_the_offer_in_full(monkeypatch, tmp_path):
    """The real path with fake models: an offer matched, its requirements in brief; another not matched."""
    from job_watch import llm
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers
    from tests.test_matching_compare import Clients
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)        # 1 must requirement: a percent shown
    long_title = "Senior Python Engineer for the Security Platform of the Private Bank [Geneva] (80-100%)"
    storage.save_offers([_offer("a", "Bank", 90, "2026-11-30") | {"title": long_title, "description": "Strong Python skills.",
                                                                    "link": "https://bank.example/jobs/a"},
                         _offer("b", "Watch", 50, "2026-11-29")])
    match_offers(storage.kept_offers()[:1], read_profile())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            text = str(app.screen.query_one("#preview-text").render())
            assert text.startswith(long_title + "\nBank · Geneva · career_site\nNew: not opened yet\n"
                                   "No CV or letter yet\nFirst seen 30 Nov 2026")                   # in full
            assert "Score 90   Match 100%" in text and "must 1 covered, 0 partial, 0 missing" in text
            assert str(app.screen.query_one("#preview-link").render()) == "https://bank.example/jobs/a"   # its own line
            await pilot.press("down")                                            # the selection moves
            await pilot.pause()
            text = str(app.screen.query_one("#preview-text").render())
            assert text.startswith("Job [b]\nWatch") and "Match -" in text
            assert "Requirements: not matched yet (Match tab)" in text
    asyncio.run(run())


LONG_LINK = "https://bank.example/careers/jobs/" + "senior-python-engineer-security-platform-" * 3 + "geneva?ref=1234567890"


def _matched(monkeypatch, tmp_path):
    """Two offers, the first matched by the real path with fake models (requirements and proofs stored)."""
    from job_watch import llm
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers
    from tests.test_matching_compare import Clients
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)        # 1 must requirement: a percent shown
    storage.save_offers([_offer("a", "Bank", 90, "2026-11-30") | {"domain": "Technology/IT",   # kept: not scored yet
        "description": "About you. Strong Python skills. German is a plus.", "link": LONG_LINK,
        "reasons": ["SOC (+25): 'security platform'", "Is the main workplace in Geneva? (+15): 'Geneva'"]},
        _offer("b", "Watch", 50, "2026-11-29")])
    match_offers(storage.kept_offers()[:1], read_profile())


def test_enter_opens_the_detail_of_the_offer_and_esc_goes_back(monkeypatch, tmp_path):
    from job_watch.tui.detail import DetailScreen
    _matched(monkeypatch, tmp_path)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers = app.screen
            await pilot.press("enter")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, DetailScreen) and app.current_mode == "offers" and active_tab(app) == "offers"
            head = str(screen.query_one("#detail-head").render())
            assert head.startswith("Job [a]\nBank · Geneva · career_site\nFirst seen 30 Nov 2026")
            scores = str(screen.query_one("#detail-scores").render()).splitlines()
            assert scores[:3] == ["Score 90  (kept)", "  SOC (+25): 'security platform'",
                                  "  Is the main workplace in Geneva? (+15): 'Geneva'"]
            assert scores[3].startswith("Match 100%")
            requirements = str(screen.query_one("#detail-requirements").render()).splitlines()
            assert requirements[0] == "Requirements"
            assert requirements[1].startswith("must  covered  Python  — L13 ")              # verdict and proof
            assert str(screen.query_one("#detail-ad").render()) == \
                "The ad\nAbout you. Strong Python skills. German is a plus."
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is offers and app.screen.query_one("#offers")
    asyncio.run(run())


def test_a_long_link_stays_on_one_line_cut_with_dots_and_points_to_the_whole_url(monkeypatch, tmp_path):
    _matched(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    opened = []

    async def run():
        app = JobWatchApp()
        monkeypatch.setattr(app, "open_url", lambda url, new_tab=True: opened.append(url))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            line = app.screen.query_one("#preview-link")
            assert line.region.height == 1 and line.region.width < len(LONG_LINK)       # one line, cut
            rendered = app.screen.get_style_at(line.region.x, line.region.y)
            assert rendered.link == LONG_LINK                                            # clickable: the whole URL
            assert line.render_line(0).text.rstrip().endswith("…")                     # cut visibly
            await pilot.press("l")                                                       # from the table
            await pilot.press("enter")
            await pilot.pause()
            detail_line = app.screen.query_one("#detail-link")
            assert detail_line.region.height == 1
            assert app.screen.get_style_at(detail_line.region.x, detail_line.region.y).link == LONG_LINK
            await pilot.press("l")                                                       # from the detail
            await pilot.pause()
    asyncio.run(run())
    assert opened == [LONG_LINK, LONG_LINK]


def test_the_detail_shows_the_ad_cleaned_in_plain_text_and_the_stored_text_stays(monkeypatch, tmp_path):
    from job_watch.tui.detail import DetailScreen
    _matched(monkeypatch, tmp_path)
    raw = "Skip to main content\nAccept all cookies\n## About you\n**Strong** Python skills [b]not markup[/b].\nShare this job"
    conn = storage.connect()
    conn.execute("UPDATE offers SET description = ? WHERE key = 'b'", (raw,))
    conn.commit()
    conn.close()

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2", "down", "enter")
            await pilot.pause()
            assert isinstance(app.screen, DetailScreen)
            ad = app.screen.query_one("#detail-ad")
            assert str(ad.render()) == "The ad\nAbout you\nStrong Python skills [b]not markup[/b]."   # never markup
            bold = [str(ad.render())[s.start:s.end] for s in ad.render().spans if "bold" in str(s.style)]
            assert "About you" in bold                                           # a heading, in bold
    asyncio.run(run())
    assert storage.offer_by_id(2)["description"] == raw                          # the stored text unchanged


def test_statuses_new_seen_dismissed_with_the_filter(databases, monkeypatch):
    """a, b, c shown (b and c matched); all new at first."""
    from job_watch.tui.detail import DetailScreen
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)

    def marks(table):
        return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[4])) for i in range(table.row_count)]

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert marks(table) == [("●", "Job [b]"), ("●", "Job [c]"), ("●", "Job [a]")]    # never opened
            assert "New: not opened yet" in str(offers.query_one("#preview-text").render())
            await pilot.press("enter")                                           # the detail of b: seen
            await pilot.pause()
            assert isinstance(app.screen, DetailScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert marks(table)[0] == ("", "Job [b]")
            await pilot.press("down", "x")                                       # dismiss c
            await pilot.pause()
            assert marks(table) == [("", "Job [b]"), ("●", "Job [a]")]          # hidden from the active view
            assert table.cursor_row == 1 and app._notifications
            line = str(offers.query_one("#count").render())
            assert line.startswith("Showing 2 offers with score >= 20 (3 hidden, 1 dismissed)") and line.endswith("f: active")
            await pilot.press("f")                                               # the dismissed ones
            await pilot.pause()
            assert marks(table) == [("", "Job [c]")]                             # dismissed: no longer new
            assert str(table.get_row_at(0)[1]) == "-"                            # greyed, no match colors
            assert "Dismissed ([x] Dismiss/restore)" in str(offers.query_one("#preview-text").render())
            assert str(offers.query_one("#count").render()).startswith("Showing 1 dismissed offer")
            await pilot.press("f")                                               # the closed ones: none
            await pilot.pause()
            assert marks(table) == []
            await pilot.press("f")                                               # all
            await pilot.pause()
            assert [m[1] for m in marks(table)] == ["Job [b]", "Job [c]", "Job [a]"]
            await pilot.press("down", "x")                                       # restore c: seen
            await pilot.pause()
            await pilot.press("f")                                               # active again
            await pilot.pause()
            assert marks(table) == [("", "Job [b]"), ("", "Job [c]"), ("●", "Job [a]")]
            await pilot.press("1")
            await pilot.pause()
            assert "Shown offers by status          1 new · 2 seen · 0 dismissed" in \
                str(app.screen.query_one("#numbers").render())
    asyncio.run(run())


def test_dismiss_from_the_detail_and_an_opened_dismissed_offer_stays_dismissed(databases):
    from job_watch.tui import data as tui_data

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            await pilot.press("x")
            await pilot.pause()
            assert "Dismissed ([x] Dismiss/restore)" in str(app.screen.query_one("#detail-head").render())
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen.query_one("#offers").row_count == 2                 # gone from the active view
    asyncio.run(run())
    offer_id = next(r.id for r in tui_data.offer_rows() if r.title == "Job [b]")
    tui_data.mark_seen(offer_id)
    assert tui_data.offer_status(offer_id) == "dismissed"                         # opening never restores it


def test_the_documents_generated_for_an_offer_in_the_table_the_preview_and_the_detail(databases, monkeypatch, tmp_path):
    from job_watch.tui.detail import DetailScreen
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    folder = config.APPLICATIONS_DIR / "2026-11-30_watch_job"                          # offer c: Watch, "Job [c]"
    folder.mkdir(parents=True)
    (folder / "CV.pdf").write_text("x")
    (folder / "LETTER.pdf").write_text("x")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(170, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            docs = {str(table.get_row_at(i)[4]): str(table.get_row_at(i)[5]) for i in range(table.row_count)}
            assert docs == {"Job [b]": "", "Job [c]": "CV · L", "Job [a]": ""}
            assert table.get_row_at(1)[5].style == tone(app, "success")
            await pilot.press("down")
            await pilot.pause()
            assert "\nCV and letter generated\n" in str(app.screen.query_one("#preview-text").render())
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, DetailScreen)
            assert f"CV and letter generated: {folder}" in str(app.screen.query_one("#detail-head").render())
            await pilot.press("escape", "up")
            await pilot.pause()
            assert "\nNo CV or letter yet\n" in str(app.screen.query_one("#preview-text").render())
    asyncio.run(run())


def _actions(screen) -> str:
    return str(screen.query_one("#detail-actions").render())


def test_detail_actions_in_the_order_of_their_steps_greyed_with_the_reason(databases, monkeypatch):
    """The offers of the fixture are not scored (no answers to the current questions), not matched."""
    from job_watch.tui import detail
    scored = []

    def score(offer_id, log=None):
        log("criteria: 'Job [b]' gemini:g, 2.0 s")
        scored.append(offer_id)
        return ""
    monkeypatch.setattr(detail, "score_offer", score)
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=bool(scored), matched=False))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            screen = app.screen
            assert _actions(screen) == ("Actions   [a] Fetch ad text  [s] Score  [m] Match (Score first)  [v] CV (Match first)  "
                                        "[t] Letter (Match first)  [b] CV and letter (Match first)  [k] Check link")
            assert screen.check_action("act", ("score",)) is True and screen.check_action("act", ("cv",)) is None
            await pilot.press("v")                                               # greyed: said, nothing runs
            await pilot.pause()
            assert [n.message for n in app._notifications] == ["Match first"]
            await pilot.press("s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert scored and str(screen.query_one("#detail-progress").render()) == "✓ Scored."
            assert _actions(screen).startswith("Actions   [a] Fetch ad text  [s] Score (Already scored)  [m] Match  [v] CV (Match first)")
            assert app.task is None
    asyncio.run(run())


def test_a_generation_from_the_detail_is_the_task_of_the_app(monkeypatch, tmp_path):
    import threading
    import time
    from job_watch.application.run import Generation
    from job_watch.tui import detail
    _matched(monkeypatch, tmp_path)                                              # the offer matched, not scored
    holding, release, asked = threading.Event(), threading.Event(), []

    def generate(offer_id, what, log=None):
        asked.append(what)
        log("CV: local call started")
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        return Generation(folder="/tmp/applications/2026-12-01_bank_job_1", holes=1)
    monkeypatch.setattr(detail, "generate_documents", generate)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            screen = app.screen
            assert "[m] Match (Score first)" in _actions(screen) and "[b] CV and letter (" not in _actions(screen)
            await pilot.press("b")
            while not holding.is_set():
                await pilot.pause(0.01)
            await pilot.pause(0.2)
            assert app.task == "generate" and asked == ["both"]
            assert str(screen.query_one("#detail-progress").render())[2:] == "CV: local call started"
            assert screen.check_action("act", ("cv",)) is None                   # one task at a time
            match = await _match(app, pilot)
            assert str(match.query_one("#run-blocked").render()) == "A generation is running — wait for it (Offers)"
            await pilot.press("2")
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#detail-progress").render()) == \
                "✓ CV and letter written · 1 text(s) to write by hand (in red in the PDF)"           # short
            assert app.task is None
    asyncio.run(run())


def test_a_generation_for_an_offer_not_matched_writes_nothing(databases, monkeypatch, tmp_path):
    from job_watch.application.run import generate
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    assert generate(10_000, "cv").failure == "this offer is no longer stored"
    offer_id = data.offer_rows()[0].id
    assert generate(offer_id, "cv").failure == "Match first (not matched yet)"
    assert not (tmp_path / "applications").exists()


def test_the_folder_of_the_documents_once_short_and_o_opens_it(databases, monkeypatch, tmp_path):
    from job_watch.tui import detail
    monkeypatch.setattr(config, "PERSONAL_DIR", tmp_path / "personal")
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "personal" / "applications")
    folder = config.APPLICATIONS_DIR / "2026-12-01_watch_job"                           # offer c: Watch, "Job [c]"
    folder.mkdir(parents=True)
    (folder / "CV.pdf").write_text("x")
    opened = []
    monkeypatch.setattr(detail, "open_folder", opened.append)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "down", "enter")                              # c (Watch)
            await pilot.pause()
            screen = app.screen
            head = str(screen.query_one("#detail-head").render())
            assert "CV generated: applications/2026-12-01_watch_job (o to open)" in head
            assert str(tmp_path) not in head and head.count("applications/") == 1   # once, short
            assert screen.check_action("open_folder", ()) is True
            await pilot.press("o")
            await pilot.pause()
            assert opened == [str(folder)]                                       # the whole path
            await pilot.press("escape", "up", "enter")                           # b: no folder
            await pilot.pause()
            assert app.screen.check_action("open_folder", ()) is None
            assert "No CV or letter yet" in str(app.screen.query_one("#detail-head").render())
    asyncio.run(run())


def test_the_proofs_of_the_profile_are_shown_without_markdown(databases, monkeypatch):
    from job_watch.tui import detail
    real = detail.offer_detail

    def with_markdown(offer_id):
        found = real(offer_id)
        found.requirements = [tui_data.RequirementLine(kind="must", label="IT apprenticeship", verdict="covered",
                                                       proof="L24 **Apprenti informaticien** — CFC",
                                                       reason="The line **proves** it")]
        return found
    monkeypatch.setattr(detail, "offer_detail", with_markdown)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            lines = str(app.screen.query_one("#detail-requirements").render()).splitlines()
            assert lines[1] == "must  covered  IT apprenticeship  — L24 Apprenti informaticien — CFC"
            assert lines[2].strip() == "The line proves it"
    asyncio.run(run())


def test_space_ticks_offers_for_generate_in_memory_only(databases, monkeypatch):
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)

    def mark(table, row):
        return str(table.get_row_at(row)[0])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert mark(table, 0) == " ●" and app.selection == set()
            await pilot.press("space")                                           # b ticked, then the next row
            await pilot.pause()
            assert mark(table, 0) == "✓●" and table.cursor_row == 1 and len(app.selection) == 1
            assert str(offers.query_one("#count").render()).endswith("f: active · 1 selected")
            await pilot.press("space")                                           # c ticked too
            await pilot.press("up")
            await pilot.pause()
            assert "✓ selected for Generate" in str(offers.query_one("#preview-text").render())
            await pilot.press("5")                                               # kept between tabs
            await pilot.pause()
            assert str(app.screen.query_one("#run-what").render()).startswith("2 offers selected ([SPACE] Select in Offers):")
            await pilot.press("2", "space")                                      # untick c (the row selected)
            await pilot.pause()
            assert len(app.selection) == 1 and mark(table, 1) == " ●"
    asyncio.run(run())

    async def again():
        app = JobWatchApp()                                                      # a new launch: none selected
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert app.selection == set() and str(app.screen.query_one("#offers").get_row_at(0)[0]) == " ●"
    asyncio.run(again())


def test_the_row_of_an_offer_being_matched_shows_the_indicator_then_its_percent(databases, monkeypatch):
    import threading
    import time
    from job_watch.tui import detail
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    holding, release = threading.Event(), threading.Event()

    def match(offer_id, log=None):
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        store.save("Bank", "a", {}, "m", "p", 70.0, [])                         # the offer a matched
        return ""
    monkeypatch.setattr(detail, "match_offer", match)
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=True, matched=False))

    def row_of(table, title):
        return next(i for i in range(table.row_count) if str(table.get_row_at(i)[4]) == title)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            table.move_cursor(row=row_of(table, "Job [a]"))                      # a: not matched ("-")
            await pilot.press("enter", "m")
            while not holding.is_set():
                await pilot.pause(0.01)
            await pilot.press("escape")                                          # back to the table meanwhile
            frames = set()
            for _ in range(5):
                await pilot.pause(0.1)
                row = row_of(table, "Job [a]")
                frames.add(str(table.get_row_at(row)[1]))                        # the Match column
            assert frames <= set(SPINNER) and len(frames) > 1                    # it turns, in place of "-"
            state = str(offers.query_one("#preview-working").render())
            assert any(state == f"Match: {frame} running…" for frame in SPINNER)  # the preview: its state line
            assert "Match …" in str(offers.query_one("#preview-text").render())   # the rest drawn once
            await pilot.press("space")                                           # still ticked meanwhile
            await pilot.pause(0.2)
            row = row_of(table, "Job [a]")
            assert str(table.get_row_at(row)[0]).startswith("✓") and str(table.get_row_at(row)[1]) in SPINNER
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            row = row_of(table, "Job [a]")
            assert str(table.get_row_at(row)[1]) == "70%" and app.working == {}  # read again: its percent
    asyncio.run(run())


def test_a_turning_row_never_moves_the_scroll_the_cursor_or_the_rows(databases, monkeypatch):
    """While a row turns, the user scrolls and moves the cursor: nothing moves by itself, and the table
    is never built again (one cell changes at each frame)."""
    from job_watch.tui import table as table_module
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    storage.save_offers([_offer(f"x{i}", "Bank", 21 + i % 60, "2026-11-30") for i in range(80)])
    builds = []
    real = table_module.OfferTable.draw
    monkeypatch.setattr(table_module.OfferTable, "draw", lambda self: builds.append(1) or real(self))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            rows = table.row_count
            await pilot.press(*["down"] * 30)
            await pilot.pause()
            app.working[int(table.keys[30])] = "Match"                           # the selected row turns
            app.working[int(table.keys[60])] = "Docs"                            # and one far below
            built = len(builds)
            for scroll in (5, 40, 12):                                           # the wheel, far from the cursor
                table.scroll_to(y=scroll, animate=False)
                await pilot.pause()
                for _ in range(4):
                    await pilot.pause(0.15)
                    assert (table.scroll_y, table.cursor_row, table.row_count) == (scroll, 30, rows)
            await pilot.press("down", "down")
            for _ in range(4):
                await pilot.pause(0.15)
                assert table.cursor_row == 32 and table.row_count == rows
            assert len(builds) == built                                          # never built again
            assert str(table.get_row_at(60)[5]) in SPINNER                       # the Docs cell turns
            table.scroll_to(y=20, animate=False)
            await pilot.pause()
            app.working.clear()
            app.screen.draw()                                                    # read again (an action ended)
            await pilot.pause()
            await pilot.pause()
            assert (table.scroll_y, table.cursor_row, table.row_count) == (20, 32, rows)   # no jump either
    asyncio.run(run())


def test_space_and_one_row_changes_never_build_the_table_again(databases, monkeypatch):
    import contextlib
    from job_watch.tui import table as table_module
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    storage.save_offers([_offer(f"x{i}", "Bank", 21 + i % 60, "2026-11-30") for i in range(80)])
    builds, batches = [], []
    real = table_module.OfferTable.show
    monkeypatch.setattr(table_module.OfferTable, "show", lambda self, *a, **k: builds.append(1) or real(self, *a, **k))

    async def run():
        app = JobWatchApp()
        real_batch = app.batch_update

        @contextlib.contextmanager
        def batch():
            batches.append(1)
            with real_batch():
                yield
        monkeypatch.setattr(app, "batch_update", batch)
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            await pilot.press(*["down"] * 30)
            table.scroll_to(y=12, animate=False)                                 # the wheel, away from the cursor
            await pilot.pause()
            built, rows = len(builds), table.row_count
            await pilot.press("space")
            await pilot.pause()
            assert len(builds) == built and table.scroll_y == 12                 # no rebuild, no scroll
            assert str(table.get_row_at(30)[0]) == "✓●" and table.cursor_row == 31 and table.row_count == rows
            assert str(offers.query_one("#count").render()).endswith("· 1 selected")
            await pilot.press("f", "f", "f")                                     # the view "all": a rebuild, once
            await pilot.pause()
            assert len(builds) == built + 3 and batches                          # in one rendering each
            built = len(builds)
            await pilot.press("x")                                               # dismissed, still in "all"
            await pilot.pause()
            assert len(builds) == built and str(table.get_row_at(31)[1]) == "-"  # its row in place, greyed
            await pilot.press("f")                                               # active
            await pilot.pause()
            built, rows = len(builds), table.row_count
            await pilot.press("x")                                               # dismissed: it leaves the view
            await pilot.pause()
            assert len(builds) == built + 1 and table.row_count == rows - 1
    asyncio.run(run())


def test_what_is_left_to_write_for_an_offer():
    from job_watch.application.document import Generated
    none, cv, both = Generated(), Generated(folder="f", cv=True), Generated(folder="f", cv=True, letter=True)
    assert tui_data.to_make("both", none) == "both" and tui_data.to_make("both", cv) == "letter"
    assert tui_data.to_make("cv", cv) is None and tui_data.to_make("letter", cv) == "letter"
    assert tui_data.to_make("both", both) is None and tui_data.to_make("cv", none) == "cv"


def _queue(monkeypatch, gate=None):
    """Four offers ticked: ready, already written, the CV only written, not matched; a fake writing."""
    import threading
    from job_watch.application.document import Generated
    from job_watch.application.run import Generation
    from job_watch.tui import runs
    ids = {r.title: r.id for r in tui_data.offer_rows()}                       # Job [b], [c], [a]
    items = [tui_data.QueueItem(id=ids["Job [b]"], company="Bank", title="Job [b]", matched=True),
             tui_data.QueueItem(id=ids["Job [c]"], company="Watch", title="Job [c]", matched=True,
                                generated=Generated(folder="f", cv=True, letter=True)),
             tui_data.QueueItem(id=ids["Job [a]"], company="Bank", title="Job [a]", matched=True,
                                generated=Generated(folder="f", cv=True)),
             tui_data.QueueItem(id=99, company="Lab", title="Job [z]", matched=False)]
    monkeypatch.setattr(runs, "queue_items", lambda selection: [i for i in items if i.id in selection or i.id == 99])
    written = []

    def generate(offer_id, what, log=None, on_stage=None):
        written.append((offer_id, what))
        log(f"writing {what}")
        if gate:
            gate(offer_id)
        return Generation(folder="f", holes=1 if what == "letter" else 0)
    monkeypatch.setattr(runs, "generate_documents", generate)
    return ids, written


def test_generate_with_nothing_selected_is_greyed_with_the_reason(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            screen = app.screen
            assert str(screen.query_one("#run-what").render()).startswith("0 offers selected ([SPACE] Select in Offers)")
            assert screen.check_action("both", ()) is None
            assert str(screen.query_one("#run-blocked").render()) == "Nothing selected: tick offers in Offers ([SPACE] Select)."
            await pilot.press("b")
            await pilot.pause()
            assert [n.message for n in app._notifications] == ["Nothing selected: tick offers in Offers ([SPACE] Select)."]
    asyncio.run(run())


def test_generate_writes_the_selection_one_by_one_and_skips_with_the_reason(databases, monkeypatch):
    ids, written = _queue(monkeypatch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            app.selection = {ids["Job [b]"], ids["Job [c]"], ids["Job [a]"]}
            await pilot.press("5")
            await pilot.pause()
            screen = app.screen
            table = screen.query_one("#run-results")
            notes = [str(table.get_row_at(i)[4]) for i in range(table.row_count)]
            assert notes == ["ready", "CV · L written", "CV written", "Match first"]     # before a run
            await pilot.press("b")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert written == [(ids["Job [b]"], "both"), (ids["Job [a]"], "letter")]   # only what is missing
            rows = {str(table.get_row_at(i)[2]): (str(table.get_row_at(i)[0]), str(table.get_row_at(i)[4]))
                    for i in range(table.row_count)}
            assert rows == {"Job [z]": ("–", "Match first"), "Job [c]": ("–", "Already generated (CV · L)"),
                            "Job [b]": ("✓", "CV and letter written"),
                            "Job [a]": ("✓", "Letter written · 1 text(s) to write by hand")}
            assert str(screen.query_one("#run-now").render()) == \
                "Done: 2 written, 0 failed, skipped: 1 not matched, 1 already generated."
            assert app.task is None and app.working == {}
    asyncio.run(run())


def test_generate_turns_the_row_in_offers_and_stops_after_the_current_offer(databases, monkeypatch):
    import threading
    import time
    holding, release = threading.Event(), threading.Event()

    def gate(offer_id):
        holding.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    ids, written = _queue(monkeypatch, gate)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            app.selection = {ids["Job [b]"], ids["Job [a]"]}
            await pilot.press("5")
            await pilot.pause()
            generate = app.screen
            await pilot.press("b")
            while not holding.is_set():
                await pilot.pause(0.01)
            assert app.task == "queue" and app.working == {ids["Job [b]"]: "Docs"}
            await pilot.press("2")                                               # Offers meanwhile
            frames = set()
            for _ in range(4):
                await pilot.pause(0.15)
                offers = app.screen.query_one("#offers")
                row = next(i for i in range(offers.row_count) if str(offers.get_row_at(i)[4]) == "Job [b]")
                frames.add(str(offers.get_row_at(row)[5]))                       # the Docs column turns
            assert frames <= set(SPINNER) and len(frames) > 1
            await pilot.press("5")
            await pilot.press("s")                                               # stop after the current offer
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert written == [(ids["Job [b]"], "both")]                          # a not written
            assert str(generate.query_one("#run-now").render()).startswith("Stopped after the current offer:")
            assert str(generate.query_one("#run-now").render()).endswith("; 1 not written.")
            assert app.working == {} and app.task is None
    asyncio.run(run())


def _fake_links(monkeypatch, closed_first=1):
    """matching.links.check_link faked: the first closed_first calls find the page gone, the others working."""
    from job_watch.matching import links
    from job_watch.web.link_check import LinkCheck
    calls = []

    def check(url, list_url="", renderer=None):
        calls.append(url)
        return LinkCheck(result="closed", note="HTTP 404") if len(calls) <= closed_first else LinkCheck(result="ok", note="HTTP 200")
    monkeypatch.setattr(links, "check_link", check)
    return calls


def test_collect_k_checks_every_link_and_the_closed_view_shows_them(databases, monkeypatch):
    calls = _fake_links(monkeypatch)
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("k")
            await app.workers.wait_for_complete()
            await pilot.pause()
            summary = str(collect.query_one("#run-summary").render())
            assert summary == f"Done: {len(calls)} checked, 1 closed, 0 unknown" and not app.task
            await pilot.press("1")
            await pilot.pause()
            numbers = str(app.screen.query_one("#numbers").render())
            assert "1 closed" in numbers and "Links last fully checked" in numbers and "never" not in numbers
            await pilot.press("2", "f", "f")                                     # the closed view
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert table.row_count == 1
            assert "Closed: no longer online (HTTP 404)" in str(app.screen.query_one("#preview-text").render())
    asyncio.run(run())


def test_detail_k_checks_the_link_of_its_offer(databases, monkeypatch):
    calls = _fake_links(monkeypatch, closed_first=0)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            await pilot.press("k")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(calls) == 1
            assert str(app.screen.query_one("#detail-progress").render()) == "✓ Link working (HTTP 200)."
    asyncio.run(run())


def test_collect_k_adds_one_row_per_link_in_the_order_they_end(databases, monkeypatch):
    """5 links: the link in progress in the first row (fixed at the top), each link checked added below in
    the order the checks end, the rows shown never rebuilt, reordered or removed during the task."""
    import threading
    from job_watch.tui import runs
    from job_watch.tui import table as table_module
    from job_watch.web.link_check import LinkCheck
    storage.save_offers([_offer(f"l{i}", f"Co{i}", 50, "2026-11-30") for i in range(5)])
    gates = [threading.Event() for _ in range(5)]
    results = ["ok", "closed", "unknown", "ok", "closed"]

    def check_all(on_start=None, on_done=None, stop=None):
        offers = runs.links_to_check()[:5]
        for index, offer in enumerate(offers):
            on_start(index, offer)
            gates[index].wait(10)
            on_done(offer, LinkCheck(result=results[index], note=f"note {index}"))
        return len(offers), True
    monkeypatch.setattr(runs, "check_all_links", check_all)
    builds = []
    real = table_module.OfferTable.show
    monkeypatch.setattr(table_module.OfferTable, "show", lambda self, *a, **k: builds.append(1) or real(self, *a, **k))

    def rows(table):
        return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[3])) for i in range(table.row_count)]

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            collect = await _collect(app, pilot)
            table = collect.query_one("#run-results")
            await pilot.press("k")
            await pilot.pause(0.2)
            assert table.row_count == 1 and rows(table)[0][1].endswith("checking...") and table.fixed_rows == 1
            built, shown = len(builds), []
            for index in range(4):
                gates[index].set()
                await pilot.pause(0.2)
                now = rows(table)
                assert now[0][1] == f"Job [l{index + 1}]: checking..."     # the next one, at the top
                assert now[1:len(shown) + 1] == shown                        # the rows shown never move
                assert now[len(shown) + 1][1].endswith(f"note {index}")      # one more, at the end
                shown = now[1:]
            assert len(builds) == built                                      # never rebuilt meanwhile
            gates[4].set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [mark for mark, _ in rows(table)] == ["✓", "✗", "?", "✓", "✗"] and table.fixed_rows == 0
            assert str(collect.query_one("#run-summary").render()) == "Done: 5 checked, 2 closed, 1 unknown"
            assert str(collect.query_one("#run-now").render()) == "Done."
    asyncio.run(run())


def _rows(table):
    return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[2]), str(table.get_row_at(i)[4]))
            for i in range(table.row_count)]


def _count_builds(monkeypatch):
    from job_watch.tui import table as table_module
    builds = []
    real = table_module.OfferTable.show
    monkeypatch.setattr(table_module.OfferTable, "show", lambda self, *a, **k: builds.append(1) or real(self, *a, **k))
    return builds


def test_match_adds_one_row_per_offer_in_the_order_they_end(databases, monkeypatch):
    """5 offers: the one in progress fixed at the top, each finished one added at the end, the rows shown
    never rebuilt, reordered or removed during the run."""
    import threading
    from job_watch.matching.run import OfferRun
    from job_watch.tui import runs
    storage.save_offers([_offer(f"m{i}", "Bank", 90 - i, "2026-11-30") for i in range(5)])
    offers = [o for o in storage.kept_offers(min_score=20) if o["key"].startswith("m")]
    monkeypatch.setattr(runs, "waiting_offers", lambda: (offers, 0))
    gates = [threading.Event() for _ in range(5)]

    def match(chosen, log=None, on_start=None, on_requirements=None, on_done=None, stop=None):
        done = []
        for index, offer in enumerate(chosen):
            on_start(index, offer)
            gates[index].wait(10)
            run = OfferRun(offer=offer, status="no_text")
            on_done(index, run)
            done.append(run)
        return done
    monkeypatch.setattr(runs, "match_with_profile", match)
    builds = _count_builds(monkeypatch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _match(app, pilot)
            table = screen.query_one("#run-results")
            await pilot.press("m")
            await pilot.pause(0.2)
            assert _rows(table)[0][1] == "Job [m0]" and table.fixed_rows == 1
            built, shown = len(builds), []
            for index in range(4):
                gates[index].set()
                await pilot.pause(0.2)
                now = _rows(table)
                assert now[0][1] == f"Job [m{index + 1}]"                   # the next one, at the top
                assert now[1:len(shown) + 1] == shown and now[len(shown) + 1][1] == f"Job [m{index}]"
                shown = now[1:]
            assert len(builds) == built                                      # never rebuilt meanwhile
            gates[4].set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [title for _, title, _ in _rows(table)] == [f"Job [m{i}]" for i in range(5)]
            assert table.fixed_rows == 0
    asyncio.run(run())


def test_generate_one_row_per_offer_changed_in_place_for_the_whole_queue(databases, monkeypatch):
    """4 ready offers and 1 not matched: one row per offer during the whole queue (no row of its own for
    the offer being written); its row goes waiting -> indicator with its stage -> ✓ in place; the
    skipped one keeps its reason; the table never rebuilt during the run."""
    import threading
    from job_watch.application.run import Generation
    from job_watch.tui import runs
    items = [tui_data.QueueItem(id=100 + i, company="Bank", title=f"Job [g{i}]", matched=True) for i in range(4)]
    items.append(tui_data.QueueItem(id=200, company="Lab", title="Job [z]", matched=False))
    monkeypatch.setattr(runs, "queue_items", lambda selection: items)
    gates = {100 + i: (threading.Event(), threading.Event()) for i in range(4)}

    def generate(offer_id, what, log=None, on_stage=None):
        cv_gate, letter_gate = gates[offer_id]
        on_stage("CV")
        cv_gate.wait(10)
        on_stage("letter")
        letter_gate.wait(10)
        return Generation(folder="f")
    monkeypatch.setattr(runs, "generate_documents", generate)
    builds = _count_builds(monkeypatch)
    titles = ["Job [z]"] + [f"Job [g{i}]" for i in range(4)]               # the skipped one first

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            table = app.screen.query_one("#run-results")
            await pilot.press("b")
            await pilot.pause(0.2)
            built = len(builds)
            for index in range(4):
                rows = _rows(table)
                assert [title for _, title, _ in rows] == titles and table.fixed_rows == 0     # once each
                assert rows[0][2] == "Match first"
                assert rows[index + 1][2] == "writing CV..." and rows[index + 1][0] not in ("·", "✓")
                assert str(table.get_row_at(index + 1)[3]).strip() == "0s"         # the time with its unit, never cut
                assert [mark for mark, _, _ in rows[1:index + 1]] == ["✓"] * index
                assert [note for _, _, note in rows[index + 2:]] == ["waiting"] * (3 - index)
                gates[100 + index][0].set()
                await pilot.pause(0.2)
                assert _rows(table)[index + 1][2] == "writing letter..."
                gates[100 + index][1].set()
                await pilot.pause(0.2)
            await app.workers.wait_for_complete()
            await pilot.pause()
            rows = _rows(table)
            assert [title for _, title, _ in rows] == titles and [m for m, _, _ in rows[1:]] == ["✓"] * 4
            assert len(builds) == built + 1                                  # the end only
    asyncio.run(run())


def test_table_follows_the_rows_changed_or_added_unless_scrolled_up():
    from textual.app import App
    from rich.text import Text
    from job_watch.tui.table import Column, OfferTable

    class One(App):
        def compose(self):
            yield OfferTable([Column("State"), Column("Note", 30)], id="t")

    async def run():
        app = One()
        async with app.run_test(size=(60, 12)) as pilot:
            table = app.query_one("#t", OfferTable)
            table.full_widths = True
            table.show([(Text("·"), f"row {i}") for i in range(40)], [f"k{i}" for i in range(40)])
            await pilot.pause()
            table.follow_row("k30")                                          # a row of the queue changed
            await pilot.pause()
            assert 30 - table.size.height < table.scroll_y <= 30                # row 30 in sight
            table.scroll_to(y=0, animate=False)                              # the user scrolls up
            await pilot.pause()
            table.follow_row("k35")
            table.append_row("k40", (Text("✓"), "row 40"))
            await pilot.pause()
            assert table.scroll_y == 0                                       # left where the user put it
            table.scroll_end(animate=False)                                  # back at the end
            await pilot.pause()
            table.append_row("k41", (Text("✓"), "row 41"))
            await pilot.pause(0.2)                                           # followed at the next refresh
            assert table.scroll_y == table.max_scroll_y and table.row_count == 42
    asyncio.run(run())


def test_times_have_their_unit_and_are_never_cut():
    from job_watch.tui.runs import TIME_WIDTH, duration
    assert [str(duration(s)).strip() for s in (0, 13, 59.6, 174, 725, 3720)] == ["0s", "13s", "1m00", "2m54", "12m05", "1h02"]
    assert all(len(str(duration(s))) == TIME_WIDTH for s in (13, 725, 3720))


def test_no_ad_text_said_with_its_reason_and_fetched_from_the_detail(databases, monkeypatch):
    """The offers of the fixture have no ad text; b keeps why. a: its page opened again (faked)."""
    from job_watch.offers.ad_text import AdFetch
    from job_watch.tui import detail
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    conn = storage.connect()
    conn.execute("UPDATE offers SET detail_note = 'title not found in the page', detail_tries = 2 WHERE key = 'b'")
    conn.commit()
    conn.close()
    fetched = []

    def fetch(offer_id, log=None):
        fetched.append(offer_id)
        conn = storage.connect()
        conn.execute("UPDATE offers SET description = 'Security engineer. You will protect.' WHERE rowid = ?",
                     (offer_id,))
        conn.commit()
        conn.close()
        return AdFetch(result="fetched", score=70, status="new")
    monkeypatch.setattr(detail, "fetch_ad_text", fetch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert "No ad text (title not found in the page, 2 tries)" in str(app.screen.query_one("#preview-text").render())
            await pilot.press("enter")
            await pilot.pause()
            screen = app.screen
            assert "No ad text (title not found in the page, 2 tries) · a: fetch it" in str(screen.query_one("#detail-ad").render())
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(fetched) == 1
            assert str(screen.query_one("#detail-progress").render()) == "✓ Ad text fetched, criteria asked on it: score 70."
            assert "Security engineer. You will protect." in str(screen.query_one("#detail-ad").render())
            assert "[a] Fetch ad text (Already stored)" in _actions(screen)
    asyncio.run(run())


def test_too_few_requirements_said_everywhere_and_the_page_read_again_from_the_detail(databases, monkeypatch):
    """b matched on 1 must requirement (faked): "1 req. only" in the table, the preview and the detail;
    a reads its page again (faked)."""
    from job_watch.offers.ad_text import AdFetch
    from job_watch.tui import detail
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    monkeypatch.setattr(data, "must_count", lambda offer: 1 if offer["key"] == "b" else 5)
    conn = storage.connect()
    conn.execute("UPDATE offers SET description = 'Others: Swiss Residence.' WHERE key = 'b'")
    conn.commit()
    conn.close()
    again = []
    monkeypatch.setattr(detail, "read_ad_again", lambda offer_id, log=None: (
        again.append(offer_id) or AdFetch(result="fetched", score=70, status="new"), ""))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert [(str(table.get_row_at(i)[1]), str(table.get_row_at(i)[4])) for i in range(2)] == \
                [("60% !", "Job [c]"), ("1 req. only", "Job [b]")]       # after the offers matched well
            await pilot.press("down")
            await pilot.pause()
            assert ("Only 1 must requirement in the ad: the percent is not a score (detail: [a] Read ad again)"
                    in str(app.screen.query_one("#preview-text").render()))
            await pilot.press("enter")
            await pilot.pause()
            screen = app.screen
            scores = str(screen.query_one("#detail-scores").render())
            assert "Match 1 req. only" in scores and "Only 1 must requirement in the ad" in scores
            assert "[a] Read ad again" in _actions(screen)
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(again) == 1
            assert str(screen.query_one("#detail-progress").render()) == \
                "✓ Ad text read again, criteria asked on it (score 70), matched again."
    asyncio.run(run())


def test_an_offer_rejected_by_the_criteria_is_never_matched_or_written(databases, monkeypatch):
    """The detail greys Match, CV and letter with the reason; Generate skips it with the same words."""
    from job_watch.tui import detail, runs
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=True, matched=True, rejected=True))
    items = [tui_data.QueueItem(id=7, company="Bank", title="Job [r]", matched=True, rejected=True),
             tui_data.QueueItem(id=8, company="Bank", title="Job [k]", matched=True)]
    monkeypatch.setattr(runs, "queue_items", lambda selection: items)
    written = []
    monkeypatch.setattr(runs, "generate_documents",
                        lambda offer_id, what, log=None, on_stage=None: written.append(offer_id) or
                        __import__("job_watch.application.run", fromlist=["Generation"]).Generation(folder="f"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            actions = _actions(app.screen)
            for label in ("Match", "CV", "Letter", "CV and letter"):
                assert f"] {label} (Rejected by the criteria)" in actions
            await pilot.press("m")
            await pilot.pause()
            assert [n.message for n in app._notifications] == ["Rejected by the criteria"]
            await pilot.press("escape", "5")
            await pilot.pause()
            screen = app.screen
            assert "1 matched, 0 not matched (Match first), 1 rejected by the criteria" in str(screen.query_one("#run-what").render())
            await pilot.press("v")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert written == [8]
            rows = [(str(screen.query_one("#run-results").get_row_at(i)[2]), str(screen.query_one("#run-results").get_row_at(i)[4]))
                    for i in range(2)]
            assert ("Job [r]", "Rejected by the criteria") in rows
            assert str(screen.query_one("#run-now").render()).endswith(", 1 rejected.")
    asyncio.run(run())


def test_palette_opens_the_files_edited_by_hand_in_the_editor(databases, monkeypatch, tmp_path):
    """Five commands; a missing file, no editor, a task running and a terminal that cannot hand over are
    said clearly; else the editor gets the path (the app suspended), the file is never read."""
    import contextlib
    from job_watch.tui import app as app_module
    from textual.app import SuspendNotSupported
    from job_watch.application.files import editable_files
    names = [f.name for f in editable_files()]
    assert names == ["Edit settings", "Edit profile", "Edit catalog", "Edit CV template", "Edit letter template"]
    profile = tmp_path / "profile.md"
    profile.write_text("never read by the app", encoding="utf-8")
    runs_ = []
    monkeypatch.setattr(app_module.subprocess, "run",
                        lambda args, check: runs_.append(args) or __import__("types").SimpleNamespace(returncode=0))
    monkeypatch.delenv("VISUAL", raising=False)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            titles = [c.title for c in app.get_system_commands(app.screen)]
            assert {"Edit settings (user_config.py)", "Edit profile (profile_example.md)",
                    "Edit CV template (CV.typ)"} <= set(titles)

            async def said():
                await pilot.pause()
                message = list(app._notifications)[-1].message
                app.clear_notifications()
                return message
            app.edit_file(tmp_path / "missing.md", "Your profile")
            assert (await said()).startswith("Missing file: ") and runs_ == []
            monkeypatch.delenv("EDITOR", raising=False)
            monkeypatch.setattr(app_module.shutil, "which", lambda name: None)
            app.edit_file(profile, "Your profile")
            assert (await said()).startswith("No editor found: install nano") and runs_ == []
            monkeypatch.setenv("EDITOR", "nano -w")
            app.edit_file(profile, "Your profile")                              # Pilot: no real terminal
            assert (await said()).startswith("This terminal cannot hand over to an editor") and runs_ == []
            monkeypatch.setattr(app, "suspend", contextlib.nullcontext)
            app.set_task("match", 3)
            app.edit_file(profile, "Your profile")
            assert (await said()).startswith("Wait for the task running to end") and runs_ == []
            app.set_task(None)
            app.edit_file(profile, "Your profile")
            assert runs_ == [["nano", "-w", str(profile)]] and (await said()).startswith("Done: ")
            monkeypatch.delenv("EDITOR")                                        # none set: nano, else vi
            for found, expected in (({"nano", "vi"}, "nano"), ({"vi"}, "vi")):
                monkeypatch.setattr(app_module.shutil, "which", lambda name, found=found: name if name in found else None)
                runs_.clear()
                app.edit_file(profile, "Your profile")
                assert runs_ == [[expected, str(profile)]]
                await said()
    asyncio.run(run())


def test_the_match_tab_says_too_few_requirements_as_the_offers_tab():
    from job_watch.matching.compare import Matching, Score
    from job_watch.matching.requirements import Extraction, Requirement
    from job_watch.matching.run import OfferRun
    from job_watch.tui.runs import result_cells

    def run(musts):
        requirements = [Requirement(quote="q", kind="must", category="skill", label=f"r{i}", options=[],
                                    min_years=None, level="") for i in range(musts)]
        return OfferRun(offer={"company": "Bank", "title": "Job"}, status="matched",
                        extraction=Extraction(requirements=requirements, dropped=[]),
                        matching=Matching(results=[], score=Score(percent=100.0, blocking=[])))
    app = JobWatchApp()
    assert str(result_cells(app, run(1))[0]) == "1 req. only"
    assert str(result_cells(app, run(3))[0]) == "100%"


# ---------- One format for every key: "[x] Action" ----------

KEY_FORMAT = re.compile(r"\[([a-z0-9]|[A-Z]+(\+[A-Z0-9]+)*)\]")


@pytest.mark.parametrize("key, label", [("x", "[x]"), ("1", "[1]"), ("escape", "[ESC]"), ("enter", "[ENTER]"),
                                        ("space", "[SPACE]"), ("ctrl+p", "[CTRL+P]"), ("ctrl+a", "[CTRL+A]"),
                                        ("down", "[DOWN]")])
def test_a_letter_in_lower_case_a_special_key_in_capitals(key, label):
    from job_watch.tui.format import key_label
    assert key_label(key) == label and KEY_FORMAT.fullmatch(label)


def _footer(screen) -> list[tuple[str, bool]]:
    """The keys of a footer as drawn ("[x] Dismiss/restore"), and whether each one is greyed."""
    from textual.widgets._footer import FooterKey
    return [(str(key.render()).strip(), key.has_class("-disabled")) for key in screen.query(FooterKey)]


def _check_footer(screen) -> list[tuple[str, bool]]:
    keys = _footer(screen)
    assert keys, f"no footer on {type(screen).__name__}"
    for text, _greyed in keys:
        shown_key, _, action = text.partition(" ")
        assert KEY_FORMAT.fullmatch(shown_key) and action and action[0].isupper(), text
        assert "^" not in text and "⏎" not in text and "escape" not in text, text
    assert keys[-1] == ("[CTRL+P] Settings", False)                             # the palette, at the right
    return keys


def test_every_footer_writes_its_keys_as_key_then_action(databases):
    """Every screen: tabs, detail, forms, quotas, and the footer under the open palette; a greyed key
    keeps the format."""
    from textual.command import CommandPalette

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            assert _check_footer(app.screen) == [("[q] Quit", False), ("[CTRL+P] Settings", False)]    # Home
            await pilot.press("2")
            await pilot.pause()
            offers = [text for text, _ in _check_footer(app.screen)]
            assert offers[:6] == ["[ENTER] Open", "[l] Open link", "[SPACE] Select", "[x] Dismiss/restore",
                                  "[f] Filter", "[p] Preview"]
            await pilot.press("enter")                                           # the detail
            await pilot.pause()
            detail = [text for text, _ in _check_footer(app.screen)]
            assert detail[0] == "[ESC] Back"
            assert all(KEY_FORMAT.fullmatch(key) for key in re.findall(r"\[[^\]]*\]", _actions(app.screen)))
            await pilot.press("escape", "3")                                     # Collect, then its forms
            await pilot.pause()
            assert "[c] Collect" in [text for text, _ in _check_footer(app.screen)]
            await pilot.press("o")
            await pilot.pause()
            assert ("[ESC] Clear search / back", False) in _footer(app.screen)
            assert all(KEY_FORMAT.fullmatch(key) for key in
                       re.findall(r"\[[^\]]*\]", str(app.screen.query_one("#companies-help").render())))
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("a")
            await pilot.pause()
            assert ("[ESC] Back", False) in _footer(app.screen)
            assert str(app.screen.query_one("#add-help").render()) == "[ENTER] Check · [ESC] Back"
            await pilot.press("escape", "4")                                     # Match
            await pilot.pause()
            assert "[m] Match" in [text for text, _ in _check_footer(app.screen)]
            await pilot.press("5")                                               # Generate: keys greyed
            await pilot.pause()
            generate = _check_footer(app.screen)
            assert ("[b] CV and letter", True) in generate and ("[v] CV only", True) in generate
            app.show_quotas()                                                    # Gemini quotas
            await pilot.pause()
            assert ("[ESC] Back", False) in _footer(app.screen)
            await pilot.press("escape", "ctrl+p")                                # the palette open
            await pilot.pause()
            assert isinstance(app.screen, CommandPalette)
            _check_footer(app.screen_stack[-2])
    asyncio.run(run())


def test_the_tab_bar_writes_each_number_as_a_key_and_underlines_the_active_tab(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            active = app.screen.query_one("#tab-offers")
            assert str(active.render()) == "[2] Offers" and active.has_class("-active")
            assert active.styles.text_style.underline
    asyncio.run(run())
