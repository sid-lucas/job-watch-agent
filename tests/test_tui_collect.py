"""The Collect tab: sources and companies, the collection with fake graphs and the real one, and the
link checks."""
import asyncio

import pytest

from job_watch import config
from job_watch.offers import storage
from job_watch.tui import collect as tui_collect
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import tone
from job_watch.tui.table import SPINNER
from tests.tui_helpers import GATE_SECONDS, _offer, _match, _collect, _fake_graph, _fake_links, _set_filter, _wait_until


async def _sources(screen, pilot, rss: bool = True, sites: bool = True) -> None:
    """Tick the two sources of the tab (the checkboxes; f changes them on top of the tab, a click too)."""
    screen.query_one("#source-rss").value, screen.query_one("#source-sites").value = rss, sites
    await pilot.pause()


def test_collect_sources_are_checkboxes_and_r_is_greyed_with_nothing_ticked(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            rss, sites = screen.query_one("#source-rss"), screen.query_one("#source-sites")
            assert rss.value and sites.value and str(rss.label) == "RSS" and str(sites.label) == "Career sites:"
            assert str(screen.query_one("#companies-count").render()) == "2 of 2 companies"     # "ok" companies only
            assert str(screen.query_one(".sources-label").render()) == "Sources [f]:"
            assert screen.ticked_sources() == ["rss", "career_sites"] and screen.check_action("collect", ()) is True
            await _sources(screen, pilot, rss=False)
            assert screen.ticked_sources() == ["career_sites"]
            await _sources(screen, pilot, rss=False, sites=False)
            blocked = screen.query_one("#run-blocked")
            assert screen.check_action("collect", ()) is None and blocked.display
            assert str(blocked.render()) == "Nothing to collect: tick RSS or Career sites."
            assert screen.check_action("companies", ()) is True                 # the settings stay usable
            await pilot.press("r")
            await pilot.pause()
            assert not screen.running and [n.message for n in app._notifications] == [
                "Nothing to collect: tick RSS or Career sites."]
            rss.focus()
            await pilot.press("space")                                           # a checkbox with the keyboard
            assert rss.value and screen.check_action("collect", ()) is True
    asyncio.run(run())


def test_collect_sources_and_companies_are_ticked_on_top_of_the_tab(databases):
    from job_watch.tui.companies import CompaniesScreen

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("f")
            await pilot.pause()
            assert isinstance(app.screen, CompaniesScreen)
            companies = app.screen.query_one("#companies")
            assert [str(companies.get_option_at_index(i).prompt) for i in range(companies.option_count)] == \
                ["Bank", "Watch"] and set(companies.selected) == {"Bank", "Watch"}  # all ticked by default
            await pilot.press("down", "space")                                   # the list, untick Bank
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is screen and screen.unticked == {"Bank"} and screen.ticked_companies() == ["Watch"]
            assert str(screen.query_one("#companies-count").render()) == "1 of 2 companies"
            await pilot.press("f")
            await pilot.pause()
            assert set(app.screen.query_one("#companies").selected) == {"Watch"}     # kept in memory
            await pilot.press("ctrl+n", "escape")                                # untick all
            await pilot.pause()
            assert screen.ticked_companies() == [] and screen.ticked_sources() == ["rss"]
            await pilot.press("f", "up", "space", "escape")                     # the sources: untick RSS
            await pilot.pause()
            assert not screen.query_one("#source-rss").value and screen.query_one("#source-sites").value
            assert str(screen.query_one("#run-blocked").render()) == \
                "Nothing to collect: no company ticked ([f] Sources to choose them)."
            await pilot.press("f", "ctrl+a", "escape")                           # tick all again
            await pilot.pause()
            assert screen.ticked_companies() == ["Bank", "Watch"] and screen.check_action("collect", ()) is True
    asyncio.run(run())


def test_collect_reads_only_the_ticked_sources_and_companies(databases, monkeypatch):
    graph, seen = _fake_graph()
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    planned = []
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: planned.append(companies) or 4)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            screen.unticked = {"Bank"}
            await _sources(screen, pilot, rss=False)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert seen["sources"] == ["career_sites"] and seen["companies"] == ["Watch"]
            assert planned == [["Watch"]]
            assert screen.query_one("#source-rss").disabled is False                 # usable again after the task
    asyncio.run(run())


