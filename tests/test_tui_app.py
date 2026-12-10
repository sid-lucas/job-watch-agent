"""The terminal app as a whole: home numbers, tabs, themes, layout, the palette (quotas, files edited
by hand), one long task at a time, the Gemini badge, and one format for every key."""
import asyncio
import json
import re
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import ANY

import pytest
from textual.widgets import Footer

from job_watch import config
from job_watch.offers import storage
from job_watch.tui import data
from job_watch.tui import app as tui_app
from job_watch.tui import table as tui_table
from job_watch.tui import tabs as tui_tabs
from job_watch.tui import collect as tui_collect
from job_watch.tui import match as tui_match
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import tone
from job_watch.tui.format import age, when
from job_watch.tui.table import SPINNER
from tests.tui_helpers import (
    _offer, _all_themes, active_tab, _fake_match, _match, _collect, _fake_graph, has_color, _actions,
    KEY_FORMAT, GATE_SECONDS, _footer, _check_footer, _wait_until)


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
    assert [(r.title, r.label, r.musts) for r in rows] == [("Job [c]", "Check", 5), ("Job [b]", "Check", 1),
                                                           ("Job [a]", None, None)]
    assert data.home_numbers().best is None                 # Check: never the best match


def test_offers_sorted_by_label_then_percent_and_the_best_match_is_apply_or_long_shot(databases, monkeypatch):
    from job_watch.matching import store
    monkeypatch.setattr(data, "must_count", lambda offer: 5)
    store.save("Bank", "a", {}, "m", "p", 90.0, ["German B2: missing"])          # Check, whatever its percent
    rows = data.offer_rows()
    assert [(r.title, r.label, r.match) for r in rows] == [("Job [b]", "Apply", 80.0), ("Job [a]", "Check", 90.0),
                                                           ("Job [c]", "Check", 60.0)]
    assert data.home_numbers().best.title == "Job [b]"
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 85)                          # user_config.toml, [match_labels]
    assert data.offer_rows()[0].label == "Long shot" and data.home_numbers().best.title == "Job [b]"


def test_a_not_eligible_offer_comes_last_with_its_reason_and_no_percent(databases, monkeypatch):
    from job_watch.matching import store
    from job_watch.tui.table import match_cell
    monkeypatch.setattr(data, "must_count", lambda offer: 5)
    store.save("Bank", "a", {}, "m", "p", 95.0, [], None, ['master degree asked, bachelor in the profile: "q"'])
    rows = data.offer_rows()
    assert [(r.title, r.label) for r in rows] == [("Job [b]", "Apply"), ("Job [c]", "Check"), ("Job [a]", "Not eligible")]
    assert str(match_cell(JobWatchApp(), 95.0, [], 5, rows[2].excluded)) == "Not eligible"
    assert data.preview(rows[2].id).excluded == ['master degree asked, bachelor in the profile: "q"']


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
            assert "To do\n" in home and "Apply 80%" in home and "Job [b] @ Bank" in home
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert table.row_count == 3 and [str(c).strip() for c in table.get_row_at(0)][:6] == [
                "●", "Apply", "80%", "40", "Bank", "Job [b]"]
            assert [str(c) for c in table.get_row_at(1)[1:3]] == ["Check", "60% !"]      # blocking gap: Check
            assert str(table.get_row_at(1)[6]) == age("2026-11-28")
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


def test_no_color_is_written_in_the_app_code():
    """Colors come from the theme variables only (the app and its Home and Offers tabs)."""
    folder = Path(tui_app.__file__).parent
    source = "\n".join((folder / name).read_text(encoding="utf-8") for name in ("app.py", "home.py", "offers.py", "editor.py"))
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
    assert json.loads(config.UI_SETTINGS_PATH.read_text()) == {"theme": "nord", "version": 1, "visit": ANY}
    asyncio.run(run("nord"))


def test_an_unknown_or_broken_saved_theme_falls_back_to_the_default(databases):
    config.UI_SETTINGS_PATH.write_text("{broken", encoding="utf-8")
    assert tui_app.saved_theme({"tokyo-night", "nord"}) == "tokyo-night"
    config.UI_SETTINGS_PATH.write_text('{"theme": "nope"}', encoding="utf-8")
    assert tui_app.saved_theme({"tokyo-night", "nord"}) == "tokyo-night"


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
            assert app.theme == theme and "To do\n" in str(app.screen.query_one("#numbers").render())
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
    assert json.loads(config.UI_SETTINGS_PATH.read_text()) == {"theme": other, "version": 1, "visit": ANY}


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
    from job_watch.tui import home
    real = home.tone
    monkeypatch.setattr(home, "tone", lambda app, name, fallback="": "not_a_color" if app.theme == "nord"
                        else real(app, name, fallback))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            assert app.theme == "tokyo-night" and app.screen.query("#numbers")
    asyncio.run(run())


