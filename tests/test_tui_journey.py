"""The whole journey in the terminal app, keyboard only, without network or LLM.

Home (empty) -> Collect (the real graph, one RSS offer, the criteria answered by a fake) -> Match (the
real run, fake cloud and local models) -> Offers (the offer matched, ticked with [SPACE]) -> Generate (a
fake writing that leaves the two PDFs in the real output folder) -> Offers and Home show the result.
"""
import asyncio
import json

import feedparser

from job_watch import config, llm
from job_watch.application.document import output_folder
from job_watch.application.run import Generation
from job_watch.offers import nodes, storage
from job_watch.offers.criteria import RssFeed, Verdict
from job_watch.tui import generate as tui_generate
from job_watch.tui.app import JobWatchApp
from tests.test_matching_compare import Clients

ENTRY = feedparser.FeedParserDict(title="Python Engineer @ Bank [CHF 120k]", link="https://feed.example/jobs/1?utm=x",
                                  description="<p>About you. Strong Python skills.</p>",
                                  published="Mon, 30 Nov 2026 10:00:00 GMT")


def _journey_setup(monkeypatch, tmp_path):
    """Temporary databases, one RSS feed of one offer, fake criteria and models, a fake writing."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "personal" / "applications")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 10_000)                 # the table alone
    config.REGISTRY_PATH.write_text(json.dumps({"Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"}}))
    monkeypatch.setattr(config.SETTINGS, "rss_feeds", [RssFeed(name="jobs", url="https://feed.example/rss", triage=False)])
    monkeypatch.setattr(nodes.feedparser, "parse", lambda url: feedparser.FeedParserDict(entries=[ENTRY]))
    monkeypatch.setattr(nodes, "ask", lambda *args, **kwargs: Verdict(status="new", score=0, reasons=[]))
    monkeypatch.setattr(nodes, "offer_verdict", lambda offer: Verdict(status="new", score=70,
                                                                      reasons=["Python (+70): 'Strong Python skills'"]))
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)                    # 1 must requirement: a percent shown
    written = []

    def generate(offer_id, what, log=None, on_stage=None):
        written.append((offer_id, what))
        folder = output_folder(storage.offer_by_id(offer_id))
        folder.mkdir(parents=True)
        (folder / "CV.pdf").write_text("x")
        (folder / "LETTER.pdf").write_text("x")
        return Generation(folder=str(folder))
    monkeypatch.setattr(tui_generate, "generate_documents", generate)
    return written


def _text(screen, selector) -> str:
    return str(screen.query_one(selector).render())


def _row(table, index) -> list[str]:
    return [str(cell).strip() for cell in table.get_row_at(index)]


def test_the_whole_journey_home_collect_match_offers_generate(monkeypatch, tmp_path):
    written = _journey_setup(monkeypatch, tmp_path)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause()
            assert "Offers in the database" in _text(app.screen, "#numbers")    # Home, nothing yet

            await pilot.press("3")                                               # Collect: RSS only
            await pilot.pause()
            app.screen.query_one("#source-sites").value = False
            await pilot.pause()
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert _text(app.screen, "#run-summary") == \
                "Done: 1 listed, 1 new stored: 1 scored, 0 rejected (0 already known)"

            await pilot.press("4")                                               # Match: the new offer
            await pilot.pause()
            assert _text(app.screen, "#run-what").startswith("1 offer waiting")
            await pilot.press("r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert _row(app.screen.query_one("#run-results"), 0)[:3] == ["Apply 100%", "Bank", "Python Engineer"]

            await pilot.press("2")                                               # Offers: matched, then ticked
            await pilot.pause()
            offers = app.screen.query_one("#offers")
            assert offers.row_count == 1 and _row(offers, 0)[1:6] == ["Apply", "100%", "70", "Bank", "Python Engineer"]
            await pilot.press("space")
            await pilot.pause()
            assert len(app.selection) == 1

            await pilot.press("5")                                               # Generate: CV and letter
            await pilot.pause()
            assert _text(app.screen, "#run-what").startswith("1 offer selected")
            await pilot.press("b")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert _row(app.screen.query_one("#run-results"), 0)[0] == "✓"
            assert app.task is None

            await pilot.press("2")                                               # Offers: the documents
            await pilot.pause()
            assert _row(app.screen.query_one("#offers"), 0)[5] == "Python Engineer ✓"

            await pilot.press("1")                                               # Home: the best match
            await pilot.pause()
            home = _text(app.screen, "#numbers")
            assert "Apply 100%" in home and "Python Engineer @ Bank" in home
    asyncio.run(run())
    assert [what for _, what in written] == ["both"]
    assert storage.kept_offers()[0]["link"] == "https://feed.example/jobs/1"    # stored by the real graph