def test_collect_shift_r_reads_every_list_again_once_confirmed(databases, monkeypatch):
    from job_watch.tui.confirm import ConfirmScreen
    graph, seen = _fake_graph()
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    planned = []
    monkeypatch.setattr(tui_collect, "planned_steps",
                        lambda sources, companies=None, read_all=False: planned.append(read_all) or 4)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "read_all" not in seen                                        # r: recent lists skipped
            seen.clear()
            await pilot.press("R")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmScreen) and "2 company lists, including those read completely " \
                "less than 20 h ago" in str(app.screen.query_one("#confirm-detail").render())
            await pilot.press("n")                                               # no: nothing runs
            await pilot.pause()
            assert app.screen is screen and not seen and planned == [False]
            await pilot.press("R", "y")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert seen["read_all"] is True and planned == [False, True]
            assert screen.check_action("collect_all", ()) is True
    asyncio.run(run())


def test_collect_collect_shows_each_step_with_the_indicator_and_writes_the_journal(databases, monkeypatch):
    from job_watch import report
    graph, seen = _fake_graph()
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 5)
    monkeypatch.setattr(config, "LOG_DIR", config.DB_PATH.parent / "logs")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = screen.query_one("#run-results")
            assert [str(c.label) for c in table.columns.values()] == ["State", "Source", "Time", "Note"]
            rows = [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]
            assert [(r[0], r[1], r[3]) for r in rows] == [                       # the sources only, latest first
                ("✗", "Watch", "RuntimeError: no job list"),
                ("✓", "Bank", "13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)"),
                ("✓", "RSS jobs", "10 listed, 0 new stored: 0 scored, 0 rejected (10 already known)")]
            assert table.get_row_at(2)[0].style == tone(app, "success")
            assert table.get_row_at(0)[0].style == tone(app, "error")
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
    holding, release = threading.Event(), threading.Event()

    def gate(company):
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
    graph, seen = _fake_graph(gate)
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 4)
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await _sources(screen, pilot, rss=False)                            # career sites only
            await pilot.press("r")
            assert await _wait_until(pilot, holding.is_set)
            table = screen.query_one("#run-results")
            assert table.keys[0] == "current" and str(table.get_row_at(0)[1]) == "Bank"
            assert str(table.get_row_at(0)[0]) in SPINNER and str(table.get_row_at(0)[3]) == "reading the job list..."
            assert screen.check_action("collect", ()) is None                   # one run at a time: greyed
            for key in ("companies", "add", "links"):
                assert screen.check_action(key, ()) is False                    # no change of the sources: hidden
            assert screen.query_one("#source-rss").disabled
            await pilot.press("x")
            assert str(screen.query_one("#run-now").render()) == "Stopping after the current company..."
            assert screen.check_action("stop", ()) is False                    # asked once: x now stops now
            assert screen.check_action("stop_now", ()) is True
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


def test_collect_second_x_stops_now_and_says_what_is_kept(databases, monkeypatch):
    """x then x again (Stop now): the task runs with both stop events (stopping.watch), the footer shows
    the second step, and the end says what is kept and what waits for the next run."""
    import threading
    import time
    from job_watch import stopping
    holding, seen_now, release = [], [], threading.Event()

    def gate(company):
        holding.append(company)
        deadline = time.monotonic() + GATE_SECONDS
        while len(holding) == 1 and not (stopping.cancelled() and release.is_set()) and time.monotonic() < deadline:
            time.sleep(0.01)
        seen_now.append(stopping.cancelled())
    graph, seen = _fake_graph(gate)
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 4)
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await _sources(screen, pilot, rss=False)
            await pilot.press("r")
            assert await _wait_until(pilot, lambda: holding)
            assert screen.check_action("stop", ()) is True and screen.check_action("stop_now", ()) is False
            assert screen.active_bindings["x"].binding.description == "Stop after this one"
            await pilot.press("x")
            assert screen.active_bindings["x"].binding.description == "Stop now"
            await pilot.press("x")
            assert str(screen.query_one("#run-now").render()) == \
                "Stopping now: the company in progress is dropped, nothing of it written..."
            assert screen.check_action("stop_now", ()) is False and "x" not in screen.active_bindings
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#run-now").render()) == f"Stopped now: {tui_collect.STOPPED_NOW}"
            await pilot.press("r")                                               # a new run: no stop left
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#run-now").render()) == "Done."
    asyncio.run(run())
    assert seen_now == [True, False, False]                                      # the second run: Bank, Watch
    assert not stopping.cancelled()                                              # nothing watched after the task


