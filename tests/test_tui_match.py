"""The Match tab: the offers waiting, a run with fake models and with the real path."""
import asyncio

from job_watch import config
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.tui import match as tui_match
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import tone
from job_watch.tui.table import SPINNER
from tests.tui_helpers import GATE_SECONDS, _offer, _fake_match, _frames, _match, _rows, _wait_until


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
                "[r] Match them, best score first, against your profile (local models only)"]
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
            await pilot.press("r")
            await pilot.pause()
            assert not screen.running and [n.message for n in app._notifications] == [
                "All offers with score >= 20 are matched."]
    asyncio.run(run())


def test_match_match_runs_in_a_worker_with_progress_last_three_lines_and_results(databases, three_waiting, monkeypatch):
    monkeypatch.setattr(tui_match, "match_with_profile", _fake_match())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            assert screen.check_action("stop", ()) is None and screen.check_action("match", ()) is True
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            progress = screen.query_one("#run-progress")
            assert (progress.total, progress.progress) == (3, 3)
            lines = str(screen.query_one("#run-lines").render()).splitlines()
            assert lines == ["line 2.3", "line 2.4", "LLM error (all models), attempt 1/2: overloaded"]
            table = screen.query_one("#run-results")
            assert [str(c.label) for c in table.columns.values()] == ["Match", "Company", "Title", "Time", "Note"]
            assert [str(c) for c in table.get_row_at(2)] == ["Check 72%", "Bank", "Job [a]", "   3s", "! German B2: missing"]
            assert [str(c) for c in table.get_row_at(1)] == ["-", "Bank", "Job [b]", "   0s", "no ad text stored"]
            assert table.row_count == 3                                          # the latest finished first
            assert table.get_row_at(2)[0].style == tone(app, "warning")          # blocking gap: Check, warning color
            assert screen.spinner is None and "current" not in table.keys
            assert str(screen.query_one("#run-now").render()) == "Done: 1 of 3 offers matched."
            assert screen.check_action("match", ()) is True and not screen.running
    asyncio.run(run())


def test_match_keys_are_greyed_during_a_run_and_s_stops_after_the_current_offer(databases, three_waiting, monkeypatch):
    import threading
    import time
    holding = threading.Event()

    def gate(index):
        holding.set()
        deadline = time.monotonic() + GATE_SECONDS
        while not app.screen.stop_requested.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
    monkeypatch.setattr(tui_match, "match_with_profile", _fake_match(gate))
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("r")
            assert await _wait_until(pilot, holding.is_set)
            assert screen.running and screen.check_action("match", ()) is None
            table = screen.query_one("#run-results")
            first = [str(c) for c in table.get_row_at(0)]
            assert table.keys[0] == "current" and first[1:3] == ["Bank", "Job [a]"]      # the offer being matched
            assert first[0] in SPINNER and first[4] == "reading the requirements..."
            assert table.get_row_at(0)[0].style == tone(app, "accent")
            frames = await _frames(pilot, lambda: str(table.get_row_at(0)[0]))
            assert len(frames) > 1 and frames <= set(SPINNER)                    # it turns
            assert screen.check_action("stop", ()) is True
            await pilot.press("x")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert screen.query_one("#run-results").keys == ["1"]              # the current offer finished
            assert screen.spinner is None
            assert str(screen.query_one("#run-now").render()) == "Stopped after 1 of 3 offers: 1 matched."
    asyncio.run(run())


def test_match_shows_why_a_match_cannot_run(databases, three_waiting, monkeypatch):

    def refused(offers, **callbacks):
        raise llm_refused("MATCH_CHAIN must only hold local models")
    from job_watch.llm import CloudModelRefused as llm_refused
    monkeypatch.setattr(tui_match, "match_with_profile", refused)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("r")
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
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            row = [str(c) for c in screen.query_one("#run-results").get_row_at(0)]
            assert row[:3] == ["Apply 75%", "Bank", "Job [a]"] and row[4] == ""
            assert str(screen.query_one("#run-what").render()).startswith("0 offers waiting")    # read again
            assert screen.check_action("match", ()) is None                      # nothing left to match
    asyncio.run(run())
    assert store.scores()[("Bank", "a")][:3] == (75.0, [], [])


