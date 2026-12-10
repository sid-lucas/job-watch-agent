"""What the Offers tab shows (tui/offer_view.py): the filter, the search, the sort, the views (presets), the
offers per company (Best 1, 2, 3 or All), and the view kept in the UI settings. No Textual here (the tab itself: test_tui_offers.py,
the Display panel: test_tui_display.py)."""
import json
from datetime import date

import pytest

from job_watch import config
from job_watch.tui.data import OfferRow
from job_watch.tui.offer_view import (CUSTOM, LABEL_CHOICES, NOT_KEPT, OfferFilter, OffersView, best_rows,
                                      load_view, passes, preset, save_view, score_choices, searched, slots,
                                      sorted_rows, start_visit, summary, view_name, with_options)


def row(key: str, **values) -> OfferRow:
    found = {"id": len(key), "title": f"Job {key}", "company": "Bank", "source": "career_site", "score": 30,
             "fetched": "2026-12-01", "location": "Genève"} | values
    return OfferRow(**found)


APPLY = row("apply", match=80.0)
LONG_SHOT = row("long", match=40.0, score=60, company="Watch", fetched="2026-12-06")
CHECK = row("check", match=75.0, blocking=["German"], fetched="")
NOT_ELIGIBLE = row("no", match=90.0, excluded=["senior"])
NOT_MATCHED = row("new", score=45, company="Lab", fetched="2026-11-01")
EVERY = [APPLY, LONG_SHOT, CHECK, NOT_ELIGIBLE, NOT_MATCHED]


def shown(found: OfferFilter, rows=EVERY) -> list[str]:
    return [r.title for r in rows if passes(found, r, today=date(2026, 12, 7))]


def test_the_default_filter_shows_the_active_offers_but_not_eligible_ones():
    assert shown(OfferFilter()) == ["Job apply", "Job long", "Job check", "Job new"]
    hidden, closed = APPLY.model_copy(update={"status": "dismissed"}), APPLY.model_copy(update={"status": "closed"})
    assert shown(OfferFilter(), [hidden, closed]) == []
    assert shown(OfferFilter(statuses=["dismissed"]), [hidden, closed]) == ["Job apply"]


@pytest.mark.parametrize("values, expected", [
    ({"labels": ["Not eligible"]}, ["Job no"]),
    ({"redo_only": True}, ["Job check"]),
    ({"min_score": 45}, ["Job long", "Job new"]),
    ({"min_match": 70}, ["Job apply", "Job check", "Job new"]),            # the offers not matched stay
    ({"company": "Watch"}, ["Job long"]),
    ({"days": 0}, []),
    ({"days": 7}, ["Job apply", "Job long"]),                              # an offer without date: left out
])
def test_each_part_of_the_filter(values, expected):
    rows = [r.model_copy(update={"redo": r is CHECK}) for r in EVERY]
    assert shown(OfferFilter(**values), rows) == expected


def test_the_search_finds_a_part_of_the_title_the_company_or_the_place_without_case_or_accents():
    assert searched("", APPLY) and searched("JOB AP", APPLY) and searched("geneve", APPLY) and searched("bank", APPLY)
    assert not searched("python", APPLY)


def test_the_view_said_in_a_few_words():
    assert summary(OffersView()) == "To apply · Best 2 per company · by match ▾"
    assert summary(preset("All").model_copy(update={"reverse": True})) == "All · All offers · by date ▴"
    assert summary(OffersView(per_company=3)) == "Custom · Best 3 per company · by match ▾"
    assert summary(preset("New")) == "New · All offers · by date ▾"