def test_a_stop_now_that_comes_out_of_the_task_still_ends_it(databases, monkeypatch):
    from job_watch import stopping

    def gate(company):
        raise stopping.Cancelled()
    graph, _seen = _fake_graph(gate)
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 4)
    app = JobWatchApp()

    async def run():
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await _sources(screen, pilot, rss=False)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(screen.query_one("#run-now").render()) == "Stopped now."
            assert app.task is None and not screen.running
    asyncio.run(run())


def test_collect_collect_through_the_real_graph_without_network(databases, monkeypatch):
    """The real graph and nodes, RSS only, feeds read as empty: the steps reach the table."""
    from types import SimpleNamespace
    from job_watch.offers import nodes
    monkeypatch.setattr(nodes.feedparser, "parse", lambda url: SimpleNamespace(entries=[]))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await _sources(screen, pilot, sites=False)                          # RSS only
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = screen.query_one("#run-results")
            labels = [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            feeds = [f"RSS {feed.name}" for feed in config.SETTINGS.rss_feeds]
            assert labels == feeds
            assert str(screen.query_one("#run-summary").render()) == \
                "Done: 0 listed, 0 new stored: 0 scored, 0 rejected (0 already known)"
            progress = screen.query_one("#run-progress")
            assert progress.progress == progress.total == len(feeds) + 5         # local results, links, ad texts
    asyncio.run(run())


def test_collect_companies_search_by_name_or_alias_with_counter(databases):
    from textual.widgets import Input
    from job_watch.tui.companies import CompaniesScreen, matches

    assert matches("geneve", "Bank", ["Banque de Genève"]) and matches("WAT", "Watch", [])
    assert matches("", "Bank", []) and not matches("rolex", "Bank", ["Banque de Genève"])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("f")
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
    from job_watch.tui.collect import after_save, total_counts, where_offers_go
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
    from types import SimpleNamespace
    from textual.widgets._footer import FooterKey
    holding, release = threading.Event(), threading.Event()

    def invoke(state):
        state["on_step"]("site:Bank", "Bank", "running", "reading the job list...")
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
        if ending == "error":
            raise RuntimeError("the graph failed")
        return {"offers": [], "new_offers": []}
    monkeypatch.setattr(tui_collect, "build_graph", lambda: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 3)

    def greyed(app):
        return {k.key: k.has_class("-disabled") for k in app.screen.query(FooterKey)}

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await _collect(app, pilot)
            await pilot.press("r")
            assert await _wait_until(pilot, holding.is_set)
            await pilot.pause()
            keys = greyed(app)                                                   # during the task
            assert keys["r"] and not keys["x"] and not {"f", "n", "c"} & set(keys)   # the settings hidden
            if ending == "stopped":
                await pilot.press("x")
            app.app_focus = False                                    # the keyboard is in another window
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.pause()
            keys = greyed(app)                                                   # still in the other window
            assert not keys["r"] and not keys["R"] and not keys["f"] and not keys["n"] and not keys["c"] and keys["x"]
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
            assert parts == ["Sources [f]:", "RSS", "Career sites:", "2 of 2 companies"]
            assert all(w.region.y == line.region.y for w in line.children)      # side by side
    asyncio.run(run())


@pytest.mark.parametrize("size", [(80, 24), (100, 30), (120, 30)])
def test_collect_and_match_never_scroll_at_usual_sizes(databases, three_waiting, monkeypatch, size):
    """Idle, after a collection (summary under the table, two lines in 80 columns), and with a reason
    shown next to the actions: neither the screen nor the body of the tab scrolls."""
    graph, _seen = _fake_graph()
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 5)

    def no_scroll(screen):
        return screen.max_scroll_y == 0 and screen.query_one(".run-body").max_scroll_y == 0

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            match = await _match(app, pilot)
            assert no_scroll(match)
            collect = await _collect(app, pilot)
            assert no_scroll(collect)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert str(collect.query_one("#run-summary").render()).startswith("Done: ")
            assert no_scroll(collect) and collect.query_one("#run-results").region.height >= 4
            await _sources(collect, pilot, rss=False, sites=False)               # a reason is shown
            assert collect.query_one("#run-blocked").display and no_scroll(collect)
    asyncio.run(run())


