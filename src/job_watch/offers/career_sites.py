"""Node fetch_career_sites: the list agent and the detail phase for each company of the registry.

Each company with status "ok" and a jobs_url is collected (list agent, extraction, listed_offers,
filter), then the new offers kept by the filter go through the detail phase. They become
offers (source "career_site") and follow the same funnel as RSS offers: keywords, duplicates,
flags and score, storage, display. An offer without detail is still stored and scored on its
title, company and location.

A company that fails is logged and skipped: the others are still collected. Nothing is
written here: save_results stores the offers and listed_offers together, at the end.
A company whose list was read completely less than config.COLLECT_SKIP_HOURS ago is skipped
(companies_to_read), unless the state asks to read every list (read_all): a stopped collection goes on
where it stopped. A company whose robots.txt or start page is behind a Cloudflare challenge is put aside
config.CHALLENGE_PAUSE_DAYS days (never solved, never waited for), then set aside after SET_ASIDE_AFTER in a row.
When only the local model is left (Gemini key refused, quota spent...), the run stops after the
current company, unless the user allowed the local model (llm.stop_cause). Stopped now by the user
(stopping.py): the company in progress is dropped (nothing of it stored or recorded as seen, read
again on the next run), the companies finished before are kept.
"""
import difflib
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

from job_watch.list_agent.collect import (CompanyCollection, DetailCollection, collect_company, collect_details,
                                         prefiltered)
from job_watch.list_agent.detail import plan_details
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.list_agent.state import LLM_FAILED
from job_watch.offers.ad_text import SKIPPED_WORDS, page_note
from job_watch import config, stopping
from job_watch import llm
from job_watch.llm import stop_cause
from job_watch.offers import storage
from job_watch.offers.dates import posted_in_text
from job_watch.offers.listed import (SET_ASIDE_AFTER, Failures, clear_site_failures, complete_reading,
                                     connect as connect_listed, failures_read_only, partly_read, read_recently,
                                     record_site_failure, site_failures, site_or_budget_stop, stored_asked,
                                     stored_readings_read_only)
from job_watch.offers.nodes import score_offers, step, wants
from job_watch.report import failure, say
from job_watch.offers.state import JobState, Offer
from job_watch.registry.store import load_registry
from job_watch.web import access

SOURCE = "career_site"
CHALLENGE_NOTE = "protected by Cloudflare, check it by hand"     # a company set aside after challenges in a row


def registry_companies(registry: dict, only: list[str] | None = None) -> list[tuple[str, str]]:
    """(company, jobs_url) of the registry entries that can be collected, in registry order."""
    wanted = None if only is None else {name.casefold() for name in only}
    return [(company, entry["jobs_url"]) for company, entry in registry.items()
            if entry.get("status") == "ok" and entry.get("jobs_url")
            and (wanted is None or company.casefold() in wanted)]


def companies_to_read(registry: dict, only: list[str] | None = None, read_all: bool = False
                      ) -> tuple[list[tuple[str, str]], list[str], dict[str, str]]:
    """(company, jobs_url) to read, the companies skipped: read completely or partly (listed.partly_read), or
    failed because of the site (site_failure), less than config.COLLECT_SKIP_HOURS ago; and the companies set aside, to check: failed
    SET_ASIDE_AFTER times in a row on their job list URL, with their last error. read_all: none skipped or set
    aside; 0 hours: none skipped."""
    companies = registry_companies(registry, only)
    if read_all or not companies:
        return companies, [], {}
    conn = connect_listed()
    try:
        failures = {name: found for name, found in site_failures(conn).items()
                    if found.url == dict(companies).get(name)}           # another URL: from zero
        recent = read_recently(conn, config.COLLECT_SKIP_HOURS) if config.COLLECT_SKIP_HOURS else set()
    finally:
        conn.close()
    to_check = {name: to_check_note(found) for name, found in failures.items() if found.failures >= SET_ASIDE_AFTER}
    recent |= paused_by_challenge(failures)
    if config.COLLECT_SKIP_HOURS:
        since = datetime.now(timezone.utc) - timedelta(hours=config.COLLECT_SKIP_HOURS)
        recent |= {name for name, found in failures.items() if datetime.fromisoformat(found.attempted_at) >= since}
    recent -= set(to_check)
    return ([c for c in companies if c[0] not in recent and c[0] not in to_check],
            [name for name, _ in companies if name in recent], to_check)


