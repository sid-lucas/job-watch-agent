"""The criteria of the user applied to the offers of the pipeline: ask the LLM once, store the raw
answers with the offer, check them and score in code (again at any time, without LLM).

    listing (career sites): domain kept? then the criteria on the listing data, in batches of
                            config.CRITERIA_BATCH_SIZE titles for Gemini (a title without a valid answer
                            in its batch is asked alone); a reject sets the offer aside before its page
                            is opened
    detail page:            the criteria again on the page text (the whole ad): these answers win
    RSS:                    domain kept? then the criteria on the feed description (not known to be
                            the whole ad: absence criteria never count)

An offer whose domain is not kept is never asked (no LLM call). The stored answers carry the
fingerprint of the questions: they are used only while the questions are the same.

Without an answer of Gemini, and without a local model measured and allowed to replace it
(llm.decision_models), an offer is deferred: not stored, so it stays new and is asked on the next run.
What a local model decided is provisional (offers/provisional.py): an offer it sets aside is deferred
too, one it keeps is stored and given to Gemini again later.
"""
import time
from collections.abc import Callable
from datetime import date, datetime

from pydantic import BaseModel

from job_watch import config
from job_watch.llm import calls_since, is_local, local_decides, model_calls
from job_watch.offers.ask_criteria import OfferInput, answer_offer, ask_listing_batch, check_offer
from job_watch.offers.criteria import Answer, Verdict, judge
from job_watch.offers.dates import posted_in_text
from job_watch.offers.prefilter import ad_language_reason


class Asked(BaseModel):
    """What is stored with an offer after the LLM was asked."""
    criteria_questions: str             # fingerprint of the questions (Settings.questions_id)
    criteria_answers: list[Answer] | None   # raw answers of the LLM (untrusted); None: every model failed
    criteria_model: str                 # model that answered ("" when every model failed)
    full_ad: bool                       # the text was the whole ad (an offer page read)


def domain_kept(domain: str | None) -> bool:
    """No domain (not triaged, or no valid answer): kept, never set aside on what is not known. The
    database stores a missing domain as "": the same as None."""
    return not domain or domain in config.SETTINGS.kept_domains


def domain_rejection(domain: str | None) -> Verdict | None:
    if domain_kept(domain):
        return None
    return Verdict(status="rejected", score=0, reasons=[f"rejected: domain not kept | {domain!r}"])


def ask(query: OfferInput, full_ad: bool, log: Callable[[str], None] | None = None,
        progress: str = "") -> Asked | None:
    """One LLM call: the criteria answered for this offer, with the model that answered.

    None: deferred (no cloud model answered, and no local model may replace it).
    log: optional, receives one line: progress, title, model and duration.
    An ad written in a language the user does not accept (config.AD_LANGUAGES) is not sent: no answers,
    and verdict() sets it aside.
    """
    if language := ad_language_reason(query.ad, config.AD_LANGUAGES):
        if log:
            log(f"criteria{' ' + progress if progress else ''}: {query.title[:60]!r} {language}, not asked")
        return Asked(criteria_questions=config.SETTINGS.questions_id, criteria_answers=[], criteria_model="",
                     full_ad=full_ad)
    label = f"criteria{' ' + progress if progress else ''}: {query.title[:60]!r}"
    before, start = model_calls(), time.monotonic()
    _, raw = answer_offer(config.SETTINGS, query, full_ad=full_ad)
    if raw is None and not local_decides():
        if log:
            log(f"{label} deferred to the next run (no cloud model answered)")
        return None
    model = next((name for name in calls_since(before) if " " not in name), "") if raw is not None else ""
    if log:
        answered = "every model failed" if raw is None else model or "answered (model not recorded)"
        log(f"{label} {answered}, {time.monotonic() - start:.1f} s")
        if raw is not None:
            _log_checks(query, full_ad, raw, log)
    return Asked(criteria_questions=config.SETTINGS.questions_id, criteria_answers=raw, criteria_model=model,
                 full_ad=full_ad)


def _log_checks(query: OfferInput, full_ad: bool, raw: list[Answer], log: Callable[[str], None]) -> None:
    """What the checks of the code changed in the answers, in the run journal."""
    for checked in check_offer(config.SETTINGS, query, full_ad, raw):
        if checked.note:
            log(f"  checked: {checked.note}")


