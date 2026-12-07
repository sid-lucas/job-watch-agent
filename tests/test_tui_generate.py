"""The Generate tab: the queue of the offers ticked in Offers, written one after the other."""
import asyncio
import re

from job_watch.tui import data as tui_data
from job_watch.tui import generate as tui_generate
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import SPINNER
from tests.tui_helpers import GATE_SECONDS, _frames, _queue, _rows, _count_builds, _wait_until


def test_what_is_left_to_write_for_an_offer():
    from job_watch.application.document import Generated
    none, cv, both = Generated(), Generated(folder="f", cv=True), Generated(folder="f", cv=True, letter=True)
    assert tui_data.to_make("both", none) == "both" and tui_data.to_make("both", cv) == "letter"
    assert tui_data.to_make("cv", cv) is None and tui_data.to_make("letter", cv) == "letter"
    assert tui_data.to_make("both", both) is None and tui_data.to_make("cv", none) == "cv"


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
    holding, release = threading.Event(), threading.Event()

    def gate(offer_id):
        holding.set()
        release.wait(GATE_SECONDS)                          # a safety limit only: the test releases it
    ids, written = _queue(monkeypatch, gate)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            app.selection = {ids["Job [b]"], ids["Job [a]"]}
            await pilot.press("5")
            await pilot.pause()
            generate = app.screen
            await pilot.press("b")
            assert await _wait_until(pilot, holding.is_set)
            assert app.task == "queue" and app.working == {ids["Job [b]"]: "Docs"}
            await pilot.press("2")                                               # Offers meanwhile
            await pilot.pause()

            def mark() -> str:                                                   # the mark after the title turns
                offers = app.screen.query_one("#offers")
                return next(str(offers.get_row_at(i)[5])[-1] for i in range(offers.row_count)
                            if str(offers.get_row_at(i)[5]).startswith("Job [b]"))
            frames = await _frames(pilot, mark)
            assert frames <= set(SPINNER) and len(frames) > 1
            await pilot.press("5")
            await pilot.press("x")                                               # stop after the current offer
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert written == [(ids["Job [b]"], "both")]                          # a not written
            assert str(generate.query_one("#run-now").render()).startswith("Stopped after the current offer:")
            assert str(generate.query_one("#run-now").render()).endswith("; 1 not written.")
            assert app.working == {} and app.task is None
    asyncio.run(run())


def test_generate_one_row_per_offer_changed_in_place_for_the_whole_queue(databases, monkeypatch):
    """4 ready offers and 1 not matched: one row per offer during the whole queue (no row of its own for
    the offer being written); its row goes waiting -> indicator with its stage -> ✓ in place; the
    skipped one keeps its reason; the table never rebuilt during the run."""
    import threading
    from job_watch.application.run import Generation
    items = [tui_data.QueueItem(id=100 + i, company="Bank", title=f"Job [g{i}]", matched=True) for i in range(4)]
    items.append(tui_data.QueueItem(id=200, company="Lab", title="Job [z]", matched=False))
    monkeypatch.setattr(tui_generate, "queue_items", lambda selection: items)
    gates = {100 + i: (threading.Event(), threading.Event()) for i in range(4)}

    def generate(offer_id, what, log=None, on_stage=None):
        cv_gate, letter_gate = gates[offer_id]
        on_stage("CV")
        cv_gate.wait(GATE_SECONDS)
        on_stage("letter")
        letter_gate.wait(GATE_SECONDS)
        return Generation(folder="f")
    monkeypatch.setattr(tui_generate, "generate_documents", generate)
    builds = _count_builds(monkeypatch)
    titles = ["Job [z]"] + [f"Job [g{i}]" for i in range(4)]               # the skipped one first

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            table = app.screen.query_one("#run-results")
            await pilot.press("b")
            assert await _wait_until(pilot, lambda: _rows(table)[1][2] == "writing CV...")
            built = len(builds)
            for index in range(4):
                rows = _rows(table)
                assert [title for _, title, _ in rows] == titles and table.fixed_rows == 0     # once each
                assert rows[0][2] == "Match first"
                assert rows[index + 1][2] == "writing CV..." and rows[index + 1][0] not in ("·", "✓")
                assert re.fullmatch(r"\d+s", str(table.get_row_at(index + 1)[3]).strip())   # its unit, never cut
                assert [mark for mark, _, _ in rows[1:index + 1]] == ["✓"] * index
                assert [note for _, _, note in rows[index + 2:]] == ["waiting"] * (3 - index)
                gates[100 + index][0].set()
                assert await _wait_until(pilot, lambda: _rows(table)[index + 1][2] == "writing letter...")
                gates[100 + index][1].set()
                assert await _wait_until(pilot, lambda: _rows(table)[index + 1][0] == "✓" and (
                    index == 3 or _rows(table)[index + 2][2] == "writing CV..."))
            await app.workers.wait_for_complete()
            await pilot.pause()
            rows = _rows(table)
            assert [title for _, title, _ in rows] == titles and [m for m, _, _ in rows[1:]] == ["✓"] * 4
            assert len(builds) == built + 1                                  # the end only
    asyncio.run(run())


def test_an_offer_stopped_now_says_which_document_was_not_written():
    assert tui_generate.stopped_note("both", ["CV"]) == "Stopped now: CV not written"
    assert tui_generate.stopped_note("both", ["CV", "letter"]) == "Stopped now: CV kept, letter not written"
    assert tui_generate.stopped_note("letter", ["letter"]) == "Stopped now: letter not written"
    assert tui_generate.stopped_note("cv", []) == "Stopped now: CV not written"