@pytest.mark.parametrize("sort, expected, reversed_order", [
    ("match", ["apply", "long", "check", "no", "new"], ["no", "check", "long", "apply", "new"]),
    ("score", ["long", "new", "apply", "no", "check"], ["check", "apply", "no", "new", "long"]),
    ("company", ["apply", "check", "no", "new", "long"], ["long", "new", "no", "check", "apply"]),
    ("date", ["long", "apply", "no", "new", "check"], ["new", "apply", "no", "long", "check"]),
])
def test_each_sort_its_usual_way_the_other_way_and_the_rows_without_value_always_last(sort, expected, reversed_order):
    """Not matched (match) or without date (date): last both ways; equal rows keep their order."""
    assert [r.title[4:] for r in sorted_rows(EVERY, sort)] == expected
    assert [r.title[4:] for r in sorted_rows(EVERY, sort, reverse=True)] == reversed_order


def test_the_sorts_kept_before_the_display_panel_are_read_as_the_new_ones():
    assert [OffersView(sort=old).sort for old in ("label", "age", "title")] == ["match", "date", "company"]


# ---------- views (presets) ----------

def test_each_preset_sets_its_options():
    to_apply, new, every = preset("To apply"), preset("New"), preset("All")
    assert to_apply == OffersView() and (to_apply.per_company, to_apply.sort) == (2, "match")
    assert to_apply.filter.labels == ["Apply", "Long shot", "Check", "Not matched"]
    assert (new.per_company, new.sort, new.filter.since_visit) == (None, "date", True)
    assert set(new.filter.labels) == set(LABEL_CHOICES) - {NOT_KEPT}
    assert (every.per_company, every.sort, every.filter.since_visit, set(every.filter.labels)) == \
        (None, "date", False, set(LABEL_CHOICES))
    assert [view_name(preset(name)) for name in ("To apply", "New", "All")] == ["To apply", "New", "All"]


@pytest.mark.parametrize("change", [{"per_company": None}, {"per_company": 1}, {"per_company": 3},
                                    {"filter": OfferFilter(labels=["Apply"])}, {"filter": OfferFilter(min_score=40)}])
def test_any_change_of_an_option_gives_custom(change):
    assert view_name(OffersView().model_copy(update=change)) == CUSTOM


def test_the_order_of_the_labels_and_the_sort_do_not_change_the_view():
    labels_other_way = OfferFilter(labels=["Not matched", "Check", "Long shot", "Apply"])
    assert view_name(OffersView(filter=labels_other_way, sort="score", reverse=True)) == "To apply"


def test_a_view_chosen_sets_its_first_sort_and_otherwise_the_sort_is_kept():
    clicked = OffersView(sort="company", reverse=True)                      # To apply, sorted by a header click
    assert with_options(clicked, preset("All")) == preset("All")            # another view: its sort
    assert with_options(clicked, preset("To apply")) == clicked             # the same view: the sort kept
    custom = with_options(clicked, OffersView(per_company=1))
    assert (custom.per_company, custom.sort, custom.reverse) == (1, "company", True)


# ---------- labels ----------

def test_each_label_checkbox_shows_its_offers_only():
    not_kept = row("out", kept=False, score=10)
    rows = [*EVERY, not_kept]
    for label, expected in [("Apply", ["Job apply"]), ("Long shot", ["Job long"]), ("Check", ["Job check"]),
                            ("Not eligible", ["Job no"]), ("Not matched", ["Job new"]), ("Not kept", ["Job out"])]:
        assert shown(OfferFilter(labels=[label]), rows) == expected, label
    assert shown(OfferFilter(), rows) == ["Job apply", "Job long", "Job check", "Job new"]      # the default
    assert shown(OfferFilter(labels=list(LABEL_CHOICES)), rows) == [r.title for r in rows]


def test_new_since_the_visit_keeps_the_offers_first_seen_after_its_start():
    old, recent = row("old", first_seen="2026-12-01T08:00:00+00:00"), row("recent", first_seen="2026-12-08T08:00:00+00:00")
    since = OfferFilter(since_visit=True)
    assert [r.title for r in (old, recent) if passes(since, r, since="2026-12-05T00:00:00+00:00")] == ["Job recent"]
    assert [r.title for r in (old, recent) if passes(since, r, since=None)] == ["Job old", "Job recent"]  # first visit


