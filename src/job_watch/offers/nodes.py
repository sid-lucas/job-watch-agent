from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

import feedparser
from bs4 import BeautifulSoup

from job_watch import config, stopping
from job_watch.llm import OVERLOADED_TOO_LONG, only_local_left, stop_cause
from job_watch.offers.criteria import Verdict
from job_watch.offers.scoring import ask, domain_kept, offer_query, offer_verdict
from job_watch.offers.state import JobState, Offer
from job_watch.offers.triage import TriageInput, triage_offers

from job_watch.offers import storage
from job_watch.offers.provisional import local_judge, redo, refresh_listed
from job_watch.report import say


def to_iso(rss_date: str) -> str:
    """Convert an RSS date (e.g. 'Sun, 22 Nov 2026 12:56:14 GMT') to ISO 8601."""
    try:
        return parsedate_to_datetime(rss_date).isoformat()
    except (TypeError, ValueError):
        return ""  # missing or malformed date


def parse_title(raw_title: str) -> tuple[str, str]:
    """Split 'Position @ Company [Salary]' into (position, company)."""
    title_part = raw_title.split(" [")[0]          # drop the salary
    if " @ " in title_part:
        position, company = title_part.split(" @ ", 1)
        return position.strip(), company.strip()
    return title_part.strip(), "unknown"