def test_collect_c_checks_every_link_and_the_closed_view_shows_them(databases, monkeypatch):
    calls = _fake_links(monkeypatch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            collect = await _collect(app, pilot)
            await pilot.press("c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            summary = str(collect.query_one("#run-summary").render())
            assert summary == f"Done: {len(calls)} checked, 1 closed, 0 unknown" and not app.task
            await pilot.press("1")
            await pilot.pause()
            numbers = str(app.screen.query_one("#numbers").render())
            assert "1 closed" in numbers and "Links checked     " in numbers and "never" not in numbers
            await pilot.press("2")
            await pilot.pause()
            await _set_filter(pilot, app, statuses=["closed"])                   # the closed offers
            table = app.screen.query_one("#offers")
            assert table.row_count == 1
            await pilot.press("enter")                                           # its detail: why it closed
            await pilot.pause()
            assert "\nClosed: no longer online (HTTP 404)\n" in str(app.screen.query_one("#detail-head").render())
    asyncio.run(run())


def test_detail_c_checks_the_link_of_its_offer(databases, monkeypatch):
    calls = _fake_links(monkeypatch, closed_first=0)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("2", "enter")
            await pilot.pause()
            await pilot.press("c")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(calls) == 1
            assert str(app.screen.query_one("#detail-progress").render()) == "✓ Link working (HTTP 200)."
    asyncio.run(run())


def test_collect_c_shows_the_link_in_progress_then_the_links_checked_latest_first(databases, monkeypatch):
    """5 links: the link in progress in the first row (fixed at the top), each link checked right under it,
    pushing the ones checked before down, never removed during the task."""
    import threading
    from job_watch.web.link_check import LinkCheck
    storage.save_offers([_offer(f"l{i}", f"Co{i}", 50, "2026-11-30") for i in range(5)])
    gates = [threading.Event() for _ in range(5)]
    results = ["ok", "closed", "unknown", "ok", "closed"]

    def check_all(on_start=None, on_done=None, stop=None):
        offers = tui_collect.links_to_check()[:5]
        for index, offer in enumerate(offers):
            on_start(index, offer)
            gates[index].wait(GATE_SECONDS)
            on_done(offer, LinkCheck(result=results[index], note=f"note {index}"))
        return len(offers), True
    monkeypatch.setattr(tui_collect, "check_all_links", check_all)

    def rows(table):
        return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[3])) for i in range(table.row_count)]

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            collect = await _collect(app, pilot)
            table = collect.query_one("#run-results")
            await pilot.press("c")
            assert await _wait_until(pilot, lambda: table.row_count == 1 and rows(table)[0][1].endswith("checking..."))
            assert table.fixed_rows == 1
            shown = []
            for index in range(4):
                gates[index].set()
                assert await _wait_until(pilot, lambda: rows(table)[0][1] == f"Job [l{index + 1}]: checking...")
                now = rows(table)                                            # the next one, at the top
                assert now[1][1].endswith(f"note {index}")                   # the latest checked, right under it
                assert now[2:] == shown                                      # the others pushed down
                shown = now[1:]
            gates[4].set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [mark for mark, _ in rows(table)] == ["✗", "✓", "?", "✗", "✓"] and table.fixed_rows == 0
            assert str(collect.query_one("#run-summary").render()) == "Done: 5 checked, 2 closed, 1 unknown"
            assert str(collect.query_one("#run-now").render()) == "Done."
    asyncio.run(run())


