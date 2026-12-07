"""What the Offers tab shows (tui/offer_view.py): the filter, the search, the sort, and the view kept in the UI
settings. No Textual here (the tab itself: test_tui_offers.py)."""
import json
from datetime import date

import pytest

from job_watch import config
from job_watch.tui.data import OfferRow
from job_watch.tui.offer_view import (OfferFilter, OffersView, load_view, passes, save_view, score_choices, searched,
                                      sorted_rows, summary)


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


def test_the_filter_said_in_a_few_words():
    assert summary(OfferFilter()) == "default"
    assert summary(OfferFilter(statuses=["new", "seen", "dismissed"], redo_only=True, min_score=40, min_match=70,
                               company="Bank", days=7)) == \
        "New, Seen, Hidden · ↻ only · score >= 40 · match >= 70% · Bank · seen 7 days"
    assert summary(OfferFilter(labels=[], statuses=[], days=0)) == "no label · no status · seen today"


@pytest.mark.parametrize("sort, expected, reversed_order", [
    ("label", ["apply", "long", "check", "no", "new"], ["no", "check", "long", "apply", "new"]),
    ("match", ["no", "apply", "check", "long", "new"], ["long", "check", "apply", "no", "new"]),
    ("score", ["long", "new", "apply", "check", "no"], ["apply", "check", "no", "new", "long"]),
    ("company", ["apply", "check", "no", "new", "long"], ["long", "new", "no", "check", "apply"]),
    ("age", ["long", "apply", "no", "new", "check"], ["new", "apply", "no", "long", "check"]),
])
def test_each_sort_its_usual_way_the_other_way_and_the_rows_without_value_always_last(sort, expected, reversed_order):
    """Not matched (label, match) or without date (age): last both ways; equal rows keep their order."""
    assert [r.title[4:] for r in sorted_rows(EVERY, sort)] == expected
    assert [r.title[4:] for r in sorted_rows(EVERY, sort, reverse=True)] == reversed_order


def test_the_score_choices_start_above_the_minimum_score(monkeypatch):
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    assert score_choices() == [30, 40, 50, 60, 70, 80] and score_choices(35) == [30, 35, 40, 50, 60, 70, 80]


def test_the_view_is_kept_in_the_ui_settings_and_a_broken_one_gives_the_default(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    assert load_view() == OffersView()                                     # no file yet
    config.UI_SETTINGS_PATH.write_text(json.dumps({"theme": "nord"}))
    view = OffersView(filter=OfferFilter(statuses=["closed"], min_match=60), sort="score", reverse=True, preview=False)
    save_view(view)
    assert load_view() == view and json.loads(config.UI_SETTINGS_PATH.read_text())["theme"] == "nord"
    for broken in ({"offers": {"sort": "salary"}}, {"offers": {"filter": {"labels": ["Maybe"]}}}, {"offers": 3}):
        config.UI_SETTINGS_PATH.write_text(json.dumps(broken))
        assert load_view() == OffersView()
    config.UI_SETTINGS_PATH.write_text("not json")
    assert load_view() == OffersView()