def test_text_widths_keep_the_other_columns_visible():
    assert tui_table.text_widths(200, [6, 5, 12, 26], [20, 45]) == [20, 45]           # wide: wanted widths
    company, title = tui_table.text_widths(80, [6, 5, 12, 26], [20, 45])
    assert company < 20 and title < 45 and (6 + 5 + 12 + 26) + company + title + 6 * 2 <= 80
    assert tui_table.text_widths(10, [6, 5, 12, 26], [20, 45]) == [1, 1]               # never below 1
    widths = tui_table.text_widths(70, [6, 4], [20, 45, 40])                          # three text columns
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
            assert [str(c.label) for c in table.columns.values()] == [" ", "Label ▾", "Match", "Score", "Company",
                                                                     "Title", "Age"]
            widths = [c.width for c in table.columns.values()]
            assert sum(widths) + 2 * table.cell_padding * len(widths) <= table.available()
            assert widths[4] <= 20 and widths[5] <= 45
            assert widths[6] == max(len("Age"), *(len(str(table.get_row_at(i)[6])) for i in range(table.row_count)))  # whole ages
            row = [str(c) for c in table.get_row_at(table.get_row_index("6"))]
            assert row[4].endswith("…") and len(row[4]) == widths[4] and "Very"[:widths[4] - 1] in row[4]
            assert row[5].endswith("…") and len(row[5]) == widths[5]
            if width == 160:
                assert widths[4:6] == [20, 45]
    asyncio.run(run())


@pytest.mark.parametrize("days, text", [(-2, "today"), (0, "today"), (1, "1d"), (13, "13d"), (14, "2w"), (59, "8w"),
                                        (60, "2mo"), (364, "12mo"), (365, "1y"), (800, "2y")])
def test_the_age_of_an_offer_in_at_most_5_characters(days, text):
    today = date(2026, 12, 7)
    assert age((today - timedelta(days=days)).isoformat(), today=today) == text and len(text) <= 5
    assert age("") == age("not a date") == "-"


def test_main_py_and_job_watch_without_command_open_the_terminal_app(monkeypatch):
    import main
    from job_watch import cli
    assert main.main is cli.main
    opened = []
    monkeypatch.setattr(tui_app, "main", lambda: opened.append(True))
    cli.main([])
    assert opened == [True]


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
            storage.save_offers([_offer("f", "Shop", 70, "2026-11-30")])         # e.g. a collection meanwhile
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
                mode = tui_tabs.TABS[int(key) - 1][0]
                assert app.current_mode == mode and active_tab(app) == mode
            await pilot.click("#tab-offers")                                    # a click: the same
            await pilot.pause()
            assert app.current_mode == "offers" and active_tab(app) == "offers"
    asyncio.run(run())


@pytest.mark.parametrize("size", [(120, 30), (80, 12), (200, 60), (60, 8), (100, 45)])
def test_the_screen_never_scrolls_only_the_table_does(databases, size):
    """Header, tab bar, body and footer fit the terminal height exactly on every tab; on Offers the
    table takes the rest of the height and scrolls by itself."""
    storage.save_offers([_offer(f"x{i}", f"Firm {i}", 30 + i % 50, "2026-11-30") for i in range(80)])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            for key, (mode, _label) in enumerate(tui_tabs.TABS, 1):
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


def test_every_key_of_the_offers_footer_fits_120_columns_before_the_settings(databases):
    from textual.widgets._footer import FooterKey

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            keys = list(app.screen.query(FooterKey))
            settings = next(k for k in keys if k.has_class("-command-palette"))
            assert [k.key for k in keys if k is not settings][-1] == "q"
            assert all(k.region.right <= settings.region.x for k in keys if k is not settings)
    asyncio.run(run())


