"""Offers stored without the text of their ad (career sites): why, and their page opened again.

At the collection (offers/career_sites.to_offers), an offer whose page was not read keeps the reason
in plain words (detail_note): no link on the list, a link to another site or shared by several offers,
the page budget of the run reached, the page refused (not allowed, redirected, title not found).

fetch_ad opens the page again with the same detail phase as a run (list_agent/detail.open_detail:
BrowserSession, robots.txt, the host of the link only, one observation, no click, the title checked
in the page), only for a link on the site of the company's job list in the registry. A page
accepted: its text is stored and the criteria are asked again on it (one LLM call, public data), so
its score and verdict are those of an offer read in full. A page refused: one more try, and the
reason. Never retried by a collection: no link, a link to another site, MISSING_DETAILS_TRIES pages
refused (the detail of the app still can).

again=True (the detail of the app, an offer matched on too few must requirements): the page of an
offer with its text is read again the same way. The same text: nothing changes. Another text: stored
as above, and its stored requirements are cleared, so that the next match extracts them again.
"""
import json
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

from job_watch import config, stopping
from job_watch.list_agent.detail import DetailPage, open_detail
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers import storage
from job_watch.offers.ask_criteria import OfferInput
from job_watch.offers.dates import posted_in_text
from job_watch.offers.scoring import ask, offer_verdict
from job_watch.registry.store import load_registry
from job_watch.web.click_rules import site_domain

SKIPPED_WORDS = {"no_link": "no link on the list", "other_site": "link to another site than the job list",
                 "shared_link": "link shared by several offers", "budget": "page budget of the run reached"}
PAGE_WORDS = {"not_allowed": "page not allowed", "redirected": "page redirected to another site",
              "title_not_found": "title not found in the page"}
NEVER_RETRIED = ("no link on the list", "link to another site than the job list")


class AdFetch(BaseModel):
    result: Literal["fetched", "unchanged", "refused", "skipped", "deferred"]
    note: str = ""                          # why not, or what the criteria gave
    score: int | None = None                # after the criteria on the text
    status: str = ""


def page_note(page: DetailPage) -> str:
    """Why a page was not read, in plain words."""
    words = PAGE_WORDS.get(page.failure or "", page.failure or "")
    return f"{words} ({page.detail[:80]})" if page.detail and page.failure != "title_not_found" else words


def _list_url(company: str) -> str:
    entry = load_registry().get(company) or {}
    return entry.get("jobs_url") or "" if entry.get("status") == "ok" else ""


def _save_note(offer: dict, note: str, tried: bool) -> None:
    conn = storage.connect()
    try:
        if tried:
            conn.execute("UPDATE offers SET detail_note = ?, detail_tries = coalesce(detail_tries, 0) + 1, "
                         "detail_tried = ? WHERE company = ? AND key = ?",
                         (note, datetime.now(timezone.utc).isoformat(), offer["company"], offer["key"]))
        else:
            conn.execute("UPDATE offers SET detail_note = ? WHERE company = ? AND key = ?",
                         (note, offer["company"], offer["key"]))
        conn.commit()
    finally:
        conn.close()