def ask_listings(queries: list[OfferInput], log: Callable[[str], None] | None = None) -> list[Asked | None]:
    """The criteria on listing data (no ad text) for several offers, in the same order (None: deferred).
    Gemini gets config.CRITERIA_BATCH_SIZE titles per call; a title without a valid answer in its batch
    (a broken answer, an id missing, unknown or repeated) is asked alone, as is every title when no Gemini
    model can answer (the local model reads one title per call)."""
    found: list[Asked | None] = []
    size, batches = max(1, config.CRITERIA_BATCH_SIZE), -(-len(queries) // max(1, config.CRITERIA_BATCH_SIZE))
    for number, first in enumerate(range(0, len(queries), size), 1):
        batch = queries[first:first + size]
        before, start = model_calls(), time.monotonic()
        answers = ask_listing_batch(config.SETTINGS, batch) if size > 1 else {}
        model = next((name for name in calls_since(before) if " " not in name), "")
        alone = [index for index in range(len(batch)) if index not in answers]
        if log and model:
            log(f"criteria batch {number}/{batches}: {len(batch)} titles, {model}, {time.monotonic() - start:.1f} s"
                + (f", {len(alone)} re-judged alone" if alone else ""))
        for index, query in enumerate(batch):
            if index in answers:
                if log:
                    _log_checks(query, False, answers[index], log)
                found.append(Asked(criteria_questions=config.SETTINGS.questions_id, criteria_answers=answers[index],
                                   criteria_model=model, full_ad=False))
            else:
                found.append(ask(query, full_ad=False, log=log, progress=f"{first + index + 1}/{len(queries)}"))
    return found


def _day(value: str | None) -> date | None:
    try:
        return datetime.fromisoformat(value).date() if value else None
    except ValueError:
        return None


def posted_date(offer: dict) -> date | None:
    """Publication date: the one of the source (RSS feed), else a relative date of the stored page
    text of a career-site offer, counted back from the day it was fetched."""
    if published := _day(offer.get("published")):
        return published
    fetched = _day(offer.get("fetched"))
    if offer.get("source") == "career_site" and offer.get("description") and fetched:
        return posted_in_text(offer["description"], fetched)
    return None


def verdict(query: OfferInput, asked: Asked | None, domain: str | None, posted: date | None = None,
            today: date | None = None) -> Verdict | None:
    """Verdict from the stored answers, checked again by the code. None when the answers were given
    to other questions (the offer must be asked again to be scored). An ad written in a language the user
    does not accept is set aside first, whatever the answers."""
    rejected = domain_rejection(domain)
    if rejected:
        return rejected
    if language := ad_language_reason(query.ad, config.AD_LANGUAGES):
        return Verdict(status="rejected", score=0, reasons=[f"rejected: {language}"])
    if asked is None or asked.criteria_questions != config.SETTINGS.questions_id:
        return None
    checked = check_offer(config.SETTINGS, query, asked.full_ad, asked.criteria_answers)
    return judge(config.SETTINGS, checked, query.company, posted, today or date.today())


def screen_listings(offers: list, company: str, log: Callable[[str], None] | None = None) -> list[bool]:
    """New offers of a career-site list (list_agent.extraction.CheckedOffer): domain, then the criteria
    on the listing data (ask_listings). Sets offer.asked and offer.rejected_by (empty: kept for the detail).
    One flag per offer, False when it must stay new: criteria deferred to the next run, or set aside by a
    local model (Gemini judges it later)."""
    asking = [offer for offer in offers if domain_kept(offer.domain)]
    queries = [OfferInput(company=company, title=offer.title, location=offer.location) for offer in asking]
    asked = dict(zip(map(id, asking), zip(queries, ask_listings(queries, log=log))))
    kept = []
    for offer in offers:
        if id(offer) not in asked:
            offer.rejected_by = domain_rejection(offer.domain).reasons
            kept.append(not is_local(offer.domain_model))
            continue
        query, offer.asked = asked[id(offer)]
        if offer.asked is None:
            kept.append(False)
            continue
        found = verdict(query, offer.asked, offer.domain)
        offer.rejected_by = found.reasons if found and found.status == "rejected" else []
        kept.append(not (offer.rejected_by and is_local(offer.asked.criteria_model)))
    return kept


def screen_listed(offer, company: str, log: Callable[[str], None] | None = None) -> bool:
    """One new offer of a career-site list (screen_listings)."""
    return screen_listings([offer], company, log=log)[0]


# ---------- offers of the pipeline (dicts, as stored) ----------

def offer_query(offer: dict) -> OfferInput:
    return OfferInput(company=offer["company"], title=offer["title"], location=offer.get("location") or "",
                      ad=offer.get("description") or "")


def stored_asked(offer: dict) -> Asked | None:
    if not offer.get("criteria_questions"):
        return None
    return Asked(criteria_questions=offer["criteria_questions"], criteria_answers=offer.get("criteria_answers"),
                 criteria_model=offer.get("criteria_model") or "", full_ad=bool(offer.get("full_ad")))


def full_ad_of(offer: dict) -> bool:
    """Whether the stored description is the whole ad: as stored with the answers, else a career-site
    page text (an RSS description is not known to be the whole ad)."""
    if offer.get("criteria_questions"):
        return bool(offer.get("full_ad"))
    return offer.get("source") == "career_site" and bool(offer.get("description"))


def offer_verdict(offer: dict, today: date | None = None) -> Verdict | None:
    return verdict(offer_query(offer), stored_asked(offer), offer.get("domain"), posted_date(offer), today)
