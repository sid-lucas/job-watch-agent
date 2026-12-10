"""The Offers tab: the table, the preview, the statuses and the filter, the selection for Generate,
and the offer detail with its actions."""
import asyncio

import pytest

from job_watch import config
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.tui import data
from job_watch.tui import data as tui_data
from job_watch.tui import generate as tui_generate
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import tone
from job_watch.tui.table import SPINNER
from tests.tui_helpers import EVERY_STATUS, GATE_SECONDS, _frames, _offer, _set_filter, _wait_until, active_tab, _match, LONG_LINK, _matched, _actions


def test_offers_says_its_filter_its_sort_and_what_it_shows_by_label(databases, monkeypatch):
    """5 offers stored: 3 kept with a score of at least 20 (b Apply, c Check, a not matched)."""
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert str(app.screen.query_one("#view-line").render()) == "Filter: default [f] · Sort: label ▾ [o]"
            assert str(app.screen.query_one("#count").render()) == "3 of 3 offers · 1 Apply · 1 Check · 1 Not matched · 3 new"
            monkeypatch.setattr(config, "MIN_SCORE", 45)
            await pilot.press("1", "2")                                          # read again when shown
            await pilot.pause()
            assert str(app.screen.query_one("#count").render()) == "1 of 1 offer · 1 Not matched · 1 new"
    asyncio.run(run())


def test_the_label_column_is_colored_and_the_match_column_marks_gaps_and_matches_to_redo(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert [str(c.label) for c in table.ordered_columns] == [" ", "Label ▾", "Match", "Score", "Company",
                                                                     "Title", "Age"]
            rows = [[str(cell) for cell in table.get_row_at(i)[1:3]] for i in range(table.row_count)]
            assert rows == [["Apply", "80%"], ["Check", "60% !"], ["-", "-"]]
            assert table.get_row_at(0)[1].style == tone(app, "success") and table.get_row_at(1)[1].style == tone(app, "warning")
            app.screen.rows = {}
            row = next(r for r in data.offer_rows() if r.title == "Job [b]").model_copy(update={"redo": True})
            assert str(app.screen.cells(row)[2]) == "80% ↻"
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
            assert app.screen.query_one("#offers").row_count == 1                # Not eligible: out of the default filter
            await _set_filter(pilot, app, labels=["Not eligible", "Not matched"])
            text = str(app.screen.query_one("#preview-text").render())
            assert text.startswith(long_title + "\nBank · Geneva · career_site\nNew: not opened yet\n"
                                   "No CV or letter yet\nFirst seen 30 Nov 2026")                   # in full
            assert "Score 90   Match Not eligible" in text and "must 1 covered, 0 partial, 0 missing" in text
            assert f'✗ senior position (title): "{long_title}"' in text           # the reason, with the quote
            assert str(app.screen.query_one("#preview-link").render()) == "https://bank.example/jobs/a"   # its own line
            await pilot.press("down")                                            # the selection moves
            await pilot.pause()
            text = str(app.screen.query_one("#preview-text").render())
            assert text.startswith("Job [b]\nWatch") and "Match -" in text
            assert "Requirements: not matched yet (Match tab)" in text
    asyncio.run(run())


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
            assert scores[3].startswith("Match Apply 75%")
            assert scores[4] == "  75% = requirements 100% (1 of 1 covered) + role fit 50% (role unknown)."   # why
            assert scores[5:] == ["  Requirements 100% · weight 0.5", "  Role fit 50% (role unknown) · weight 0.5",
                                  "  Signals none found", "  Years none asked above the profile that count",
                                  "  Confidence 1 must requirements, 1 at least",
                                  "  Ad not whole (cut, or a summary): some requirements may be missing"]
            requirements = str(screen.query_one("#detail-requirements").render()).splitlines()
            assert requirements[0] == "Requirements"
            assert requirements[1].startswith("must  covered  Python  — L18 ")              # verdict and proof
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
        return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[5])) for i in range(table.row_count)]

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
            await pilot.press("down", "h")                                       # hide c
            await pilot.pause()
            assert marks(table) == [("", "Job [b]"), ("●", "Job [a]")]          # gone from the default filter
            assert table.cursor_row == 1 and app._notifications
            assert str(offers.query_one("#count").render()) == "2 of 3 offers · 1 Apply · 1 Not matched · 1 new"
            await _set_filter(pilot, app, statuses=["dismissed"])                # the hidden ones
            assert marks(table) == [("", "Job [c]")]                             # hidden: no longer new
            assert str(table.get_row_at(0)[1]) == "Check" and table.get_row_at(0)[1].style == tone(
                app, "foreground-muted", "dim")                                  # greyed, no label colors
            assert "Hidden ([h] Hide/restore)" in str(offers.query_one("#preview-text").render())
            assert str(offers.query_one("#view-line").render()).startswith("Filter: Hidden [f]")
            await _set_filter(pilot, app, statuses=["closed"])                   # the closed ones: none
            assert marks(table) == []
            await _set_filter(pilot, app, statuses=EVERY_STATUS)                 # all
            assert [m[1] for m in marks(table)] == ["Job [b]", "Job [c]", "Job [a]"]
            await pilot.press("down", "h")                                       # restore c: seen
            await pilot.pause()
            await _set_filter(pilot, app)                                        # the default again
            assert marks(table) == [("", "Job [b]"), ("", "Job [c]"), ("●", "Job [a]")]
            await pilot.press("1")
            await pilot.pause()
            assert "By status         1 new · 2 seen · 0 hidden · 0 closed" in \
                str(app.screen.query_one("#numbers").render())
    asyncio.run(run())