def test_one_long_task_at_a_time_in_the_whole_app(databases, three_waiting, monkeypatch):
    import threading
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
    graph, _seen = _fake_graph(gate)
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 4)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("r")
            assert await _wait_until(pilot, holding.is_set)
            match = await _match(app, pilot)
            assert app.task == "collect" and match.check_action("match", ()) is None
            assert match.check_action("stop", ()) is None                       # not its task
            await pilot.press("r")
            assert not match.running                                            # nothing started
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.task is None and match.check_action("match", ()) is True
            assert not collect.running
    asyncio.run(run())


def test_a_blocked_action_is_greyed_explained_and_notified_and_the_task_bar_shows_the_task(databases, three_waiting, monkeypatch):
    import threading
    from textual.widgets._footer import FooterKey
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
    graph, _seen = _fake_graph(gate)
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 4)
    reason = "A collect is running — wait for it or stop it in Collect"

    def footer_key(app, key):
        return next(k for k in app.screen.query(FooterKey) if k.key == key)

    def label_color(app, key):
        return footer_key(app, key).get_component_rich_style("footer-key--description").color

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            match = await _match(app, pilot)
            enabled = label_color(app, "r")
            assert not match.query_one("#run-blocked").display and str(app.screen.query_one("#task-bar").render()) == ""
            await _collect(app, pilot)
            await pilot.press("r")
            assert await _wait_until(pilot, holding.is_set)
            for key in "12345":                                                  # the task bar on every tab
                await pilot.press(key)
                await _wait_until(pilot, lambda: str(app.screen.query_one("#task-bar").render())[1:] == " Collecting… 1/4")
                bar = str(app.screen.query_one("#task-bar").render())
                assert bar[0] in SPINNER and bar[1:] == " Collecting… 1/4", key
            match = await _match(app, pilot)
            key = footer_key(app, "r")
            assert key.has_class("-disabled") and label_color(app, "r") != enabled       # visibly greyed
            blocked = match.query_one("#run-blocked")
            assert blocked.display and str(blocked.render()) == reason                   # the reason in clear
            assert tone(app, "warning").lower() in str(blocked.render().spans[0].style).lower()  # theme warning
            await pilot.press("r")
            await pilot.pause()
            assert not match.running and [n.message for n in app._notifications] == [reason]    # said again
            collect = await _collect(app, pilot)
            assert not collect.query_one("#run-blocked").display                 # its own task: no reason
            await _match(app, pilot)
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert not match.query_one("#run-blocked").display                   # updated at once in Match
            assert not footer_key(app, "r").has_class("-disabled") and label_color(app, "r") == enabled
            assert str(app.screen.query_one("#task-bar").render()) == ""
    asyncio.run(run())


