"""The terminal app, lot 1: home numbers and offers table, read only (temporary databases, no model)."""
import asyncio

import pytest

from job_watch import config
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.tui import data
from job_watch.tui.app import JobWatchApp


def _offer(key, company, score, fetched, status="new", source="career_site"):
    return {"company": company, "key": key, "link": "https://x.ch/1", "title": f"Job [{key}]", "location": "Geneva",
            "source": source, "fetched": fetched, "score": score, "status": status, "reasons": []}


@pytest.fixture
def databases(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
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


def test_empty_databases_are_not_created(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "none.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    numbers = data.home_numbers()
    assert (numbers.total, numbers.matched, numbers.best) == (0, 0, None)
    assert not (tmp_path / "none.db").exists() and not (tmp_path / "personal").exists()


def test_the_app_shows_home_then_the_offers_table_keyboard_only(databases):
    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            home = str(app.screen.query_one("#numbers").render())
            assert "Offers in the database" in home and "80%" in home and "Job [b] @ Bank" in home
            await pilot.press("o")
            await pilot.pause()
            table = app.screen.query_one("#offers")
            assert table.row_count == 3 and [str(c) for c in table.get_row_at(0)][:3] == ["80%", "40", "Job [b]"]
            assert str(table.get_row_at(1)[0]) == "60% !"                       # blocking gap marked
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen.query("#numbers")
    asyncio.run(run())


def test_the_app_refuses_a_cloud_model_in_the_match_chain(databases, monkeypatch):
    from job_watch import llm
    monkeypatch.setattr(config, "MATCH_CHAIN", [("gemini", "gemini-3.1-flash-lite", True)])
    with pytest.raises(llm.CloudModelRefused):
        data.home_numbers()
