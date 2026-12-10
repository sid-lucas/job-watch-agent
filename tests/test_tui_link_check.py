"""The link check of the Offers tab ([c], tui/link_check.py): the scopes, the estimate, the run with its stop,
what it changes, the journal. A fake checker (matching.links.check_link): no network.

Fixture: a (Bank, 50), b (Bank, 40, Apply), c (Watch, 30, Check), d (Bank, 10: kept, under MIN_SCORE, not
displayed), e (rejected: not kept). Each offer gets its own link https://x.ch/<key>."""
import asyncio
import threading

import pytest
from textual.widgets import RadioButton

from job_watch import config, report
from job_watch.matching import links
from job_watch.offers import storage
from job_watch.tui.app import JobWatchApp
from job_watch.tui.link_check import LinkCheckScreen
from job_watch.web.link_check import LinkCheck
from tests.tui_helpers import GATE_SECONDS, _set_filter, _wait_until

ANSWERS = {"a": LinkCheck(result="closed", note="HTTP 404"), "b": LinkCheck(result="ok", note="HTTP 200"),
           "c": LinkCheck(result="unknown", note="HTTP 403 (bot protection?)"), "d": LinkCheck(result="ok", note="HTTP 200")}


@pytest.fixture
def checker(databases, monkeypatch):
    """The links checked, in order; the answers of ANSWERS (by the key at the end of the link)."""
    conn = storage.connect()
    with conn:
        conn.execute("UPDATE offers SET link = 'https://x.ch/' || key")
    conn.close()
    calls = []

    def check(url, list_url="", renderer=None):
        calls.append(url.rsplit("/", 1)[1])
        return ANSWERS[calls[-1]]
    monkeypatch.setattr(links, "check_link", check)
    return calls


def titles(table) -> list[str]:
    return [str(table.get_row_at(i)[5]) for i in range(table.row_count)]


async def open_check(pilot, app) -> LinkCheckScreen:
    await pilot.press("c")
    await pilot.pause()
    assert isinstance(app.screen, LinkCheckScreen)
    return app.screen


def text(screen, name: str) -> str:
    return str(screen.query_one(f"#{name}").render())


def test_each_scope_counts_its_offers_an_empty_one_is_greyed_and_the_default_follows_the_ticks(checker):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            screen = await open_check(pilot, app)
            buttons = {b.id: (str(b.label), b.disabled, b.value) for b in screen.query(RadioButton)}
            assert buttons == {"scope-selected": ("Selected (0)", True, False),        # nothing ticked: greyed
                               "scope-displayed": ("Displayed (3)", False, True),       # the default then
                               "scope-all": ("All kept (4)", False, False)}             # d too, whatever the display
            assert [o["key"] for o in screen.scopes["displayed"]] == ["a", "b", "c"]
            await pilot.press("escape")                                          # cancelled: nothing checked
            await pilot.pause()
            await pilot.press("space")                                           # b ticked
            screen = await open_check(pilot, app)
            assert screen.scope == "selected" and [o["key"] for o in screen.scopes["selected"]] == ["b"]
            assert str(screen.query_one("#scope-selected").label) == "Selected (1)"
            await pilot.press("escape")
            await pilot.pause()
            await _set_filter(pilot, app, company="Watch")                       # the displayed rows follow the view
            screen = await open_check(pilot, app)
            assert [o["key"] for o in screen.scopes["displayed"]] == ["c"]
            await pilot.press("escape")
    asyncio.run(run())
    assert checker == []


def test_the_window_says_how_many_offers_and_how_long_before_it_starts(checker, monkeypatch):
    """a, b, c on one site: 1 s each, and 2 s between two of them: about 7 s."""
    monkeypatch.setattr(config, "DETAIL_PAUSE_SECONDS", 2)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            screen = await open_check(pilot, app)
            assert text(screen, "links-estimate") == "3 offers to check · about 7s (2 s between two pages of one site)"
            assert text(screen, "links-help") == "[ENTER] Check · [ESC] Cancel"
            screen.query_one("#scope-all").value = True                          # another scope: its numbers
            await pilot.pause()
            assert text(screen, "links-estimate").startswith("4 offers to check · about 10s")
            await pilot.press("escape")
    asyncio.run(run())
    assert checker == []


