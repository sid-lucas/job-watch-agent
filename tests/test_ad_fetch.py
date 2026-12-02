"""Offers without ad text (offers/ad_text.py): why, and their page opened again. The page and the
criteria are faked (no browser, no LLM)."""
import json
from types import SimpleNamespace

import pytest

from job_watch import config
from job_watch.list_agent.collect import CompanyCollection, DetailCollection
from job_watch.list_agent.detail import DetailPage, Skipped
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers import ad_text, storage
from job_watch.offers.career_sites import to_offers
from job_watch.offers.scoring import Asked

LIST = "https://bank.ch/careers"


def _offer(key, link=None, score=40, **extra):
    return {"company": "Bank", "key": key, "link": f"https://bank.ch/jobs/{key}" if link is None else link,
            "title": f"Security engineer {key}", "location": "Geneva", "source": "career_site",
            "fetched": "2026-11-30", "score": score, "status": "new", "reasons": [], **extra}


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    config.REGISTRY_PATH.write_text(json.dumps({"Bank": {"status": "ok", "jobs_url": LIST}}), encoding="utf-8")

    def by_key(key):
        return next(o for o in storage.kept_offers() + _rejected() if o["key"] == key)
    return by_key


def _rejected():
    conn = storage.connect()
    try:
        conn.row_factory = __import__("sqlite3").Row
        return [storage.row_to_offer(r) for r in conn.execute("SELECT * FROM offers WHERE status = 'rejected'")]
    finally:
        conn.close()


@pytest.fixture
def page(monkeypatch):
    """open_detail faked: pages[key] = text, or a failure name; the criteria give a verdict (score 70)."""
    pages, opened, asked = {}, [], []

    def open_detail(offer, list_url, **options):
        opened.append(offer.key)
        found = pages.get(offer.key, "title_not_found")
        if found in ("title_not_found", "not_allowed", "redirected"):
            return DetailPage(key=offer.key, url=offer.link, text="", truncated=False, failure=found,
                              detail="robots.txt" if found == "not_allowed" else "")
        return DetailPage(key=offer.key, url=offer.link, text=found, truncated=False)

    def ask(query, full_ad, log=None, progress=""):
        asked.append(query.ad)
        return Asked(criteria_questions="q1", criteria_answers=[], criteria_model="gemini:test", full_ad=full_ad)
    monkeypatch.setattr(ad_text, "open_detail", open_detail)
    monkeypatch.setattr(ad_text, "ask", ask)
    monkeypatch.setattr(ad_text, "offer_verdict",
                        lambda offer: SimpleNamespace(status="new", score=70, reasons=["+30 security"]))
    return SimpleNamespace(pages=pages, opened=opened, asked=asked)


def test_page_accepted_stores_the_text_and_the_criteria_asked_on_it(stored, page):
    storage.save_offers([_offer("a")])
    page.pages["a"] = "Security engineer a. Posted today. You will protect our systems."
    done = ad_text.fetch_ad(stored("a"))
    assert done.result == "fetched" and done.score == 70
    offer = stored("a")
    assert offer["description"].startswith("Security engineer a") and offer["score"] == 70
    assert offer["criteria_model"] == "gemini:test" and offer["full_ad"] and offer["detail_note"] == ""
    assert page.asked == [offer["description"]]


def test_page_refused_keeps_the_reason_and_counts_the_tries(stored, page):
    storage.save_offers([_offer("a")])
    assert ad_text.fetch_ad(stored("a")).note == "title not found in the page"
    ad_text.fetch_ad(stored("a"))
    offer = stored("a")
    assert offer["description"] == "" and offer["detail_tries"] == 2 and offer["detail_tried"]
    assert page.asked == []