def test_hide_from_the_detail_and_an_opened_hidden_offer_stays_hidden(databases):
    from job_watch.tui import data as tui_data

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            await pilot.press("h")
            await pilot.pause()
            assert "Hidden ([h] Hide/restore)" in str(app.screen.query_one("#detail-head").render())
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
            titles = [str(table.get_row_at(i)[5]) for i in range(table.row_count)]
            assert titles == ["Job [b]", "Job [c] ✓", "Job [a]"]                 # a ✓ after the title
            assert table.get_row_at(1)[5].spans[-1].style == tone(app, "success")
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


def test_detail_actions_in_the_order_of_their_steps_greyed_with_the_reason(databases, monkeypatch):
    """The offers of the fixture are not scored (no answers to the current questions), not matched; the
    first one shown gets an ad text (without one, Match says "No ad text": the test below)."""
    from job_watch.tui import detail
    conn = storage.connect()
    with conn:
        conn.execute("UPDATE offers SET description = 'Strong Python skills.' WHERE key = 'b'")
    conn.close()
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
            assert _actions(screen) == ("Actions   [a] Fetch ad text (Already stored)  [s] Score  [m] Match (Score first)  "
                                        "[v] CV (Match first)  "
                                        "[t] Letter (Match first)  [b] CV and letter (Match first)  [c] Check link")
            assert screen.check_action("act", ("score",)) is True and screen.check_action("act", ("cv",)) is None
            await pilot.press("v")                                               # greyed: said, nothing runs
            await pilot.pause()
            assert [n.message for n in app._notifications] == ["Match first"]
            await pilot.press("s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert scored and str(screen.query_one("#detail-progress").render()) == "✓ Scored."
            assert _actions(screen).startswith("Actions   [a] Fetch ad text (Already stored)  [s] Score (Already scored)  "
                                               "[m] Match  [v] CV (Match first)")
            assert app.task is None
    asyncio.run(run())


def test_a_generation_from_the_detail_is_the_task_of_the_app(monkeypatch, tmp_path):
    import threading
    from job_watch.application.run import Generation
    from job_watch.tui import detail
    _matched(monkeypatch, tmp_path)                                              # the offer matched, not scored
    holding, release, asked = threading.Event(), threading.Event(), []

    def generate(offer_id, what, log=None):
        asked.append(what)
        log("CV: local call started")
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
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
            assert await _wait_until(pilot, holding.is_set)
            await _wait_until(pilot, lambda: str(screen.query_one("#detail-progress").render())[2:] == "CV: local call started")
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


def test_c_cancels_the_action_of_the_detail_at_its_next_safe_point(monkeypatch, tmp_path):
    """c is shown only while an action of the detail runs; the action stops at the next safe point
    (stopping.check), and the detail says what that means."""
    import time
    from job_watch import stopping
    from job_watch.tui import detail
    _matched(monkeypatch, tmp_path)
    started = []

    def generate(offer_id, what, log=None):
        started.append(what)
        deadline = time.monotonic() + GATE_SECONDS
        while time.monotonic() < deadline:
            stopping.check()                                # a safe point: before a model call
            time.sleep(0.01)
        pytest.fail("never cancelled")
    monkeypatch.setattr(detail, "generate_documents", generate)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            screen = app.screen
            assert screen.check_action("cancel", ()) is False                    # nothing runs: hidden
            await pilot.press("b")
            assert await _wait_until(pilot, lambda: started)
            assert screen.check_action("cancel", ()) is True and screen.active_bindings["x"].binding.description == "Cancel"
            await pilot.press("x")
            assert screen.check_action("cancel", ()) is False                    # asked once
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#detail-progress").render()) == \
                "Cancelled: the step in progress was not written (the steps finished before are kept)."
            assert app.task is None and not screen.running
    asyncio.run(run())


def test_a_generation_for_an_offer_not_matched_writes_nothing(databases, monkeypatch, tmp_path):
    from job_watch.application.run import generate
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    assert generate(10_000, "cv").failure == "this offer is no longer stored"
    offer_id = data.offer_rows()[0].id
    assert generate(offer_id, "cv").failure == "Match first (not matched yet)"
    assert not (tmp_path / "applications").exists()


def test_the_folder_of_the_documents_once_short_and_d_opens_it(databases, monkeypatch, tmp_path):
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
            assert "CV generated: applications/2026-12-01_watch_job ([d] to open)" in head
            assert str(tmp_path) not in head and head.count("applications/") == 1   # once, short
            assert screen.check_action("open_folder", ()) is True
            await pilot.press("d")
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
            assert str(offers.query_one("#count").render()).endswith("3 new · 1 selected")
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
    from job_watch.tui import detail
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    holding, release = threading.Event(), threading.Event()

    def match(offer_id, log=None):
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
        store.save("Bank", "a", {}, "m", "p", 70.0, [])                         # the offer a matched
        return ""
    monkeypatch.setattr(detail, "match_offer", match)
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=True, matched=False))
    conn = storage.connect()                                                     # an ad text: a can be matched
    with conn:
        conn.execute("UPDATE offers SET description = 'Strong Python skills.' WHERE key = 'a'")
    conn.close()

    def row_of(table, title):
        return next(i for i in range(table.row_count) if str(table.get_row_at(i)[5]) == title)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            table.move_cursor(row=row_of(table, "Job [a]"))                      # a: not matched ("-")
            await pilot.press("enter", "m")
            assert await _wait_until(pilot, holding.is_set)
            await pilot.press("escape")                                          # back to the table meanwhile
            frames = await _frames(pilot, lambda: str(table.get_row_at(row_of(table, "Job [a]"))[2]))  # Match column
            assert frames <= set(SPINNER) and len(frames) > 1                    # it turns, in place of "-"
            state = str(offers.query_one("#preview-working").render())
            assert any(state == f"Match: {frame} running…" for frame in SPINNER)  # the preview: its state line
            assert "Match …" in str(offers.query_one("#preview-text").render())   # the rest drawn once
            await pilot.press("space")                                           # still ticked meanwhile
            await _wait_until(pilot, lambda: str(table.get_row_at(row_of(table, "Job [a]"))[0]).startswith("✓"))
            row = row_of(table, "Job [a]")
            assert str(table.get_row_at(row)[0]).startswith("✓") and str(table.get_row_at(row)[2]) in SPINNER
            release.set()
            await _wait_until(pilot, lambda: not app.working)                    # the detail is closed: its
            await pilot.pause()                                                  # worker is no longer awaited
            row = row_of(table, "Job [a]")
            assert [str(c) for c in table.get_row_at(row)[1:3]] == ["Apply", "70%"] and app.working == {}  # read again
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
            await _wait_until(pilot, lambda: str(table.get_row_at(60)[5])[-1] in SPINNER)
            assert str(table.get_row_at(60)[5])[-1] in SPINNER                   # the mark after the title turns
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
            await _set_filter(pilot, app, statuses=EVERY_STATUS)                 # every status: a rebuild, once
            assert len(builds) == built + 1 and batches                          # in one rendering
            built = len(builds)
            await pilot.press("h")                                               # hidden, still shown
            await pilot.pause()
            assert len(builds) == built and table.get_row_at(31)[1].style == tone(
                app, "foreground-muted", "dim")                                  # its row in place, greyed
            await _set_filter(pilot, app)                                        # the default filter
            built, rows = len(builds), table.row_count
            await pilot.press("h")                                               # hidden: it leaves the view
            await pilot.pause()
            assert len(builds) == built + 1 and table.row_count == rows - 1
    asyncio.run(run())


