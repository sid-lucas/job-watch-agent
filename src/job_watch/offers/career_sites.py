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
where it stopped.
When only the local model is left (Gemini key refused, quota spent...), the run stops after the
current company, unless the user allowed the local model (llm.stop_cause). Stopped now by the user
(stopping.py): the company in progress is dropped (nothing of it stored or recorded as seen, read
again on the next run), the companies finished before are kept.
"""
import difflib
import sqlite3
from datetime import datetime, timezone

from pydantic import BaseModel

from job_watch.list_agent.collect import (CompanyCollection, DetailCollection, collect_company, collect_details,
                                         prefiltered)
from job_watch.list_agent.detail import plan_details
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers.ad_text import SKIPPED_WORDS, page_note
from job_watch import config, stopping
from job_watch import llm
from job_watch.llm import stop_cause
from job_watch.offers import storage
from job_watch.offers.dates import posted_in_text
from job_watch.offers.listed import connect as connect_listed, read_recently, stored_asked, stored_readings_read_only
from job_watch.offers.nodes import score_offers, step, wants
from job_watch.report import failure, say
from job_watch.offers.state import JobState, Offer
from job_watch.registry.store import load_registry

SOURCE = "career_site"


def registry_companies(registry: dict, only: list[str] | None = None) -> list[tuple[str, str]]:
    """(company, jobs_url) of the registry entries that can be collected, in registry order."""
    wanted = None if only is None else {name.casefold() for name in only}
    return [(company, entry["jobs_url"]) for company, entry in registry.items()
            if entry.get("status") == "ok" and entry.get("jobs_url")
            and (wanted is None or company.casefold() in wanted)]


def companies_to_read(registry: dict, only: list[str] | None = None,
                      read_all: bool = False) -> tuple[list[tuple[str, str]], list[str]]:
    """(company, jobs_url) to read, and the companies skipped: read completely less than
    config.COLLECT_SKIP_HOURS ago (offers/listed.read_recently); read_all, or 0 hours: none skipped."""
    companies = registry_companies(registry, only)
    if read_all or not companies or not config.COLLECT_SKIP_HOURS:
        return companies, []
    conn = connect_listed()
    try:
        recent = read_recently(conn, config.COLLECT_SKIP_HOURS)
    finally:
        conn.close()
    return [c for c in companies if c[0] not in recent], [name for name, _ in companies if name in recent]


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
    return f"{len(skipped)} skipped, read less than {config.COLLECT_SKIP_HOURS:g} h ago"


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
    companies, skipped = companies_to_read(registry, state.get("companies"), bool(state.get("read_all")))
    say(f"fetch_career_sites: {len(companies)} companies" + (f", {skipped_line(skipped)}" if skipped else ""))
    for line in why_not_collected(registry, state.get("companies") or []):
        say(f"  not collected: {line}")
    fetched = datetime.now(timezone.utc).isoformat()
    collections = list(state.get("collections", []))
    conn, left = connect_listed(), []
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
                # Offers left for later, or Gemini lost while its list was read: read again on the next run
                if collection.deferred or (stop_cause() and (collection.stop == "error" or collection.failed_chunks)):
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
    finally:
        conn.close()
    # listed_offers is written by save_results, with the offers (one transaction)
    return {"offers": offers, "collections": collections, "companies_left": left,
            "companies_skipped": skipped, "stopped": stopped or state.get("stopped") or (stop_cause() if left else "")}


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
    step(state, key, company, "done", f"{len(collection.offers)} listed, {len(collection.new_keys)} new, "
         f"{len(collection.new_kept)} kept, {len(details.details)} detailed",
         source_counts(collection, len(found)))
    return collection, details, found