def test_the_score_choices_start_above_the_minimum_score(monkeypatch):
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    assert score_choices() == [30, 40, 50, 60, 70, 80] and score_choices(35) == [30, 35, 40, 50, 60, 70, 80]


def test_the_view_is_kept_in_the_ui_settings_and_a_broken_one_gives_the_default(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    assert load_view() == OffersView()                                     # no file yet
    config.UI_SETTINGS_PATH.write_text(json.dumps({"theme": "nord"}))
    view = OffersView(filter=OfferFilter(statuses=["closed"], labels=["Not kept"], min_match=60), per_company=3,
                      sort="score", reverse=True)
    save_view(view)
    assert load_view() == view and json.loads(config.UI_SETTINGS_PATH.read_text())["theme"] == "nord"
    for broken in ({"offers": {"sort": "salary"}}, {"offers": {"filter": {"labels": ["Maybe"]}}}, {"offers": 3}):
        config.UI_SETTINGS_PATH.write_text(json.dumps(broken))
        assert load_view() == OffersView()
    config.UI_SETTINGS_PATH.write_text("not json")
    assert load_view() == OffersView()


def test_the_start_of_each_visit_is_kept_and_the_previous_one_given(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    assert start_visit("2026-12-01T08:00:00+00:00") is None                 # the first visit
    save_view(preset("New"))
    assert start_visit("2026-12-03T09:00:00+00:00") == "2026-12-01T08:00:00+00:00"
    assert load_view() == preset("New")                                     # the view kept with it
    config.UI_SETTINGS_PATH.write_text("{broken")
    assert start_visit() is None and config.UI_SETTINGS_PATH.read_text() == "{broken"   # said first, not written


def test_an_older_settings_file_with_removed_keys_loads_and_unknown_keys_are_ignored(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    old = {"filter": {"labels": ["Apply", "Check"], "statuses": ["new"]}, "grouping": "all", "sort": "label",
           "reverse": True, "preview": False, "later": {"x": 1}}
    config.UI_SETTINGS_PATH.write_text(json.dumps({"offers": old, "theme": "nord", "version": 1}))
    assert load_view() == OffersView(filter=OfferFilter(labels=["Apply", "Check"], statuses=["new"]), per_company=None,
                                     sort="match", reverse=True, preview=False)
    config.UI_SETTINGS_PATH.write_text(json.dumps({"offers": {"grouping": "company", "sort": "age", "preview": None}}))
    assert load_view() == OffersView(sort="date") and load_view().preview is True        # "auto": shown
    save_view(load_view())
    assert set(json.loads(config.UI_SETTINGS_PATH.read_text())["offers"]) == {"filter", "per_company", "sort", "reverse",
                                                                              "preview"}


def test_the_preview_is_no_option_of_a_view_and_a_view_chosen_keeps_it():
    assert view_name(OffersView(preview=False)) == "To apply"
    assert with_options(OffersView(preview=False), preset("All")).preview is False


# ---------- offers per company ----------

def offer(key: str, company: str = "Bank", **values) -> OfferRow:
    return row(key, company=company, **values)


def titles(found) -> list[str]:
    return [r.title[4:] for r in found]


SLOTTED = [offer("check", match=95.0, blocking=["German"], score=90), offer("long", match=40.0, score=20),
           offer("apply70", match=70.0, score=30), offer("apply85", match=85.0, score=25), offer("raw", score=60)]


@pytest.mark.parametrize("count, expected", [
    (1, ["apply85"]),                                           # the best label, then the best percent
    (2, ["apply85", "check"]),                                  # then the best score among the others: 90
    (3, ["apply85", "check", "apply70"]),                       # then the next best match
])
def test_best_1_2_3_take_the_best_match_the_best_score_then_the_next_best_match(count, expected):
    assert titles(slots(SLOTTED, count)) == expected


def test_a_match_slot_without_a_matched_offer_takes_the_best_score():
    unmatched = [offer("a", score=30), offer("b", score=70), offer("c", score=50), offer("d", score=40)]
    assert titles(slots(unmatched, 1)) == ["b"] and titles(slots(unmatched, 3)) == ["b", "c", "d"]
    one_match = [offer("apply", match=80.0, score=10), offer("x", score=50), offer("y", score=40)]
    assert titles(slots(one_match, 3)) == ["apply", "x", "y"]               # slot 3: no match left, the score


def test_no_not_eligible_or_not_kept_offer_takes_a_slot_and_a_company_may_show_fewer():
    rows = [offer("no", match=95.0, excluded=["senior"], score=99), offer("out", kept=False, score=99),
            offer("apply", match=80.0, score=10)]
    assert titles(slots(rows, 3)) == ["apply"]
    assert slots([offer("no", match=95.0, excluded=["senior"]), offer("out", kept=False)], 2) == []


def test_the_offer_of_slot_one_is_never_slot_two_the_next_best_score_is():
    rows = [offer("apply", match=80.0, score=90), offer("second", score=50), offer("third", score=40)]
    assert titles(slots(rows, 2)) == ["apply", "second"]


def test_ties_go_to_the_most_recently_first_seen_offer():
    early, late = "2026-12-01T08:00:00+00:00", "2026-12-05T08:00:00+00:00"
    assert titles(slots([offer("old", match=80.0, first_seen=early), offer("recent", match=80.0, first_seen=late)], 2)) \
        == ["recent", "old"]
    assert titles(slots([offer("apply", match=80.0), offer("old", score=40, first_seen=early),
                         offer("recent", score=40, first_seen=late)], 2)) == ["apply", "recent"]
    assert titles(slots([offer("nodate", score=40, fetched=""), offer("dated", score=40)], 2)) == ["dated", "nodate"]


def test_the_best_rows_of_each_company_are_then_sorted_as_any_rows():
    bank = [offer("apply", match=80.0, score=20), offer("best", score=70), offer("x", score=40), offer("y", score=30),
            offer("no", match=90.0, excluded=["senior"])]
    lab = [offer("lab", "Lab", match=40.0, score=35)]
    assert titles(best_rows([*bank, *lab], "match", count=2)) == ["apply", "lab", "best"]     # not next to each other
    assert titles(best_rows([*bank, *lab], "score", count=2)) == ["best", "lab", "apply"]
    assert titles(best_rows([*bank, *lab], "match", count=1)) == ["apply", "lab"]
    assert titles(best_rows([*bank, *lab], "score", count=3)) == ["best", "x", "lab", "apply"]
    assert len(best_rows([*bank, *lab], "match", count=None)) == 6                          # All: every offer


def test_a_company_with_an_apply_and_a_long_shot_offer_sits_in_two_places_by_label():
    rows = [offer("ey-apply", "EY", match=85.0), offer("ey-long", "EY", match=40.0),
            offer("bank-apply", "Bank", match=75.0), offer("bank-long", "Bank", match=45.0)]
    assert titles(best_rows(rows, "match", count=2)) == ["ey-apply", "bank-apply", "bank-long", "ey-long"]


def test_a_company_with_one_offer_shows_one_row():
    assert titles(best_rows([offer("only", "Lab", score=40)], "score", count=3)) == ["only"]


def test_a_company_with_no_slot_is_not_shown():
    rows = [offer("bank", "Bank", score=30), offer("lab", "Lab", score=80), offer("watch", "Watch", score=50),
            offer("out", "Gone", kept=False, score=99)]
    assert titles(best_rows(rows, "score")) == ["lab", "watch", "bank"]
    assert titles(best_rows(rows, "score", reverse=True)) == ["bank", "watch", "lab"]