def companies_to_check(registry: dict) -> dict[str, str]:
    """The companies set aside (failed SET_ASIDE_AFTER times in a row on their URL) with their last error,
    read only (the Sources list of the app)."""
    urls = dict(registry_companies(registry))
    return {name: to_check_note(found) for name, found in failures_read_only().items()
            if found.url == urls.get(name) and found.failures >= SET_ASIDE_AFTER}


def challenged(error: str) -> bool:
    """A failure of a site behind a Cloudflare challenge (its robots.txt or its start page)."""
    return access.CHALLENGE in error


def to_check_note(found: Failures) -> str:
    """What is said of a company set aside: its last error, or the note of a site protected by Cloudflare."""
    return CHALLENGE_NOTE if challenged(found.last_error) else found.last_error


def paused_by_challenge(failures: dict[str, Failures]) -> set[str]:
    """The companies whose last failure, less than config.CHALLENGE_PAUSE_DAYS ago, was a challenge."""
    since = datetime.now(timezone.utc) - timedelta(days=config.CHALLENGE_PAUSE_DAYS)
    return {name for name, found in failures.items()
            if challenged(found.last_error) and datetime.fromisoformat(found.attempted_at) >= since}


# Errors of a page that say the network of this computer is down, not the site
_OWN_NETWORK = re.compile(r"ERR_INTERNET_DISCONNECTED|ERR_NETWORK_CHANGED|ERR_NETWORK_ACCESS_DENIED"
                          r"|ERR_PROXY_CONNECTION_FAILED")


def failed_stop(stop: str) -> bool:
    """A stop of the list agent that is a failure (of the site or not): the browser session, or an error."""
    return stop.startswith("session error:") or stop == "error"


def site_failure(stop: str = "", error: BaseException | None = None) -> str:
    """Why a reading failed because of the site ("" when it did not fail, or not clearly because of the site):
    the browser session refused (start URL not allowed by robots.txt or a blocked domain...), the list agent
    stopped on an error with Gemini still there, or an error while the list was read. Never: Gemini lost for
    the run (billing, quotas, key, network), a stop by the user, the network of this computer, a robots.txt
    that could not be read (left for the next run: a bot protection may answer one client and not another)."""
    if stopping.cancelled() or llm.local_only_cause():
        return ""
    if error is not None:
        text = f"{type(error).__name__}: {error}"
        if challenged(text):                    # not a temporary failure: counted, put aside
            return text
        return "" if _OWN_NETWORK.search(text) or access.UNREADABLE in text else text
    if failed_stop(stop) and challenged(stop):
        return stop
    if not failed_stop(stop) or _OWN_NETWORK.search(stop) or access.UNREADABLE in stop:
        return ""
    return stop if stop != "error" else "the list agent stopped before the end (error)"


def reading_outcome(collection: CompanyCollection) -> tuple[str, bool]:
    """(failure of the site, success) of a reading, for the failures in a row (counted). Gemini lost or a stop
    by the user: neither. Offers found: a success, even when the list was not read to its end. No offer and a
    stop by the site or a budget of the list agent: a failure of the site."""
    if stopping.cancelled() or llm.local_only_cause():
        return "", False
    if collection.offers:
        return "", True
    if collection.stop == LLM_FAILED:           # no model answered a turn (Gemini, Kie): not the site
        return "", False
    if failed := site_failure(collection.stop):
        return failed, False
    empty_list = not complete_reading(collection.stop, collection.stated_total, 0, collection.failed_chunks,
                                      collection.read_model)            # read to its end: no offer today
    gemini_all_along = not collection.failed_chunks and not collection.read_model
    if not empty_list and gemini_all_along and site_or_budget_stop(collection.stop):
        return f"no offer found: the list agent stopped before the end ({collection.stop})", False
    return "", not failed_stop(collection.stop)