def test_the_gemini_badge_shows_the_first_model_with_quota_of_the_tab_chain(databases, three_waiting, monkeypatch):
    from job_watch import quota
    monkeypatch.setattr(config, "PUBLIC_CHAIN", [("gemini", "gemini-a-flash-lite", True), ("gemini", "gemini-b", True),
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
    monkeypatch.setattr(tui_match, "match_with_profile", fake_match)

    def badge(app):
        return app.screen.query_one("#gemini-badge")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", config.PUBLIC_CHAIN)   # Generate: the letter chain
            for key in "1235":                                                   # PUBLIC_CHAIN...
                await pilot.press(key)
                await pilot.pause()
                assert str(badge(app).render()) == "Gemini a-lite 400/500"
            assert has_color(app, badge(app), "warning")                         # 80 % and more
            await _match(app, pilot)                                             # ...Match: its own chain
            assert str(badge(app).render()) == "Gemini b 19/20" and has_color(app, badge(app), "warning")
            await pilot.press("r")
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
    monkeypatch.setattr(config, "PUBLIC_CHAIN", [("gemini", "gemini-a", True), ("gemini", "gemini-c", True)])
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
    monkeypatch.setattr(config, "PUBLIC_CHAIN", [("ollama", "qwen3:8b", True)])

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
            await _wait_until(pilot, lambda: table.scroll_y == table.max_scroll_y)  # followed at the next refresh
            assert table.scroll_y == table.max_scroll_y and table.row_count == 42
    asyncio.run(run())


def test_times_have_their_unit_and_are_never_cut():
    from job_watch.tui.run_base import TIME_WIDTH, duration
    assert [str(duration(s)).strip() for s in (0, 13, 59.6, 174, 725, 3720)] == ["0s", "13s", "1m00", "2m54", "12m05", "1h02"]
    assert all(len(str(duration(s))) == TIME_WIDTH for s in (13, 725, 3720))


def test_palette_opens_the_files_edited_by_hand_in_the_editor(databases, monkeypatch, tmp_path):
    """Six commands; a missing file, no editor, a task running and a terminal that cannot hand over are
    said clearly; else the editor gets the path (the app suspended), the file is never read."""
    import contextlib
    from job_watch.tui import editor as app_module
    from textual.app import SuspendNotSupported
    from job_watch.application.files import editable_files
    names = [f.name for f in editable_files()]
    assert names == ["Edit settings", "Edit criteria", "Edit profile", "Edit catalog", "Edit CV template",
                     "Edit letter template"]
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
            assert {"Edit settings (settings.toml)", "Edit criteria (criteria.toml)", "Edit profile (profile_example.md)",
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


@pytest.mark.parametrize("key, label", [("x", "[x]"), ("1", "[1]"), ("escape", "[ESC]"), ("enter", "[ENTER]"),
                                        ("space", "[SPACE]"), ("ctrl+p", "[CTRL+P]"), ("ctrl+a", "[CTRL+A]"),
                                        ("down", "[DOWN]")])
def test_a_letter_in_lower_case_a_special_key_in_capitals(key, label):
    from job_watch.tui.format import key_label
    assert key_label(key) == label and KEY_FORMAT.fullmatch(label)


def test_every_footer_writes_its_keys_as_key_then_action(databases):
    """Every screen: tabs, detail, forms, quotas, and the footer under the open palette; a greyed key
    keeps the format."""
    from textual.command import CommandPalette

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            assert _check_footer(app.screen) == [("[?] Keys", False), ("[q] Quit", False), ("[CTRL+P] Settings", False)]
            await pilot.press("2")
            await pilot.pause()
            offers = [text for text, _ in _check_footer(app.screen)]
            assert offers == ["[ENTER] Open", "[SPACE] Select", "[h] Hide", "[l] Link", "[f] Display",
                              "[p] Preview", "[c] Links", "[?] Keys", "[q] Quit", "[CTRL+P] Settings"]
            await pilot.press("enter")                                           # the detail
            await pilot.pause()
            detail = [text for text, _ in _check_footer(app.screen)]
            assert detail[:2] == ["[a] Fetch ad text", "[s] Score"] and "[v][t][b] CV, letter, both" in detail
            assert detail[-4:] == ["[ESC] Back", "[?] Keys", "[q] Quit", "[CTRL+P] Settings"]
            assert all(KEY_FORMAT.fullmatch(key) for key in re.findall(r"\[[^\]]*\]", _actions(app.screen)))
            await pilot.press("escape", "3")                                     # Collect, then its forms
            await pilot.pause()
            collect = [text for text, _ in _check_footer(app.screen)]
            assert collect == ["[r] Run", "[R] Run, re-read all", "[f] Sources", "[n] Add company", "[c] Check links",
                               "[x] Stop after this one", "[?] Keys", "[q] Quit", "[CTRL+P] Settings"]
            await pilot.press("f")
            await pilot.pause()
            assert ("[ESC] Clear search / back", False) in _footer(app.screen)
            assert all(KEY_FORMAT.fullmatch(key) for key in
                       re.findall(r"\[[^\]]*\]", str(app.screen.query_one("#companies-help").render())))
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("R")                                               # the yes / no question
            await pilot.pause()
            assert [text for text, _ in _footer(app.screen)][:3] == ["[y] Yes", "[n] No", "[ESC] Back"]
            await pilot.press("n")
            await pilot.pause()
            await pilot.press("n")
            await pilot.pause()
            assert ("[ESC] Back", False) in _footer(app.screen)
            assert str(app.screen.query_one("#add-help").render()) == "[ENTER] Check · [ESC] Back"
            await pilot.press("escape", "4")                                     # Match
            await pilot.pause()
            assert "[r] Run" in [text for text, _ in _check_footer(app.screen)]
            await pilot.press("5")                                               # Generate: keys greyed
            await pilot.pause()
            generate = _check_footer(app.screen)
            assert ("[v][t][b] CV, letter, both", True) in generate
            app.show_quotas()                                                    # Gemini quotas
            await pilot.pause()
            assert ("[ESC] Back", False) in _footer(app.screen)
            await pilot.press("escape", "ctrl+p")                                # the palette open
            await pilot.pause()
            assert isinstance(app.screen, CommandPalette)
            _check_footer(app.screen_stack[-2])
    asyncio.run(run())


def test_question_mark_shows_then_hides_the_keys_of_the_screen(databases):
    from textual.widgets import HelpPanel

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("3", "question_mark")
            await pilot.pause()
            panel = app.screen.query_one(HelpPanel)
            keys = panel.query_one("#keys-help")
            await pilot.pause()
            from rich.console import Console
            console = Console(width=200)
            with console.capture() as captured:
                for widget in keys.walk_children():
                    console.print(widget.render())
            shown = captured.get()
            assert "Run, re-read all" in shown and "[R]" in shown
            await pilot.press("question_mark")
            await pilot.pause()
            assert not app.screen.query(HelpPanel)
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


def test_the_app_says_when_the_local_model_answers_in_place_of_gemini(databases):
    from job_watch import llm, quota

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            badge, bar = app.screen.query_one("#gemini-badge"), app.screen.query_one("#task-bar")
            app.set_task("collect", 3)
            llm.gemini_off("key")
            llm.local_takes_over("gemma4:12b")
            for _ in range(2):
                app.tell_local()
            await pilot.pause()
            badge.draw()
            bar.draw()
            assert str(badge.render()) == "Local, no Gemini" and has_color(app, badge, "warning")
            assert "Collecting… 0/3  local model (Gemini key refused), slow" in str(bar.render())
            assert [n.message for n in app._notifications] == \
                ["Gemini key refused: the local model gemma4:12b answers instead, slower."]      # once
            quota.gemini_answered()
            badge.draw()
            assert str(badge.render()).startswith("Gemini ")
            app.set_task(None)
            app.setup["gemini"] = app.setup["gemini"].model_copy(update={"ok": False})
            badge.draw()
            assert str(badge.render()) == "Local, no Gemini"                     # the check of the key failed
    asyncio.run(run())


def test_the_ui_settings_keep_each_value_with_a_version_and_unknown_keys(databases):
    from job_watch.tui.ui_settings import read_ui, save_ui, ui_problem
    assert read_ui() == {} and ui_problem() == ""                              # no file yet: no problem
    config.UI_SETTINGS_PATH.write_text('{"later": {"x": 1}, "version": 7}', encoding="utf-8")
    save_ui("theme", "nord")
    save_ui("collect", {"rss": False})
    assert read_ui() == {"later": {"x": 1}, "version": 1, "theme": "nord", "collect": {"rss": False}}
    assert [p.name for p in config.UI_SETTINGS_PATH.parent.iterdir() if p.name.endswith(".tmp")] == []


def test_a_corrupt_ui_settings_file_gives_the_defaults_says_it_once_and_is_written_again(databases):
    from job_watch.tui.ui_settings import read_ui, ui_problem
    config.UI_SETTINGS_PATH.write_text("{broken", encoding="utf-8")
    assert read_ui() == {} and ui_problem() == "not valid JSON"

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            assert app.theme == config.UI_THEME_DEFAULT
            assert [n.message for n in app._notifications] == [
                "ui_settings.json not valid JSON: default display and sources used; the next change writes it again."]
            app.theme = "nord"
            await pilot.pause()
    asyncio.run(run())
    assert ui_problem() == "" and read_ui() == {"theme": "nord", "version": 1}
    config.UI_SETTINGS_PATH.write_text("[1, 2]", encoding="utf-8")
    assert ui_problem() == "not a JSON object"


def test_the_kie_badge_shows_the_spend_of_today_only_when_kie_is_configured(databases, monkeypatch, tmp_path):
    from job_watch import llm, quota
    monkeypatch.setattr(config, "KIE_USAGE_PATH", tmp_path / "kie_usage.json")

    async def run(expected: str | None):
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            badge = app.screen.query_one("#kie-badge")
            assert badge.display == (expected is not None)
            if expected:
                assert str(badge.render()) == expected
    asyncio.run(run(None))                                                      # no KIE_API_KEY: hidden
    monkeypatch.setenv("KIE_API_KEY", "key-of-the-tests")
    monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 1.0)
    monkeypatch.setattr(llm, "kie_client_installed", lambda: True)
    quota.record_kie(0.42, 1000, 100)
    asyncio.run(run("Kie 0.42/1.00 $"))