def fetch_ad(offer: dict, log: Callable[[str], None] | None = None, again: bool = False,
             **session_options) -> AdFetch:
    """Open the page of one stored offer and store its text and the criteria asked on it (see the
    module docstring). again: also when its text is stored (read again)."""
    if offer.get("description") and not again:
        return AdFetch(result="skipped", note="ad text already stored")
    if offer.get("source") != "career_site":
        return AdFetch(result="skipped", note="not a career-site offer")
    link, list_url = offer.get("link") or "", _list_url(offer["company"])
    if not list_url:
        return AdFetch(result="skipped", note="company not collected from the registry")
    for note, wrong in ((NEVER_RETRIED[0], not link),
                        (NEVER_RETRIED[1], bool(link) and site_domain(link) != site_domain(list_url))):
        if wrong:
            _save_note(offer, note, tried=False)
            return AdFetch(result="skipped", note=note)
    listed = CheckedOffer(title=offer["title"], location=offer.get("location") or "", link=link, reference="",
                          verified=True, key=offer["key"], domain=offer.get("domain") or "")
    page = open_detail(listed, list_url, **session_options)
    if page.failure:
        note = page_note(page)
        _save_note(offer, note, tried=True)
        return AdFetch(result="refused", note=note)
    if page.text == offer.get("description"):
        return AdFetch(result="unchanged", note="the page has not changed since it was read")
    query = OfferInput(company=offer["company"], title=offer["title"], location=offer.get("location") or "",
                       ad=page.text)
    asked = ask(query, full_ad=not page.truncated, log=log)
    if asked is None:                       # as the detail phase: nothing stored, tried again later
        return AdFetch(result="deferred", note="criteria deferred: Gemini gave no answer (try again later)")
    posted = posted_in_text(page.text, datetime.now(timezone.utc).date())
    found = dict(offer, description=page.text) | ({"published": posted.isoformat()} if posted else {})
    if asked.criteria_answers is not None:
        found.update(asked.model_dump())
    found_verdict = offer_verdict(found)
    conn = storage.connect()
    try:
        conn.execute("UPDATE offers SET description = ?, detail_note = '', detail_tried = ?, "
                     "detail_tries = coalesce(detail_tries, 0) + 1, published = CASE WHEN ? != '' THEN ? "
                     "ELSE published END, ad_requirements = NULL, ad_requirements_model = NULL, "
                     "ad_requirements_prompt = NULL WHERE company = ? AND key = ?",
                     (page.text, datetime.now(timezone.utc).isoformat(), posted.isoformat() if posted else "",
                      posted.isoformat() if posted else "", offer["company"], offer["key"]))
        if asked.criteria_answers is not None:
            conn.execute("UPDATE offers SET criteria_questions = ?, criteria_answers = ?, criteria_model = ?, "
                         "full_ad = ? WHERE company = ? AND key = ?",
                         (asked.criteria_questions, json.dumps([a.model_dump() for a in asked.criteria_answers], ensure_ascii=False),
                          asked.criteria_model, int(asked.full_ad), offer["company"], offer["key"]))
        if found_verdict is not None:
            conn.execute("UPDATE offers SET status = ?, score = ?, reasons = ? WHERE company = ? AND key = ?",
                         (found_verdict.status, found_verdict.score,
                          json.dumps(found_verdict.reasons, ensure_ascii=False), offer["company"], offer["key"]))
        conn.commit()
    finally:
        conn.close()
    if asked.criteria_answers is None:
        return AdFetch(result="fetched", note="criteria on the page failed: the former answers kept",
                       score=offer.get("score"), status=offer.get("status") or "")
    return AdFetch(result="fetched", score=found_verdict.score if found_verdict else None,
                   status=found_verdict.status if found_verdict else "")


def to_retry(skip: set[tuple[str, str]] = frozenset()) -> list[dict]:
    """The kept career-site offers without ad text that a collection opens again: not in skip (closed or
    dismissed), not never-retried, fewer than MISSING_DETAILS_TRIES pages refused; tried the longest
    ago first, then the best score."""
    found = [o for o in storage.kept_offers(source="career_site")
             if not o.get("description") and (o["company"], o["key"]) not in skip
             and (o.get("detail_note") or "") not in NEVER_RETRIED
             and (o.get("detail_tries") or 0) < config.MISSING_DETAILS_TRIES]
    return sorted(found, key=lambda o: (o.get("detail_tried") or "", -(o.get("score") or 0)))


def retry_missing(count: int, skip: set[tuple[str, str]] = frozenset(), log: Callable[[str], None] = lambda line: None,
                  pause: float = config.DETAIL_PAUSE_SECONDS, sleep: Callable[[float], None] | None = None,
                  stop: Callable[[], bool] | None = None) -> str:
    """The pages of count offers without ad text opened again (to_retry), a pause between two pages."""
    fetched = refused = 0
    for number, offer in enumerate(to_retry(skip)[:count]):
        if stop and stop():
            break
        if number:
            (sleep or stopping.sleep)(pause)
        done = fetch_ad(offer, log=log)
        fetched += done.result == "fetched"
        refused += done.result == "refused"
        result = (f"fetched, score {done.score}" if done.result == "fetched" and done.status == "new"
                  else "fetched, now rejected" if done.result == "fetched" else f"{done.result}: {done.note}")
        log(f"  ad text {number + 1}: {offer['company']} {offer['title'][:50]!r} {result}")
    return f"{fetched} ad texts fetched, {refused} pages refused"