def partly_read_note(collection: CompanyCollection) -> str:
    """"partly read (25 of 69), next try after 20 h" for a reading that is not complete but counts as an
    attempt (listed.partly_read), "" otherwise."""
    found = len(collection.offers)
    if not complete_reading(collection.stop, collection.stated_total, found, collection.failed_chunks,
                            collection.read_model):
        return ""
    if not partly_read(collection.stop, found, collection.failed_chunks, collection.read_model,
                       len(set(collection.deferred))):
        return ""
    count = f"{found} of {collection.stated_total}" if collection.stated_total else f"{found} found"
    after = f"after {config.COLLECT_SKIP_HOURS:g} h" if config.COLLECT_SKIP_HOURS else "on the next run"
    return f"partly read ({count}), next try {after}"


class ListsState(BaseModel):
    """Where the company lists of the registry stand (Home), read only."""
    lists: int = 0              # companies that can be collected (status ok, a job list)
    recent: int = 0             # of them, read completely less than COLLECT_SKIP_HOURS ago: skipped by r
    incomplete: int = 0         # of them, never read, or not completely at their last reading
    blocked: int = 0            # registry entries blocked (robots.txt or bot protection)


def lists_state(registry: dict) -> ListsState:
    """The lists of the registry and their last readings (no database created)."""
    names = [name for name, _url in registry_companies(registry)]
    latest, recent = stored_readings_read_only(config.COLLECT_SKIP_HOURS)
    return ListsState(lists=len(names), recent=sum(name in recent for name in names) if config.COLLECT_SKIP_HOURS else 0,
                      incomplete=sum(not latest.get(name, ("", False, False))[1] for name in names),
                      blocked=sum(entry.get("status") == "blocked" for entry in registry.values()))


def skipped_line(skipped: list[str]) -> str:
    paused = paused_by_challenge(failures_read_only()) & set(skipped)
    parts = [f"{len(skipped) - len(paused)} skipped, read less than {config.COLLECT_SKIP_HOURS:g} h ago"
             ] if len(skipped) > len(paused) else []
    if paused:
        parts.append(f"{len(paused)} behind a {access.CHALLENGE} (put aside {config.CHALLENGE_PAUSE_DAYS} days)")
    return ", ".join(parts)


def why_not_collected(registry: dict, requested: list[str]) -> list[str]:
    """One line per requested company that registry_companies() leaves out, with the reason."""
    by_name = {name.casefold(): name for name in registry}
    lines = []
    for wanted in requested:
        name = by_name.get(wanted.casefold())
        if name is None:
            keys = difflib.get_close_matches(wanted.casefold(), list(by_name), n=3, cutoff=0.6)
            keys += [k for k in by_name if wanted.casefold() in k and k not in keys]     # "Rolex" in "Rolex SA"
            hint = f"; close names: {', '.join(by_name[k] for k in keys[:3])}" if keys else ""
            lines.append(f"{wanted}: not in the registry{hint}")
            continue
        entry = registry[name]
        if entry.get("status") != "ok":
            lines.append(f"{name}: registry status {entry.get('status')!r} (only 'ok' is collected)")
        elif not entry.get("jobs_url"):
            lines.append(f"{name}: no jobs_url in the registry")
    return lines