def test_no_ad_text_said_with_its_reason_and_fetched_from_the_detail(databases, monkeypatch):
    """The offers of the fixture have no ad text; b keeps why. a: its page opened again (faked)."""
    from job_watch.offers.ad_text import AdFetch
    from job_watch.tui import detail
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 110)
    conn = storage.connect()
    conn.execute("UPDATE offers SET detail_note = 'title not found in the page', detail_tries = 2 WHERE key = 'b'")
    conn.commit()
    conn.close()
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=True, matched=False))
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
            assert "No ad text (title not found in the page, 2 tries) · [a] Fetch ad text" in str(screen.query_one("#detail-ad").render())
            assert "[m] Match (No ad text)" in _actions(screen)                 # nothing to read the requirements in
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(fetched) == 1
            assert str(screen.query_one("#detail-progress").render()) == "✓ Ad text fetched, criteria asked on it: score 70."
            assert "Security engineer. You will protect." in str(screen.query_one("#detail-ad").render())
            assert "[a] Fetch ad text (Already stored)" in _actions(screen)
    asyncio.run(run())


def test_too_few_requirements_said_everywhere_and_the_page_read_again_from_the_detail(databases, monkeypatch):
    """b matched on 1 must requirement (faked): "Check (1 req.)" in the table, the preview and the detail;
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
            assert [tuple(str(cell) for cell in table.get_row_at(i)[1:6:2]) for i in range(2)] == \
                [("Check", "30", "Job [c]"), ("Check", "40", "Job [b]")]     # after the other Check offers
            assert str(table.get_row_at(1)[2]) == "(1 req.)"
            await pilot.press("down")
            await pilot.pause()
            assert ("Only 1 must requirement in the ad: the percent is not a score (detail: [a] Read ad again)"
                    in str(app.screen.query_one("#preview-text").render()))
            await pilot.press("enter")
            await pilot.pause()
            screen = app.screen
            scores = str(screen.query_one("#detail-scores").render())
            assert "Match Check (1 req.)" in scores and "Only 1 must requirement in the ad" in scores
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
    from job_watch.tui import detail
    monkeypatch.setattr(detail, "offer_steps", lambda offer_id: tui_data.Steps(scored=True, matched=True, rejected=True))
    items = [tui_data.QueueItem(id=7, company="Bank", title="Job [r]", matched=True, rejected=True),
             tui_data.QueueItem(id=8, company="Bank", title="Job [k]", matched=True)]
    monkeypatch.setattr(tui_generate, "queue_items", lambda selection: items)
    written = []
    monkeypatch.setattr(tui_generate, "generate_documents",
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


@pytest.mark.parametrize("size", [(80, 24), (160, 40)])
def test_an_offer_judged_by_a_local_model_is_marked_in_the_list_and_the_detail(databases, monkeypatch, size):
    from job_watch.offers import storage
    storage.save_offers([{**_offer("loc", "Lab", 95, "2026-11-20"), "domain": "Technology/IT",
                          "domain_model": "gemini:a", "criteria_model": "ollama:gemma4:12b"}])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            scores = {row.company: str(app.screen.cells(row)[3]) for row in app.screen.rows.values()}
            assert scores["Lab"] == "local 95" and not scores["Bank"].startswith("local")
            row = next(i for i, key in enumerate(table.keys) if app.screen.rows[int(key)].company == "Lab")
            assert any("local 95" in str(cell) for cell in table.get_row_at(row))
            table.move_cursor(row=row)
            await pilot.press("enter")
            await pilot.pause()
            assert "local: judged by gemma4:12b, provisional until Gemini judges it again" in \
                str(app.screen.query_one("#detail-scores").render())
    asyncio.run(run())


def _titles(table) -> list[str]:
    return [str(table.get_row_at(i)[5]) for i in range(table.row_count)]


def test_o_and_a_click_on_a_header_sort_the_table_and_the_sort_is_kept(databases):
    """b (Apply, score 40), c (Check, 30, first seen last), a (not matched, 50)."""
    from textual.widgets import DataTable

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert _titles(table) == ["Job [b]", "Job [c]", "Job [a]"]
            await pilot.press("o")                                               # match: not matched last
            await pilot.pause()
            assert _titles(table) == ["Job [b]", "Job [c]", "Job [a]"]
            assert str(offers.query_one("#view-line").render()).endswith("Sort: match ▾ [o]")
            await pilot.press("o")                                               # score
            await pilot.pause()
            assert _titles(table) == ["Job [a]", "Job [b]", "Job [c]"]
            assert [str(c.label) for c in table.ordered_columns][2:4] == ["Match", "Score ▾"]
            for _ in range(2):                                                   # a click on Age, then again
                table.post_message(DataTable.HeaderSelected(table, table.ordered_columns[6].key, 6,
                                                            table.ordered_columns[6].label))
                await pilot.pause()
            assert _titles(table) == ["Job [a]", "Job [b]", "Job [c]"]          # oldest first
            assert str(table.ordered_columns[6].label) == "Age ▴"
    asyncio.run(run())

    async def again():
        app = JobWatchApp()                                                      # a new launch: the same sort
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert str(app.screen.query_one("#view-line").render()).endswith("Sort: age ▴ [o]")
    asyncio.run(again())


def test_slash_searches_as_you_type_and_esc_clears_then_goes_back_to_the_table(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            await pilot.press("slash")
            await pilot.pause()
            assert offers.focused.id == "search"
            await pilot.press(*"WATCH h")                                       # letters go to the search, h too
            await pilot.pause()
            assert _titles(table) == [] and offers.query_one("#search").value == "WATCH h"
            await pilot.press("backspace", "backspace")
            await pilot.pause()
            assert _titles(table) == ["Job [c]"]                                 # the company, without case
            assert str(offers.query_one("#count").render()).startswith("1 of 3 offers · 1 Check")
            await pilot.press("enter")                                           # back to the table, the search kept
            await pilot.pause()
            assert offers.focused is table and _titles(table) == ["Job [c]"]
            await pilot.press("slash", "escape")                                 # cleared
            await pilot.pause()
            assert offers.query_one("#search").value == "" and len(_titles(table)) == 3 and offers.focused.id == "search"
            await pilot.press("escape")                                          # then back to the table
            await pilot.pause()
            assert offers.focused is table and app.screen is offers
    asyncio.run(run())


def test_the_filter_window_applies_with_enter_resets_with_r_cancels_with_esc_and_is_kept(databases):
    from job_watch.tui.filters import FilterScreen
    from job_watch.tui.offer_view import OfferFilter

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            await pilot.press("f")
            await pilot.pause()
            assert isinstance(app.screen, FilterScreen) and app.screen.focused.id == "label-0"
            await pilot.press("space")                                           # Apply unticked
            await pilot.press("escape")                                          # cancelled
            await pilot.pause()
            assert app.screen is offers and len(_titles(table)) == 3
            await pilot.press("f", "space", "enter")                             # applied
            await pilot.pause()
            assert _titles(table) == ["Job [c]", "Job [a]"]
            assert str(offers.query_one("#view-line").render()).startswith("Filter: Long shot, Check, Not matched [f]")
            await pilot.press("f")
            await pilot.pause()
            assert app.screen.chosen().labels == ["Long shot", "Check", "Not matched"]     # opened as it is
            app.screen.query_one("#company").value = "Watch"
            await pilot.press("enter")
            await pilot.pause()
            assert _titles(table) == ["Job [c]"]
            await pilot.press("p")                                               # the preview, chosen by hand
            await pilot.pause()
    asyncio.run(run())

    async def again():
        app = JobWatchApp()                                                      # a new launch: the same filter
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert _titles(table) == ["Job [c]"] and offers.query_one("#preview").display
            await pilot.press("f", "r", "enter")                                 # reset to the default
            await pilot.pause()
            assert len(_titles(table)) == 3 and offers.view.filter == OfferFilter()
    asyncio.run(again())


def test_the_parts_of_the_match_one_line_each():
    found = data.Preview(title="t", company="c", location="", source="", link="", score=50, fetched="", match=60.0,
                         musts=2, has_ad=True, full_ad=True, blocking=[],
                         parts={"coverage": 70.0, "role_fit": 50.0, "role": "unknown", "positive": ["junior"],
                                "negative": ["senior"], "capped": ['2 years required (long shot): "2 years"']})
    assert data.part_lines(found) == [
        "Requirements 70% · weight 0.5", "Role fit 50% (role unknown) · weight 0.5", "Signals + junior, - senior",
        'Years 2 years required (long shot): "2 years"',
        f"Confidence 2 must requirements, {config.MATCH_MIN_REQUIREMENTS} at least"
        + (" (too few: the percent is no score)" if 2 < config.MATCH_MIN_REQUIREMENTS else "")]
    old = found.model_copy(update={"parts": {}, "has_ad": False, "musts": None})       # stored before 3.7.0
    assert data.part_lines(old) == ["Parts not stored (job-watch match --rescore)",
                                    "Ad empty: matched on the listing only"]
    assert data.part_lines(found.model_copy(update={"match": None})) == []


def test_why_the_percent_in_plain_words_from_the_stored_parts():
    found = data.Preview(title="t", company="c", location="", source="", link="", score=50, fetched="", match=61.6,
                         musts=5, blocking=[], counts={"must": {"covered": 3, "partial": 1, "missing": 1, "unknown": 0},
                                                       "nice": {"covered": 1, "partial": 0, "missing": 0, "unknown": 0}},
                         parts={"coverage": 72.0, "role_fit": 52.0, "role": "unknown", "positive": ["junior"],
                                "negative": ["senior"],
                                "capped": ['2 years required (long shot): "2+ years of experience"']})
    assert data.why_lines(found) == [
        "62% = requirements 72% (4 of 6 covered, 1 partial) + role fit 52% (role unknown, +junior, -senior).",
        "2 years required (long shot)."]
    excluded = found.model_copy(update={"excluded": ['5 years required: "5 years"', "a work permit asked"],
                                        "parts": {}})
    assert data.why_lines(excluded) == [                    # the blocking reason first; parts not stored: nothing more
        "Not eligible: 5 years required (and 1 more, below)."]
    check = found.model_copy(update={"blocking": ["German B2: missing"]})
    assert data.why_lines(check)[0] == "Check: German B2: missing."
    assert data.why_lines(check)[1].startswith("62% = requirements 72%")
    few = found.model_copy(update={"musts": 1, "parts": {**found.parts, "capped": []}, "counts": {}})
    if config.MATCH_MIN_REQUIREMENTS > 1:
        assert data.why_lines(few) == ["Check: only 1 must requirement in the ad, the percent is not a score.",
                                       "62% = requirements 72% + role fit 52% (role unknown, +junior, -senior)."]
    assert data.why_lines(found.model_copy(update={"match": None})) == []


def test_why_the_label_says_the_new_reasons_in_short_form():
    found = data.Preview(title="t", company="c", location="", source="", link="", score=50, fetched="", match=64.0,
                         musts=5, blocking=[], counts={},
                         parts={"coverage": 70.0, "role_fit": 58.0, "role": "off_target", "positive": [], "negative": [],
                                "capped": []})
    for reason in ("PhD required", "Senior role", "Off-target role"):
        assert data.why_lines(found.model_copy(update={"excluded": [reason]}))[0] == f"Not eligible: {reason}."
    assert "(role off-target)" in data.why_lines(found)[0]
    for reason in ("Master required (long shot)", "German required (long shot)"):
        capped = found.model_copy(update={"parts": {**found.parts, "role": "targeted", "capped": [reason]}})
        assert data.why_lines(capped)[-1] == f"{reason}."
        assert f"Capped {reason}" in data.part_lines(capped)                # not under "Years"
        assert "Years none asked above the profile that count" in data.part_lines(capped)
    vague = found.model_copy(update={"excluded": ['Several years required: "several years"']})
    assert data.why_lines(vague)[0] == "Not eligible: Several years required."
    assert "Years none asked above the profile that count" not in data.part_lines(vague)
    two = found.model_copy(update={"parts": {**found.parts, "capped": ['2 years required (long shot): "2 years"']}})
    assert data.why_lines(two)[-1] == "2 years required (long shot)."
    assert 'Years 2 years required (long shot): "2 years"' in data.part_lines(two)


def test_the_label_column_shows_every_label_in_full(databases):
    from job_watch.tui.table import LABEL_WIDTH

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert LABEL_WIDTH == len("Not eligible") and table.columns["Label"].width >= LABEL_WIDTH
    asyncio.run(run())