def clean_link(url: str) -> str:
    """Remove query parameters (utm tracking) from a URL."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def html_to_text(html: str) -> str:
    """Convert an HTML description to plain text."""
    return BeautifulSoup(html, "html.parser").get_text(separator="\n", strip=True)


def without_board_salary(description: str) -> str:
    """The description without the first line "Salary: ..." that the feed adds to every offer.

    That line is an estimate of the job board, not the employer's salary: the criteria about the
    salary must only read what the employer writes in the ad.
    """
    first, _, rest = description.partition("\n")
    return rest if first.strip().casefold().startswith("salary:") else description


def step(state: JobState, key: str, label: str, status: str, note: str = "", counts: dict | None = None) -> None:
    """Progress of one step of the run for the terminal app (state "on_step"; nothing without it).
    key: "rss:<feed>", "site:<company>", "triage", "score", "save"; status: "running" (again to change
    the note), "done", "failed"; note: what it does or what it gave (public run information).
    counts, when a source is done: where its offers go, {"listed", "known", "filtered": {reason: n},
    "deferred", "to_store"} (listed = known + filtered + deferred + to_store)."""
    if state.get("on_step"):
        state["on_step"](key, label, status, note, counts)


def wants(state: JobState, source: str) -> bool:
    """True when the run includes this source ("rss" or "career_sites"; both by default)."""
    return source in state.get("sources", ["rss", "career_sites"])


def fetch_rss(state: JobState) -> dict:
    """Node: read the RSS feeds of criteria.toml and convert each entry to an Offer (source: the feed name)."""
    if not wants(state, "rss"):
        say("fetch_rss: skipped")
        return {"offers": state.get("offers", [])}
    fetched = datetime.now(timezone.utc).isoformat()
    offers: list[Offer] = []
    known = storage.known_offers() if state.get("on_step") else set()     # counts for the app only
    for feed in config.SETTINGS.rss_feeds:
        if stopping.cancelled():
            say("fetch_rss: stopped now, the feeds left are read on the next run")
            break
        step(state, f"rss:{feed.name}", f"RSS {feed.name}", "running", "reading the feed...")
        entries = feedparser.parse(feed.url).entries
        for entry in entries:
            position, company = parse_title(entry.title)
            link = clean_link(entry.link)
            offers.append(Offer(
                key=storage.rss_key(link),
                title=position,
                company=company,
                location="unknown",     # the feed gives no location
                description=without_board_salary(html_to_text(entry.get("description", ""))),
                source=feed.name,
                link=link,
                published=to_iso(entry.get("published", "")),
                fetched=fetched,
            ))
        say(f"fetch_rss: {feed.name}: {len(entries)} offers")
        read = offers[len(offers) - len(entries):]
        already = sum((o["company"], o["key"]) in known for o in read)
        step(state, f"rss:{feed.name}", f"RSS {feed.name}", "done", f"{len(entries)} offers",
             {"listed": len(entries), "known": already, "filtered": {}, "deferred": 0, "to_store": len(entries) - already})
    return {"offers": state.get("offers", []) + offers}


def triage_rss(state: JobState) -> dict:
    """Node: triage of the new offers of the feeds whose "triage" flag is set (title, company; the feed
    gives no location), as for career sites. The offers of the other feeds keep no domain: kept."""
    offers = [dict(o) for o in state.get("offers", [])]
    known = storage.known_offers()
    triaged_feeds = {feed.name for feed in config.SETTINGS.rss_feeds if feed.triage}
    todo = [o for o in offers if o["source"] in triaged_feeds and (o["company"], o["key"]) not in known]
    if not todo:
        return {"offers": offers}
    step(state, "triage", "Triage (RSS)", "running", f"domain of {len(todo)} new offers...")
    try:
        stopping.check()
        verdicts = triage_offers([TriageInput(title=o["title"], location=o["location"], company=o["company"])
                                  for o in todo], log=lambda line: say(f"  {line}"))
    except stopping.Cancelled:                  # stopped now: none stored, all still new on the next run
        say(f"triage_rss: stopped now, {len(todo)} new RSS offers left for the next run")
        step(state, "triage", "Triage (RSS)", "done", f"stopped now: {len(todo)} new offers left for the next run")
        waiting = {id(o) for o in todo}
        return {"offers": [o for o in offers if id(o) not in waiting]}
    deferred = []                               # no model may decide: not stored, still new on the next run
    for offer, verdict in zip(todo, verdicts):
        offer.update(domain=verdict.domain, domain_model=verdict.model)
        if verdict.deferred:
            deferred.append(id(offer))
    left = f", {len(deferred)} deferred to the next run" if deferred else ""
    say(f"triage_rss: {len(todo) - len(deferred)} new RSS offers triaged{left}")
    step(state, "triage", "Triage (RSS)", "done", f"{len(todo) - len(deferred)} new offers triaged{left}")
    return {"offers": [o for o in offers if id(o) not in deferred], "stopped": stop_cause() if deferred else ""}


NOT_SCORED = Verdict(status="new", score=0, reasons=["not scored: no answers to the current questions"])


def score_offers(state: JobState) -> dict:
    """Node: the criteria of the user on each offer (offers/scoring.py).

    New RSS offers whose domain is kept are asked now (one LLM call each, on the feed description);
    career-site offers come with their answers (listing or detail page). Only new offers get a
    verdict: the offers already stored are passed on as they are (never asked, scored or stored again).
    An offer rejected by a local model is left out, and out of its listed offers: it stays new for Gemini.
    """
    known = storage.known_offers()

    def to_ask(offer: dict) -> bool:
        return ((offer["company"], offer["key"]) not in known and offer["source"] != "career_site"
                and "criteria_questions" not in offer and domain_kept(offer.get("domain")))
    overloaded = overloaded_stop(state)         # Gemini overloaded for a long time: nothing asked, all still new

    total = sum(to_ask(o) for o in state["offers"])
    step(state, "score", "Criteria", "running", f"criteria of {total} new RSS offers..." if total else "scores...")
    offers, asked, unanswered, deferred, new, set_aside = [], 0, 0, 0, 0, 0
    collections = {c.company: c for c in state.get("collections", [])}
    for original in state["offers"]:
        offer = dict(original)  # work on a copy, never modify the input state
        if (offer["company"], offer["key"]) in known:
            offers.append(offer)
            continue
        new += 1
        if to_ask(offer):
            if stopping.cancelled() or overloaded:     # not asked, still new on the next run
                deferred += 1
                continue
            asked += 1
            try:
                answers = ask(offer_query(offer), full_ad=False, progress=f"{asked}/{total}",
                              log=lambda line: say(f"  {line}"))
            except stopping.Cancelled:
                answers = None
            if answers is None:
                unanswered += 1
                deferred += 1           # not stored: still new on the next run
                continue
            offer.update(answers.model_dump())
        verdict = offer_verdict(offer) or NOT_SCORED
        offer.update(status=verdict.status, score=verdict.score, reasons=verdict.reasons)
        if verdict.status == "rejected" and local_judge(offer):
            set_aside += 1
            if offer["source"] == "career_site" and offer["company"] in collections:
                collections[offer["company"]].deferred.append(offer["key"])
            continue
        offers.append(offer)
    if set_aside:
        say(f"score_offers: {set_aside} offers set aside by the local model only, left for Gemini on the next run")
    deferred += set_aside
    scored = [o for o in offers if (o["company"], o["key"]) not in known]
    kept = sum(1 for o in scored if o["status"] == "new")
    answered = asked - unanswered
    say(f"score_offers: {new} new offers: {answered} asked, {kept} kept, {len(scored) - kept} rejected, "
        f"{deferred} deferred to the next run")
    step(state, "score", "Criteria", "done", f"{kept} kept, {len(scored) - kept} rejected"
         + (f", {deferred} deferred to the next run" if deferred else ""))
    return {"offers": offers, "collections": list(collections.values()),
            "stopped": state.get("stopped") or (stop_cause() if deferred else "")}


def overloaded_stop(state: JobState) -> bool:
    """The career sites stopped because Gemini stayed overloaded: the next steps ask it nothing."""
    return state.get("stopped") == OVERLOADED_TOO_LONG


# The steps after the save write offer by offer: stopped now, what they finished is kept
STOPPED_NOW = "stopped now (what was done before is kept)"


def redo_local(state: JobState) -> dict:
    """Node: the stored offers judged by a local model given to Gemini again (offers/provisional.py; the
    closed and dismissed ones left out). Not without Gemini, never on a collection stopped by the user."""
    if (state.get("stop") and state["stop"]()) or only_local_left() or overloaded_stop(state):
        return {}
    from job_watch.matching.links import inactive_offers     # statuses: data/personal/matching.db
    step(state, "redo", "Local results", "running", "judging again with Gemini what a local model judged...")
    try:
        summary = redo(inactive_offers(), log=lambda line: say(line), stop=state.get("stop"))
    except stopping.Cancelled:
        summary = STOPPED_NOW
    say(f"redo_local: {summary}")
    step(state, "redo", "Local results", "done", summary)
    return {}


def check_links(state: JobState) -> dict:
    """Node: offers no longer online -> closed (matching/links.py): the offers missing from complete
    readings of their list, then the LINK_CHECK_PER_RUN active ones checked the longest ago. Never on a
    collection stopped by the user."""
    if state.get("stop") and state["stop"]():
        say("check_links: skipped (collection stopped)")
        return {}
    from job_watch.matching.links import run_checks         # statuses: data/personal/matching.db
    step(state, "links", "Links", "running", "checking offer links...")
    try:
        summary = run_checks(state.get("collections", []), log=lambda line: say(line))
    except stopping.Cancelled:
        summary = STOPPED_NOW
    say(f"check_links: {summary}")
    step(state, "links", "Links", "done", summary)
    return {}


def fetch_missing_ads(state: JobState) -> dict:
    """Node: the pages of MISSING_DETAILS_PER_RUN offers without ad text opened again (offers/ad_text.py;
    the closed and dismissed ones left out). Never on a collection stopped by the user."""
    if (state.get("stop") and state["stop"]()) or only_local_left() or overloaded_stop(state):  # they need Gemini
        say("fetch_missing_ads: skipped (collection stopped)")
        return {}
    from job_watch.matching.links import inactive_offers     # statuses: data/personal/matching.db
    from job_watch.offers.ad_text import retry_missing
    step(state, "ads", "Ad texts", "running", "opening the pages of offers without ad text...")
    try:
        summary = retry_missing(config.MISSING_DETAILS_PER_RUN, inactive_offers(), log=lambda line: say(line),
                                stop=state.get("stop"))
    except stopping.Cancelled:
        summary = STOPPED_NOW
    say(f"fetch_missing_ads: {summary}")
    step(state, "ads", "Ad texts", "done", summary)
    return {}


def deduplicate(state: JobState) -> dict:
    """Node: remove offers with the same link, or the same company and title.

    An empty link (career-site offer without its own page) never makes two offers equal.
    """
    seen_links: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()

    unique = []
    for offer in state["offers"]:
        key = (offer["company"].lower(), offer["title"].lower())
        if (offer["link"] and offer["link"] in seen_links) or key in seen_keys:
            continue
        if offer["link"]:
            seen_links.add(offer["link"])
        seen_keys.add(key)
        unique.append(offer)

    say(f"deduplicate: {len(unique)} / {len(state['offers'])} offers unique")
    return {"offers": unique}


def save_results(state: JobState) -> dict:
    """Node: store offers in the local database (already known offers are skipped).

    The career-site collections go to listed_offers in the same transaction: an offer is
    marked as seen only once it is stored.
    """
    collections = state.get("collections", [])

    def write_listed(conn) -> None:
        from job_watch.list_agent.collect import save_collection     # career sites only
        for collection in collections:
            save_collection(conn, collection, commit=False)
            refresh_listed(conn, collection)

    step(state, "save", "Save", "running", "storing the offers...")
    new_offers = storage.save_offers(state["offers"], before_commit=write_listed if collections else None)
    say(f"save_results: {len(new_offers)} new offers stored, "
          f"{len(state['offers']) - len(new_offers)} already known"
          + (f", {len(collections)} career-site lists recorded" if collections else ""))
    step(state, "save", "Save", "done", f"{len(new_offers)} new offers stored, "
         f"{len(state['offers']) - len(new_offers)} already known")
    return {"new_offers": new_offers}