def to_offers(collection: CompanyCollection, details: DetailCollection, fetched: str) -> list[Offer]:
    """New offers kept by the filter, as offers of the graph: the criteria answered on the page when it was
    read, else those answered on the listing data. The page text is kept as the description."""
    by_key = {d.key: d for d in details.details}
    why_no_text = {s.key: SKIPPED_WORDS[s.reason] for s in details.skipped if s.reason in SKIPPED_WORDS}
    why_no_text |= {p.key: page_note(p) for p in details.refused_pages}
    offers = []
    for listed in collection.new_kept:
        text = details.texts.get(listed.key, "")
        posted = posted_in_text(text, datetime.fromisoformat(fetched).date()) if text else None
        offer = Offer(key=listed.key, title=listed.title, company=collection.company, location=listed.location,
                      description=text, source=SOURCE, link=listed.link,
                      published=posted.isoformat() if posted else "",
                      fetched=fetched, list_url=collection.url, domain=listed.domain,
                      domain_model=listed.domain_model, read_model=collection.read_model)
        if not text and listed.key in why_no_text:
            offer["detail_note"] = why_no_text[listed.key]
            offer["detail_tries"] = int(listed.key in {p.key for p in details.refused_pages})
        asked = by_key[listed.key].asked if listed.key in by_key else listed.asked
        if asked is not None:
            offer.update(asked.model_dump())
        offers.append(offer)
    return offers


# ---------- listed offers kept again later, never opened ----------

class MissingDetails(BaseModel):
    companies: int
    pages_to_open: int                  # also the criteria calls (one per page accepted)
    skipped: dict[str, int]             # offers not opened: no link, other site... stored without detail;
                                        # "budget": left for the next --open-details
    not_in_registry: list[str]          # companies whose job list is not in the registry ("ok"): left as they are
    stored: int = 0                     # offers written to offers
    deferred: int = 0                   # criteria waiting for the next run (no answer of Gemini)


def _missing_by_company() -> dict[str, list[CheckedOffer]]:
    """Listed offers kept by the filter (rescore) that are not in offers: set aside when first seen,
    kept again by a later change of the criteria, so their page was never opened."""
    conn = connect_listed()
    conn.row_factory = sqlite3.Row
    try:
        stored = {(r[0], r[1]) for r in conn.execute("SELECT company, key FROM offers")}
        rows = conn.execute("SELECT * FROM listed_offers WHERE kept = 1 ORDER BY company, first_seen").fetchall()
    finally:
        conn.close()
    missing: dict[str, list[CheckedOffer]] = {}
    for row in rows:
        if (row["company"], row["key"]) in stored:
            continue
        missing.setdefault(row["company"], []).append(CheckedOffer(
            title=row["title"], location=row["location"], link=row["link"], reference="",
            verified=bool(row["verified"]), key=row["key"], domain=row["domain"],
            triage_reason=row["triage_reason"] or "", asked=stored_asked(row)))
    return missing


def open_missing_details(write: bool = True) -> MissingDetails:
    """Open the pages of the listed offers kept again later (see _missing_by_company), with the same
    detail phase as a run: own link on the list's domain, not shared, MAX_DETAIL_PAGES per company,
    pause, BrowserSession guard and robots.txt, title check; criteria on the page text, then stored
    in offers with their score (without detail: the answers on the listing data). write=False: count
    only, nothing opened, no LLM call."""
    registry = dict(registry_companies(load_registry()))
    missing = _missing_by_company()
    fetched = datetime.now(timezone.utc).isoformat()
    report = MissingDetails(companies=0, pages_to_open=0, skipped={},
                            not_in_registry=sorted(c for c in missing if c not in registry))
    found: list[Offer] = []
    for company, offers in missing.items():
        if company not in registry:
            continue
        report.companies += 1
        keys = [o.key for o in offers]
        collection = CompanyCollection(company=company, url=registry[company], stop="rescore", pages_reached=0,
                                       offers=offers, new_keys=keys, seen=fetched, new_kept=list(offers),
                                       failed_chunks=0, model_calls={}, seconds=0)
        plan = plan_details(offers, keys, keys, registry[company])
        report.pages_to_open += len(plan.to_open)
        for skipped in plan.skipped:
            report.skipped[skipped.reason] = report.skipped.get(skipped.reason, 0) + 1
        if not write:
            continue
        say(f"  {company}: {len(plan.to_open)} pages to open, {len(plan.skipped)} offers without detail")
        details = collect_details(collection, log=log)
        report.deferred += len(details.deferred)
        waiting = set(details.deferred) | {s.key for s in plan.skipped if s.reason == "budget"}
        collection.new_kept = [o for o in offers if o.key not in waiting]
        found += to_offers(collection, details, fetched)
    if write and found:
        scored = score_offers({"offers": found})["offers"]
        report.stored = len(storage.save_offers(scored))
    return report