def test_match_adds_one_row_per_offer_in_the_order_they_end(databases, monkeypatch):
    """5 offers: the one in progress fixed at the top, each finished one under it, the latest first: each new
    row pushes the others down (as the Collect tab)."""
    import threading
    from job_watch.matching.run import OfferRun
    storage.save_offers([_offer(f"m{i}", "Bank", 90 - i, "2026-11-30") for i in range(5)])
    offers = [o for o in storage.kept_offers(min_score=20) if o["key"].startswith("m")]
    monkeypatch.setattr(tui_match, "waiting_offers", lambda: (offers, 0))
    gates = [threading.Event() for _ in range(5)]

    def match(chosen, log=None, on_start=None, on_requirements=None, on_done=None, stop=None):
        done = []
        for index, offer in enumerate(chosen):
            on_start(index, offer)
            gates[index].wait(GATE_SECONDS)
            run = OfferRun(offer=offer, status="no_text")
            on_done(index, run)
            done.append(run)
        return done
    monkeypatch.setattr(tui_match, "match_with_profile", match)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _match(app, pilot)
            table = screen.query_one("#run-results")
            await pilot.press("r")
            assert await _wait_until(pilot, lambda: table.row_count and _rows(table)[0][1] == "Job [m0]")
            assert table.fixed_rows == 1
            shown = []
            for index in range(4):
                gates[index].set()
                assert await _wait_until(pilot, lambda: _rows(table)[0][1] == f"Job [m{index + 1}]")   # the next one
                now = _rows(table)
                assert now[1][1] == f"Job [m{index}]" and now[2:] == shown       # under it, pushing the others down
                shown = now[1:]
            gates[4].set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [title for _, title, _ in _rows(table)] == [f"Job [m{i}]" for i in range(4, -1, -1)]
            assert table.fixed_rows == 0
    asyncio.run(run())


def test_the_match_tab_says_too_few_requirements_as_the_offers_tab():
    from job_watch.matching.compare import Matching, Score
    from job_watch.matching.requirements import Extraction, Requirement
    from job_watch.matching.run import OfferRun
    from job_watch.tui.match import result_cells

    def run(musts):
        requirements = [Requirement(quote="q", kind="must", category="skill", label=f"r{i}", options=[],
                                    min_years=None, level="") for i in range(musts)]
        return OfferRun(offer={"company": "Bank", "title": "Job"}, status="matched",
                        extraction=Extraction(requirements=requirements, dropped=[]),
                        matching=Matching(results=[], score=Score(percent=100.0, blocking=[])))
    app = JobWatchApp()
    assert str(result_cells(app, run(1))[0]) == "Check (1 req.)"
    assert str(result_cells(app, run(3))[0]) == "Apply 100%"


def test_a_match_to_redo_after_a_profile_change_is_marked_and_r_redoes_it_once_confirmed(monkeypatch, tmp_path):
    """a matched by the real path with fake models; the profile changes: its match is to redo (↻ in Offers,
    counted in Match); R asks first, n does nothing, y matches it again, and nothing is left to redo."""
    from job_watch.matching.run import offers_to_redo, redo_checker
    from job_watch.tui import data as tui_data
    from job_watch.tui.confirm import ConfirmScreen
    from tests.tui_helpers import _matched
    _matched(monkeypatch, tmp_path)
    assert offers_to_redo() == [] and not any(row.redo for row in tui_data.offer_rows())
    profile = tmp_path / "profile.md"
    profile.write_text(config.PROFILE_PATH.read_text(encoding="utf-8") + "\n- Rust (Projet)\n", encoding="utf-8")
    monkeypatch.setattr(config, "PROFILE_PATH", profile)
    assert [o["key"] for o in offers_to_redo()] == ["a"]
    assert [row.title for row in tui_data.offer_rows() if row.redo] == ["Job [a]"]
    monkeypatch.setattr(config, "PROFILE_PATH", tmp_path / "missing.md")
    assert redo_checker()({"company": "Bank", "key": "a"}) is False             # no profile: nothing marked
    monkeypatch.setattr(config, "PROFILE_PATH", profile)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers = app.screen
            assert str(offers.query_one("#offers").get_row_at(0)[2]) == "75% ↻"
            assert "1 ↻ to redo" in str(offers.query_one("#count").render())
            screen = await _match(app, pilot)
            assert str(screen.query_one("#run-what").render()).splitlines()[2:] == [
                "1 match to redo (↻): requirements or profile changed since", "[R] Match them again"]
            assert screen.check_action("match_redo", ()) is True
            await pilot.press("R")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmScreen)
            assert str(app.screen.query_one("#confirm-question").render()) == "Match 1 offer again?"
            await pilot.press("n")
            await pilot.pause()
            assert app.screen is screen and not screen.running
            await pilot.press("R", "y")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [str(c) for c in screen.query_one("#run-results").get_row_at(0)][:3] == ["Apply 75%", "Bank", "Job [a]"]
            assert screen.redo == [] and screen.check_action("match_redo", ()) is None
            await pilot.press("R")
            await pilot.pause()
            assert list(app._notifications)[-1].message == "All offers with score >= 20 are matched."
    asyncio.run(run())