def test_no_link_or_another_site_never_opened(stored, page):
    storage.save_offers([_offer("a", link=""), _offer("b", link="https://other.com/jobs/b")])
    assert ad_text.fetch_ad(stored("a")).note == "no link on the list"
    assert ad_text.fetch_ad(stored("b")).note == "link to another site than the job list"
    assert page.opened == [] and stored("a")["detail_note"] == "no link on the list"
    assert ad_text.to_retry() == []


def test_deferred_criteria_store_nothing(stored, page, monkeypatch):
    storage.save_offers([_offer("a")])
    page.pages["a"] = "text"
    monkeypatch.setattr(ad_text, "ask", lambda *a, **k: None)
    assert ad_text.fetch_ad(stored("a")).result == "deferred" and stored("a")["description"] == ""


def test_retry_missing_order_tries_and_skip(stored, page, monkeypatch):
    monkeypatch.setattr(config, "MISSING_DETAILS_TRIES", 3)
    storage.save_offers([_offer("a", score=30), _offer("b", score=60), _offer("c", score=50), _offer("d")])
    page.pages["c"] = "the text of c"
    assert [o["key"] for o in ad_text.to_retry(skip={("Bank", "d")})] == ["b", "c", "a"]   # best score first
    lines = []
    summary = ad_text.retry_missing(2, skip={("Bank", "d")}, log=lines.append, sleep=lambda s: None)
    assert summary == "1 ad texts fetched, 1 pages refused" and page.opened == ["b", "c"] and len(lines) == 2
    assert [o["key"] for o in ad_text.to_retry(skip={("Bank", "d")})] == ["a", "b"]         # never tried first
    for _ in range(2):
        ad_text.retry_missing(5, skip={("Bank", "d")}, sleep=lambda s: None)
    assert stored("b")["detail_tries"] == 3 and "b" not in [o["key"] for o in ad_text.to_retry()]   # 3 tries: stops


def test_the_collection_records_why_an_offer_has_no_text():
    listed = [CheckedOffer(title=f"Job {k}", location="Geneva", link=f"https://bank.ch/jobs/{k}", reference="",
                           verified=True, key=k, domain="") for k in ("a", "b", "c")]
    collection = CompanyCollection(company="Bank", url=LIST, stop="finish: no_pagination", pages_reached=1,
                                   offers=listed, new_keys=["a", "b", "c"], seen="2026-12-01", new_kept=listed,
                                   failed_chunks=0, model_calls={}, seconds=0)
    details = DetailCollection(company="Bank", details=[], texts={"c": "text of c"},
                               refused_pages=[DetailPage(key="a", url="", text="", truncated=False,
                                                         failure="title_not_found")],
                               failed_extractions=[], skipped=[Skipped(key="b", title="Job b", reason="budget")],
                               model_calls={})
    offers = {o["key"]: o for o in to_offers(collection, details, "2026-12-01T10:00:00+00:00")}
    assert (offers["a"]["detail_note"], offers["a"]["detail_tries"]) == ("title not found in the page", 1)
    assert (offers["b"]["detail_note"], offers["b"]["detail_tries"]) == ("page budget of the run reached", 0)
    assert "detail_note" not in offers["c"]


def test_read_again_the_same_page_changes_nothing_another_text_clears_the_requirements(stored, page):
    storage.save_offers([_offer("a", description="Others: Swiss Residence.")])
    storage.save_requirements("Bank", "a", [{"label": "Swiss residence", "kind": "must"}], "gemini:test", "p")
    assert ad_text.fetch_ad(stored("a")).result == "skipped"                     # its text stored: not again
    page.pages["a"] = "Others: Swiss Residence."
    assert ad_text.fetch_ad(stored("a"), again=True).result == "unchanged"
    assert page.asked == [] and stored("a")["ad_requirements"] is not None
    page.pages["a"] = "Security engineer a. You hold a CISSP. You speak French."
    done = ad_text.fetch_ad(stored("a"), again=True)
    assert done.result == "fetched" and done.score == 70
    offer = stored("a")
    assert offer["description"].startswith("Security engineer a") and offer["ad_requirements"] is None