def source_counts(collection: CompanyCollection, to_store: int) -> dict:
    """Where the offers of one company list go (terminal app): already known, filtered out at the
    listing (by reason: country or seniority by the pre-filter of the code, domain not kept, or a reject
    criterion), deferred to the next run, to store."""
    new = set(collection.new_keys)
    aside = [o for o in collection.offers if o.key in new and o.rejected_by]
    by_code = prefiltered(aside, new)
    domain = sum(o.rejected_by[0].startswith("rejected: domain not kept") for o in aside)
    deferred = len(set(collection.deferred))
    return {"listed": len(collection.offers),
            "known": len(collection.offers) - len(new | set(collection.deferred)),
            "filtered": {**by_code, "domain": domain, "criteria": len(aside) - domain - sum(by_code.values())},
            "deferred": deferred, "to_store": to_store}


# Companies in a row left for the next run because Gemini stayed overloaded (llm.OVERLOAD_MAX_WAIT_PER_COMPANY):
# the collection stops there
OVERLOADED_COMPANIES_STOP = 3


def log(line: str) -> None:
    say(f"    {line}")


def dropped(state: JobState, key: str, company: str, after: int) -> None:
    """The company in progress when the user stopped now: nothing of it kept, read again on the next run."""
    say(f"  {company}: stopped now, nothing of it kept (read again on the next run)"
        + (f"; {after} companies left for the next run" if after else ""))
    step(state, key, company, "stopped", "stopped now: read again on the next run")


def fetch_career_sites(state: JobState) -> dict:
    """Node: collect each company of the registry, then add its new kept offers to the state."""
    offers = list(state.get("offers", []))
    if not wants(state, "career_sites"):
        say("fetch_career_sites: skipped")
        return {"offers": offers}
    registry = load_registry()
    companies, skipped, to_check = companies_to_read(registry, state.get("companies"), bool(state.get("read_all")))
    say(f"fetch_career_sites: {len(companies)} companies" + (f", {skipped_line(skipped)}" if skipped else "")
        + (f", {len(to_check)} set aside (to check)" if to_check else ""))
    for company, error in to_check.items():
        step(state, f"site:{company}", company, "stopped", f"to check ({SET_ASIDE_AFTER} failures in a row): {error}")
    for line in why_not_collected(registry, state.get("companies") or []):
        say(f"  not collected: {line}")
    fetched = datetime.now(timezone.utc).isoformat()
    collections = list(state.get("collections", []))
    conn, left = connect_listed(), []
    if state.get("read_all"):                   # [R], --all: the failures in a row start again from zero
        clear_site_failures(conn, [name for name, _ in companies])
    overloaded, stopped = 0, ""          # companies in a row left for an overload; why the run stopped there
    try:
        for number, (company, url) in enumerate(companies, 1):
            if cause := stop_cause():
                left += [name for name, _ in companies[number - 1:]]
                say(f"  stopped, only the local model is left ({cause}): "
                    f"{len(companies) - number + 1} companies left for the next run")
                break
            if (state.get("stop") and state["stop"]()) or stopping.stop_requested():
                say(f"  stopped: {len(companies) - number + 1} companies left for the next run")
                break
            say(f"  [{number}/{len(companies)}] {company}: {url}")
            key = f"site:{company}"
            step(state, key, company, "running", "reading the job list...")
            try:
                with llm.overload_budget():
                    collection, details, found = read_company(state, key, company, url, conn, fetched)
                offers += found
                collections.append(collection)
                overloaded = 0
                counted(conn, company, url, *reading_outcome(collection))
                # Offers left for later, or Gemini lost while its list was read: read again on the next run
                if collection.deferred or (stop_cause() and (collection.stop in ("error", LLM_FAILED)
                                                             or collection.failed_chunks)):
                    left.append(company)
            except llm.OverloadedTooLong:
                minutes = llm.OVERLOAD_MAX_WAIT_PER_COMPANY // 60
                say(f"  {company}: Gemini overloaded for {minutes} min, left for the next run")
                step(state, key, company, "stopped", f"Gemini overloaded for {minutes} min: read again on the next run")
                left.append(company)
                overloaded += 1
                if overloaded >= OVERLOADED_COMPANIES_STOP:
                    left += [name for name, _ in companies[number:]]
                    stopped = llm.OVERLOADED_TOO_LONG
                    break
            except stopping.Cancelled:
                dropped(state, key, company, len(companies) - number)
                break
            except Exception as error:      # one company must not stop the others
                overloaded = 0
                if stopping.cancelled():    # its browser stopped by Ctrl+C, or a page cut by the stop
                    dropped(state, key, company, len(companies) - number)
                    break
                failure(f"  [{number}/{len(companies)}] {company}: FAILED {type(error).__name__}: {error}")
                step(state, key, company, "failed", f"{type(error).__name__}: {error}")
                counted(conn, company, url, site_failure(error=error), success=False)
    finally:
        conn.close()
    # listed_offers is written by save_results, with the offers (one transaction)
    return {"offers": offers, "collections": collections, "companies_left": left,
            "companies_skipped": skipped, "stopped": stopped or state.get("stopped") or (stop_cause() if left else "")}


