"""The Display panel of the Offers tab ([f], tui/display.py) and the offers per company in the tab: presets,
Custom, the label boxes, the options kept between launches, the count of the hidden offers, the size of the panel. The rules
of the slots without Textual: test_offer_view.py."""
import asyncio
import json

import pytest
from textual.geometry import Size
from textual.widgets import Checkbox, RadioButton, Select
from textual.widgets._select import SelectOverlay

from job_watch import config
from job_watch.offers import storage
from job_watch.tui.app import JobWatchApp
from job_watch.tui.display import DisplayScreen
from job_watch.tui.offer_view import OfferFilter, OffersView, load_view, preset
from job_watch.tui.offers import OffersScreen
from tests.tui_helpers import _offer


def titles(table) -> list[str]:
    return [str(table.get_row_at(i)[5]) for i in range(table.row_count)]


def companies(table) -> list[str]:
    return [str(table.get_row_at(i)[4]) for i in range(table.row_count)]


async def open_panel(pilot, app) -> DisplayScreen:
    await pilot.press("f")
    await pilot.pause()
    assert isinstance(app.screen, DisplayScreen)
    return app.screen


async def apply(pilot, panel: DisplayScreen, view: OffersView) -> None:
    panel.show(view)
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


def test_f_opens_the_panel_as_the_view_is_enter_applies_esc_cancels_r_resets_and_the_view_is_kept(databases):
    """b (Apply), c (Check), a (not matched) shown by default; d (score 10) and e (rejected) are Not kept."""
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            panel = await open_panel(pilot, app)
            assert panel.chosen() == OffersView() and panel.focused.id == "views"
            assert panel.query_one("#view-to-apply").value and panel.query_one("#per-company").value == 2
            panel.query_one("#label-0").value = False                           # Apply unticked
            await pilot.press("escape")                                          # cancelled
            await pilot.pause()
            assert app.screen is offers and offers.view == OffersView() and len(titles(table)) == 3
            panel = await open_panel(pilot, app)
            panel.query_one("#label-0").value = False
            await pilot.pause()
            assert panel.query_one("#view-custom").value                         # a change: Custom
            await pilot.press("enter")
            await pilot.pause()
            assert titles(table) == ["Job [c]", "Job [a]"]                       # Watch: a Check, before Bank
            assert str(offers.query_one("#view-line").render()) == \
                "View: Custom · Best 2 per company · by match ▾ [f]"
            panel = await open_panel(pilot, app)
            assert panel.chosen().filter.labels == ["Long shot", "Check", "Not matched"]     # opened as it is
            await pilot.press("r")                                               # reset: To apply
            await pilot.pause()
            assert panel.chosen() == OffersView() and panel.query_one("#view-to-apply").value
            panel.query_one("#per-company").value = 1
            panel.query_one("#company").value = "Watch"
            await pilot.pause()
            await pilot.press("f")                                               # f applies too
            await pilot.pause()
            assert app.screen is offers and titles(table) == ["Job [c]"]
    asyncio.run(run())
    kept = OffersView(filter=OfferFilter(company="Watch"), per_company=1)
    assert load_view() == kept

    async def again():
        app = JobWatchApp()                                                      # a new launch: the same view
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert app.screen.view == kept and titles(app.screen.query_one("#offers")) == ["Job [c]"]
            panel = await open_panel(pilot, app)
            assert panel.chosen() == kept and panel.query_one("#view-custom").value
    asyncio.run(again())