def test_a_check_closes_a_gone_offer_with_why_leaves_an_unreachable_one_and_writes_two_journal_lines(checker):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert titles(table) == ["Job [b]", "Job [c]", "Job [a]"]
            screen = await open_check(pilot, app)
            await pilot.press("enter")                                           # Displayed: a, b, c
            assert await _wait_until(pilot, lambda: screen.state == "done")
            assert text(screen, "links-estimate") == "Done: 3 checked, 1 closed, 1 unreachable (kept as before)"
            assert text(screen, "links-left").startswith("3/3 in ") and app.task is None
            await pilot.press("enter")                                           # closed
            await pilot.pause()
            assert app.screen is offers and titles(table) == ["Job [b]", "Job [c]"]   # a left the default view
            assert app._notifications and list(app._notifications)[-1].message == \
                "Links: Done: 3 checked, 1 closed, 1 unreachable (kept as before)"
            states = __import__("job_watch.matching.store", fromlist=["link_states"]).link_states()
            assert states[("Bank", "a")]["status"] == "closed" and states[("Bank", "a")]["note"] == "closed: HTTP 404"
            assert states[("Watch", "c")]["status"] == "new"                     # unreachable: unchanged
            await _set_filter(pilot, app, statuses=["closed"])                   # shown with the Closed status
            assert titles(table) == ["Job [a]"]
    asyncio.run(run())
    assert checker == ["a", "b", "c"]
    journal = report.log_path().read_text(encoding="utf-8")
    assert "run: terminal app, check links (Displayed): 3 offers, about 3s" in journal
    assert "check links: Done: 3 checked, 1 closed, 1 unreachable (kept as before), " in journal


def test_a_check_of_the_ticked_offers_checks_them_only_and_clears_the_ticks(checker):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            await pilot.press("space", "space")                                  # b and c ticked
            assert len(app.selection) == 2
            screen = await open_check(pilot, app)
            assert screen.scope == "selected"
            await pilot.press("enter")
            assert await _wait_until(pilot, lambda: screen.state == "done")
            await pilot.press("escape")                                          # Esc closes at the end too
            await pilot.pause()
            assert app.selection == set()
            assert str(app.screen.query_one("#offers").get_row_at(0)[0]).strip() == "●"   # no ✓ left
    asyncio.run(run())
    assert checker == ["b", "c"]


def test_a_stop_keeps_the_links_checked_and_leaves_the_others(checker, monkeypatch):
    """b is checked slowly: Esc meanwhile; b ends and is kept, c is never checked."""
    started, gate = threading.Event(), threading.Event()
    fake = links.check_link

    def slow(url, list_url="", renderer=None):
        if url.endswith("/b"):
            started.set()
            gate.wait(GATE_SECONDS)                     # a safety limit only: the test releases it
        return fake(url)
    monkeypatch.setattr(links, "check_link", slow)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            screen = await open_check(pilot, app)
            await pilot.press("enter")
            assert await _wait_until(pilot, started.is_set)
            assert app.task == "check-links" and screen.query_one("#links-progress").display
            assert text(screen, "links-left").startswith("1/3 · about ")
            await pilot.press("escape")                                          # stop
            await pilot.pause()
            assert text(screen, "links-help").startswith("Stopping")
            gate.set()
            assert await _wait_until(pilot, lambda: screen.state == "done")
            assert text(screen, "links-estimate") == "Stopped: 2 checked, 1 closed, 0 unreachable (kept as before)"
            await pilot.press("enter")
            await pilot.pause()
    asyncio.run(run())
    assert checker == ["a", "b"]
    states = __import__("job_watch.matching.store", fromlist=["link_states"]).link_states()
    assert states[("Bank", "a")]["status"] == "closed" and ("Watch", "c") not in states


def test_another_task_running_blocks_the_check_with_its_reason(checker):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            app.set_task("collect")
            await pilot.press("c")
            await pilot.pause()
            assert not isinstance(app.screen, LinkCheckScreen)
            assert list(app._notifications)[-1].message.startswith("A collect is running")
            app.set_task(None)
    asyncio.run(run())