@pytest.mark.parametrize("size", [(80, 24), (140, 30)])
@pytest.mark.parametrize("continue_local", [False, True])
def test_without_gemini_a_collection_stops_or_goes_on_as_the_settings_say(databases, monkeypatch, size, continue_local):
    """settings.toml, [collect] continue_local: false, it stops after the current company and says how to go
    on; true, the local model goes on from the start. No key for it."""
    from types import SimpleNamespace
    from job_watch import llm
    runs = []

    def invoke(state):
        runs.append(llm.local_allowed())
        if llm.local_allowed():
            return {"offers": [], "new_offers": []}
        llm.gemini_off("key")
        llm.local_takes_over("gemma4:12b")
        return {"offers": [], "new_offers": [], "stopped": llm.stop_cause(), "companies_left": ["Watch"]}
    monkeypatch.setattr(tui_collect, "build_graph", lambda: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(config, "CONTINUE_LOCAL", continue_local)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            screen = await _collect(app, pilot)
            assert "l" not in screen.active_bindings
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert runs == [continue_local]
            assert str(screen.query_one("#run-now").render()) == ("Done." if continue_local else
                "Stopped: Gemini key refused. What is left waits for the next run (continue_local = true in "
                "settings.toml goes on with the local model, slow).")
    asyncio.run(run())


def test_a_company_set_aside_says_to_check_with_its_last_error():
    from job_watch.tui.companies import CompaniesScreen
    screen = CompaniesScreen([("Bank", []), ("Watch", [])], set(),
                             to_check={"Watch": "session error: start URL not allowed"})
    assert screen.label("Bank").plain == "Bank"
    assert screen.label("Watch").plain == "Watch  to check, [R] reads it again: session error: start URL not allowed"


def test_the_ticked_sources_and_companies_are_kept_for_the_next_launch(databases):
    import json

    async def untick():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            await pilot.press("f", "down", "space", "escape")                    # untick Bank
            await pilot.pause()
            screen.query_one("#source-rss").value = False                        # a click on RSS in the tab
            await pilot.pause()
    asyncio.run(untick())
    assert json.loads(config.UI_SETTINGS_PATH.read_text())["collect"] == {
        "rss": False, "career_sites": True, "unticked": ["Bank"]}

    async def again(ticked: list[str], count: str):
        app = JobWatchApp()                                                      # a new launch: the same ticks
        async with app.run_test(size=(140, 30)) as pilot:
            screen = await _collect(app, pilot)
            assert not screen.query_one("#source-rss").value and screen.query_one("#source-sites").value
            assert sorted(screen.ticked_companies()) == ticked and screen.ticked_sources() == ["career_sites"]
            assert str(screen.query_one("#companies-count").render()) == count
            await pilot.press("f")
            await pilot.pause()
            assert sorted(app.screen.query_one("#companies").selected) == ticked
            await pilot.press("escape")
            await pilot.pause()
    asyncio.run(again(["Watch"], "1 of 2 companies"))
    # Bank removed from the registry, Clock added: Bank is ignored, then dropped; Clock is ticked
    config.REGISTRY_PATH.write_text(json.dumps({
        "Watch": {"status": "ok", "jobs_url": "https://watch.example/jobs"},
        "Clock": {"status": "ok", "jobs_url": "https://clock.example/jobs"}}))
    asyncio.run(again(["Clock", "Watch"], "2 of 2 companies"))
    assert json.loads(config.UI_SETTINGS_PATH.read_text())["collect"]["unticked"] == []


def test_a_wrong_collect_choice_gives_every_source_ticked(databases):
    from job_watch.tui.collect import SourcesChoice, load_sources
    for wrong in ('{"collect": {"rss": "maybe"}}', '{"collect": {"unticked": 3}}', '{"collect": [1]}'):
        config.UI_SETTINGS_PATH.write_text(wrong, encoding="utf-8")
        assert load_sources() == SourcesChoice()
    config.UI_SETTINGS_PATH.write_text('{"collect": {"rss": false, "later": 1}}', encoding="utf-8")
    assert load_sources() == SourcesChoice(rss=False)