def test_a_view_chosen_in_the_panel_sets_its_options_and_its_first_sort(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            panel = await open_panel(pilot, app)
            for name, key in (("All", "all"), ("New", "new"), ("To apply", "to-apply"), ("All", "all")):
                panel.query_one(f"#view-{key}").value = True
                await pilot.pause()
                found = panel.chosen()
                assert (found.filter, found.per_company) == (preset(name).filter, preset(name).per_company), name
                assert panel.query_one(f"#view-{key}").value
            await pilot.press("enter")
            await pilot.pause()
            assert app.screen.view == preset("All") and app.screen.query_one("#offers").row_count == 5
            panel = await open_panel(pilot, app)
            panel.query_one("#per-company").value = 2                            # one option changed
            await pilot.pause()
            assert panel.query_one("#view-custom").value and panel.chosen().per_company == 2
            await pilot.press("enter")
            await pilot.pause()
            assert str(app.screen.query_one("#view-line").render()) == \
                "View: Custom · Best 2 per company · by date ▾ [f]"             # the sort kept
    asyncio.run(run())


def test_the_panel_has_offers_per_company_and_no_sort_or_preview(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            panel = await open_panel(pilot, app)
            names = [str(name.render()) for name in panel.query(".display-name")]
            assert "Offers per company" in names and "Sort" not in names and "Preview" not in names
            assert not panel.query("#sort") and not panel.query("#preview")
            assert isinstance(panel.query_one("#per-company"), Select)
    asyncio.run(run())


def test_the_offers_per_company_list_opens_whole_and_a_choice_makes_the_view_custom(databases):
    """At 100x30: the list of Best 1, Best 2, Best 3, All opens fully visible; Best 3 differs from To apply."""
    storage.save_offers([_offer("f", "Bank", 70, "2026-11-05")])

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            panel = await open_panel(pilot, app)
            panel.query_one("#per-company").focus()
            await pilot.press("space")                                           # the list opens
            await pilot.pause()
            overlay = panel.focused
            assert isinstance(overlay, SelectOverlay)
            assert [str(overlay.get_option_at_index(i).prompt) for i in range(overlay.option_count)] == \
                ["Best 1", "Best 2", "Best 3", "All"]
            assert panel.region.contains_region(overlay.region) and overlay.max_scroll_y == 0   # whole, in sight
            assert overlay.region.height >= overlay.option_count
            await pilot.press("down", "enter")                                   # Best 3
            await pilot.pause()
            assert panel.query_one("#per-company").value == 3 and panel.query_one("#view-custom").value
            panel.query_one("#per-company").value = 2                            # back to the preset
            await pilot.pause()
            assert panel.query_one("#view-to-apply").value
            panel.query_one("#per-company").value = 3
            await pilot.pause()
            await pilot.press("enter")                                           # applied
            await pilot.pause()
            assert app.screen.view.per_company == 3 and app.screen.query_one("#offers").row_count == 4
            assert str(app.screen.query_one("#view-line").render()).startswith("View: Custom · Best 3 per company")
    asyncio.run(run())


def test_the_label_boxes_filter_the_table_not_kept_offers_included(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            for label, expected in (("Apply", ["Job [b]"]), ("Check", ["Job [c]"]), ("Not matched", ["Job [a]"]),
                                    ("Not eligible", []), ("Not kept", ["Job [d]", "Job [e]"])):
                await apply(pilot, await open_panel(pilot, app),
                            OffersView(filter=OfferFilter(labels=[label]), per_company=None, sort="company"))
                assert sorted(titles(table)) == expected, label
            assert str(table.get_row_at(0)[1]) == "Not kept"
    asyncio.run(run())


def test_best_1_2_3_or_all_per_company_then_every_row_sorted_alone_and_the_hidden_count(databases):
    """Bank: b (Apply 80%, score 40), f (score 70), a (score 50); Watch: c (Check, score 30)."""
    from textual.widgets import DataTable
    storage.save_offers([_offer("f", "Bank", 70, "2026-11-05")])
    assert "e" not in [binding.key for binding in OffersScreen.BINDINGS]

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            offers, table = app.screen, app.screen.query_one("#offers")
            assert titles(table) == ["Job [b]", "Job [c]", "Job [f]"]           # Best 2, by match: Watch between
            assert companies(table) == ["Bank", "Watch", "Bank"]                 # no counter after the name
            count = str(offers.query_one("#count").render())
            assert count.startswith("3 of 4 offers · 1 offer hidden by Offers per company ([f] All shows them) ·")
            column = table.ordered_columns[3]                                    # a click on Score
            table.post_message(DataTable.HeaderSelected(table, column.key, 3, column.label))
            await pilot.pause()
            assert titles(table) == ["Job [f]", "Job [b]", "Job [c]"]           # by score, whatever the company
            for per_company, expected, hidden in ((1, ["Job [b]", "Job [c]"], "2 offers hidden"),
                                                  (3, ["Job [f]", "Job [a]", "Job [b]", "Job [c]"], ""),
                                                  (None, ["Job [f]", "Job [a]", "Job [b]", "Job [c]"], "")):
                await apply(pilot, await open_panel(pilot, app), OffersView(per_company=per_company))
                count = str(offers.query_one("#count").render())
                assert titles(table) == expected, per_company
                assert (hidden in count and "hidden by Offers per company" in count) if hidden else "hidden" not in count
                assert not any("+" in name for name in companies(table))
    asyncio.run(run())


@pytest.mark.parametrize("size", [(100, 30), (160, 45)])
def test_the_panel_is_a_compact_centered_window_with_nothing_cut(databases, size):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=size) as pilot:
            await pilot.press("2")
            await pilot.pause()
            panel = await open_panel(pilot, app)
            box = panel.query_one("#display-box")
            assert box.region.height <= 22 < size[1] and box.max_scroll_y == 0      # its content, not the height
            gaps = [line.styles.margin.top for line in panel.query(".display-gap, .display-group, .display-title")]
            assert len(gaps) >= 3                                                # an empty line between groups
            assert box.region.width <= size[0] and abs(box.region.x - (size[0] - box.region.right)) <= 1
            assert abs(box.region.y - (size[1] - 1 - box.region.bottom)) <= 1       # centered above the footer
            controls = [*panel.query(RadioButton), *panel.query(Checkbox), *panel.query(Select)]
            assert len(controls) == 4 + 6 + 4 + 1 + 5                            # views, labels, statuses, redo, lists
            for control in controls:
                assert box.content_region.contains_region(control.region), control.id
                needed = control.get_content_width(Size(500, 1), Size(500, 1))
                assert control.content_region.width >= needed, control.id    # the marker and the label whole
    asyncio.run(run())


def test_an_older_settings_file_with_removed_keys_opens_the_tab(databases):
    config.UI_SETTINGS_PATH.write_text(json.dumps({"offers": {"grouping": "all", "sort": "age", "reverse": False,
                                                              "preview": True, "expanded": ["Bank"]}, "version": 1}))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            assert str(app.screen.query_one("#view-line").render()) == "View: Custom · All offers · by date ▾ [f]"
            assert app.screen.query_one("#offers").row_count == 3 and not app._notifications
    asyncio.run(run())


def test_new_shows_the_offers_first_seen_since_the_previous_visit(databases):
    """The previous visit started on 2026-11-02 at noon: c (28 Nov), d (3 Nov) and e (4 Nov, rejected) are new;
    d is Not kept (score 10) and e too: New leaves them out; a and b were seen before."""
    config.UI_SETTINGS_PATH.write_text('{"visit": "2026-11-02T12:00:00+00:00", "version": 1}', encoding="utf-8")

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            assert app.previous_visit == "2026-11-02T12:00:00+00:00"
            await pilot.press("2")
            await pilot.pause()
            panel = await open_panel(pilot, app)
            panel.query_one("#view-new").value = True
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert titles(app.screen.query_one("#offers")) == ["Job [c]"]
    asyncio.run(run())