def counted(conn, company: str, url: str, failed: str, success: bool = True) -> None:
    """The outcome of a reading kept for the next runs: a failure of the site counts (set aside after
    SET_ASIDE_AFTER in a row, said once); a reading that did not fail starts the count again (success False:
    a failure not clearly of the site, left as it is)."""
    if failed:
        failures = record_site_failure(conn, company, url, failed)
        if challenged(failed):
            say(f"  {company}: behind a {access.CHALLENGE} {SET_ASIDE_AFTER} times in a row, set aside: {CHALLENGE_NOTE}"
                if failures == SET_ASIDE_AFTER else
                f"  {company}: behind a {access.CHALLENGE}, put aside {config.CHALLENGE_PAUSE_DAYS} days ([R] reads it)")
        elif failures == SET_ASIDE_AFTER:
            say(f"  {company}: failed {SET_ASIDE_AFTER} times in a row, set aside; fix its URL or re-read with [R]")
    elif success:
        clear_site_failures(conn, [company])


def read_company(state: JobState, key: str, company: str, url: str, conn, fetched: str) -> tuple:
    """One company: its list, its new offers kept, their pages: (collection, details, offers found)."""
    collection = collect_company(company, url, conn, log=log)
    log(f"{len(collection.offers)} offers listed, {len(collection.new_keys)} new, "
        f"{len(collection.new_kept)} new and kept; stop {collection.stop}, "
        f"failed chunks {collection.failed_chunks}")
    step(state, key, company, "running", f"{len(collection.offers)} listed, "
         f"{len(collection.new_kept)} new kept: opening their pages...")
    details = collect_details(collection, log=log)
    # A page whose criteria wait for the next run: the offer stays new (not saved)
    collection.deferred += details.deferred
    collection.new_kept = [o for o in collection.new_kept if o.key not in details.deferred]
    found = to_offers(collection, details, fetched)
    log(f"{len(details.details)} detailed, {len(found) - len(details.details)} without detail")
    partly = partly_read_note(collection)
    if partly:
        log(partly)
    counts = source_counts(collection, len(found)) | ({"partly": partly} if partly else {})
    step(state, key, company, "done", f"{len(collection.offers)} listed, {len(collection.new_keys)} new, "
         f"{len(collection.new_kept)} kept, {len(details.details)} detailed" + (f"; {partly}" if partly else ""),
         counts)
    return collection, details, found
