"""Offers that are no longer online become "closed" (hidden by default, shown with the filter of the
app; never deleted, so that a collection never adds them again). Their statuses and checks are kept
in data/personal/matching.db (matching/store.py), with the other statuses.

- After a complete reading of a company list (offers/listed.complete_reading: the last page reached or
  no pagination, no chunk failed, at least the total the page states), an offer of that company missing
  from it has its link checked at once (web/link_check.py): the page gone -> closed; the link working
  or the result unknown -> one more absence, and two complete readings in a row without it close it.
  A reading that is not complete closes nothing (the log says why). An offer closed that is listed
  again is active again.
- Each collection also checks the LINK_CHECK_PER_RUN active offers checked the longest ago.
- check_all: every active offer, for the app (a long task that can be stopped).
Each batch (the checks of a collection, check_all) shares one headless browser, for the links whose raw
answer is ambiguous (web/link_check.py): launched only if one needs it, closed at the end or the stop.
"""
from collections.abc import Callable
from datetime import date

from job_watch import config, stopping
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.offers.listed import complete_reading
from job_watch.web.browser import PageRenderer
from job_watch.web.link_check import LinkCheck, check_link

ACTIVE = ("new", "seen")
ABSENCES_TO_CLOSE = 2


def _record(offer: dict, check: LinkCheck) -> str:
    """Store a check of one offer; "closed" when it closed it, else ""."""
    closed = check.result == "closed"
    store.record_link(offer["company"], offer["key"], status="closed" if closed else None,
                      note=f"{check.result}: {check.note}", checked=True)
    return "closed" if closed else ""


def close_missing(collections: list, log: Callable[[str], None] = lambda line: None,
                  renderer: PageRenderer | None = None) -> int:
    """The offers missing from complete readings of their company list (see the module docstring); the
    number of offers closed."""
    closed = 0
    states = store.link_states()
    for collection in collections:
        why = complete_reading(collection.stop, collection.stated_total, len(collection.offers),
                               collection.failed_chunks, collection.read_model)
        if why:
            log(f"  {collection.company}: not read completely ({why}): no offer closed")
            continue
        listed = {offer.key for offer in collection.offers}
        for offer in storage.kept_offers(company=collection.company, source="career_site"):
            state = states.get((offer["company"], offer["key"]), {"status": "new", "absences": 0})
            if offer["key"] in listed:
                if state["status"] == "closed" or state["absences"]:
                    store.record_link(offer["company"], offer["key"], absences=0,
                                      status="seen" if state["status"] == "closed" else None)
                    if state["status"] == "closed":
                        log(f"  listed again, active again: {offer['title'][:60]!r}")
                continue
            if state["status"] == "closed":
                continue
            check = check_link(offer.get("link") or "", collection.url, renderer=renderer)
            if _record(offer, check):
                closed += 1
                log(f"  closed: {offer['title'][:60]!r} (missing from the list; its page: {check.note})")
                continue
            absences = state["absences"] + 1
            store.record_link(offer["company"], offer["key"], absences=absences,
                              status="closed" if absences >= ABSENCES_TO_CLOSE else None)
            if absences >= ABSENCES_TO_CLOSE:
                closed += 1
                log(f"  closed: {offer['title'][:60]!r} (missing from {absences} complete readings in a row)")
            else:
                log(f"  missing from the list, kept for now: {offer['title'][:60]!r} (its page: {check.result})")
    return closed


def active_offers() -> list[dict]:
    """The kept offers with a link that are not closed or dismissed, checked the longest ago first."""
    states = store.link_states()
    found = []
    for offer in storage.kept_offers():
        state = states.get((offer["company"], offer["key"]), {"status": "new", "checked": ""})
        if state["status"] in ACTIVE and offer.get("link"):
            found.append((state["checked"], offer))
    return [offer for _, offer in sorted(found, key=lambda pair: pair[0])]


def inactive_offers() -> set[tuple[str, str]]:
    """(company, key) of the offers closed or dismissed: nothing more is done for them."""
    return {key for key, state in store.link_states().items() if state["status"] not in ACTIVE}


def check_oldest(count: int, log: Callable[[str], None] = lambda line: None,
                 renderer: PageRenderer | None = None) -> int:
    """Check the links of the count active offers checked the longest ago; the number closed."""
    closed = 0
    for offer in active_offers()[:count]:
        check = check_link(offer["link"], renderer=renderer)
        if _record(offer, check):
            closed += 1
            log(f"  closed: {offer['title'][:60]!r} ({check.note})")
    return closed


def check_one(offer: dict) -> LinkCheck:
    """The link of one offer checked now (the detail of the app)."""
    check = check_link(offer.get("link") or "")
    _record(offer, check)
    return check


def check_all(on_start: Callable[[int, dict], None] | None = None,
              on_done: Callable[[dict, LinkCheck], None] | None = None,
              stop: Callable[[], bool] | None = None) -> tuple[int, bool]:
    """Check every active offer, the longest ago first; (offers checked, every one was checked). The date
    of the full check is kept only when it was not stopped. Stopped now: the link in progress is left
    unchecked (each check is written alone)."""
    offers = active_offers()
    with PageRenderer() as renderer:
        for index, offer in enumerate(offers):
            if (stop and stop()) or stopping.stop_requested():
                return index, False
            if on_start:
                on_start(index, offer)
            try:
                check = check_link(offer["link"], renderer=renderer)
            except stopping.Cancelled:
                return index, False
            _record(offer, check)
            if on_done:
                on_done(offer, check)
    store.set_meta("links_fully_checked", date.today().isoformat())
    return len(offers), True


def run_checks(collections: list, log: Callable[[str], None] = lambda line: None) -> str:
    """The checks of a collection: the offers missing from complete readings, then the oldest ones."""
    with PageRenderer() as renderer:
        closed = close_missing(collections, log, renderer)
        closed += check_oldest(config.LINK_CHECK_PER_RUN, log, renderer)
    return f"{closed} offers closed"