def test_r_and_shift_r_are_greyed_each_with_its_own_reason(databases, monkeypatch):
    """Nothing waiting but one match to redo: r says to use R; one waiting and none to redo: R says why."""
    redo = [storage.kept_offers()[0]]
    monkeypatch.setattr(tui_match, "waiting_offers", lambda: ([], 0))
    monkeypatch.setattr(tui_match, "offers_to_redo", lambda: redo)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _match(app, pilot)
            assert screen.check_action("match", ()) is None and screen.check_action("match_redo", ()) is True
            await pilot.press("r")
            await pilot.pause()
            assert list(app._notifications)[-1].message == "No offer waiting to be matched; [R] matches again the 1 to redo."
            monkeypatch.setattr(tui_match, "waiting_offers", lambda: (redo, 0))
            monkeypatch.setattr(tui_match, "offers_to_redo", lambda: [])
            await pilot.press("1", "4")
            await pilot.pause()
            assert screen.check_action("match", ()) is True and screen.check_action("match_redo", ()) is None
            await pilot.press("R")
            await pilot.pause()
            assert list(app._notifications)[-1].message.startswith("No match to redo: the requirements and the profile")
    asyncio.run(run())


def test_the_match_column_shows_every_label_in_full_even_changed_in_place(databases, three_waiting):
    from rich.text import Text
    from job_watch.tui.table import MATCH_CELL_WIDTH

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            table = screen.query_one("#run-results")
            table.show([(Text("⠋"), "Bank", "Job [a]", Text("0s"), "reading...")], ["current"])   # an indicator only
            await pilot.pause()
            assert table.columns["Match"].width == MATCH_CELL_WIDTH >= len("Long shot 100%")
            table.update_row("current", (Text("Not eligible"), "Bank", "Job [a]", Text("1s"), ""))   # in place
            await pilot.pause()
            assert table.columns["Match"].width >= len("Not eligible")
            assert "Not eligible" in "".join(segment.text for segment in table.render_line(1))
    asyncio.run(run())


def test_enter_on_a_match_row_opens_the_detail_of_the_offers_tab_and_esc_comes_back(databases, three_waiting,
                                                                                    monkeypatch):
    from job_watch.tui.detail import DetailScreen
    from tests.tui_helpers import active_tab
    monkeypatch.setattr(tui_match, "match_with_profile", _fake_match())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _match(app, pilot)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = screen.query_one("#run-results")
            table.focus()
            table.move_cursor(row=2)                                             # Job [a], finished first
            await pilot.pause()
            assert app.active_bindings["enter"].binding.description == "Open" and app.active_bindings["enter"].binding.show
            await pilot.press("enter")
            await pilot.pause()
            detail = app.screen
            assert isinstance(detail, DetailScreen) and app.current_mode == "match" and active_tab(app) == "match"
            assert str(detail.query_one("#detail-head").render()).startswith("Job [a]\nBank")
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is screen
    asyncio.run(run())


def test_a_match_run_writes_its_own_lines_to_the_journal_only(databases, three_waiting, monkeypatch, tmp_path):
    from job_watch import report
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(tui_match, "match_with_profile", _fake_match())

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await _match(app, pilot)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
    asyncio.run(run())
    lines = [line.split(" ", 2)[2] for line in report.log_path().read_text(encoding="utf-8").splitlines()]
    assert lines[0].startswith("run: terminal app, match: 3 offers; requirements: ")
    assert lines[1:] == [
        "match: Bank | Job [a] -> Check 72%, comparison m, 3s",
        "match: Bank | Job [b] -> skipped: no ad text stored",
        lines[3],
        "match: 3 of 3 offers done; matched: Check 1; skipped 2; failed 0",
        "LLM calls: none"]
    assert lines[3].endswith("-> skipped: no ad text stored")
    text = "\n".join(lines)
    assert "German" not in text and "line 0" not in text and "LLM error" not in text   # no gap, no log line
    assert not report.LOGGER.handlers                                        # closed at the end of the run
