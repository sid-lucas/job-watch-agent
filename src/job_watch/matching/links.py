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
- check_offers: the offers given, for the app (Offers: the ticked, the displayed or every kept offer;
  check_all in Collect: every active offer); a long task that can be stopped, each check written alone.
Each batch (the checks of a collection, check_offers) shares one headless browser, for the links whose raw
answer is ambiguous (web/link_check.py): launched only if one needs it, closed at the end or the stop.
Out of politeness, two requests to the same site in a batch are config.DETAIL_PAUSE_SECONDS apart (SitePacer,
the pause between two offer pages of the collection); estimate_seconds says how long a batch takes.
"""
import time
from collections.abc import Callable
from datetime import date
from urllib.parse import urlsplit

from job_watch import config, stopping
from job_watch.matching import store
from job_watch.offers import storage
from job_watch.offers.listed import complete_reading
from job_watch.web.browser import PageRenderer
from job_watch.web.link_check import LinkCheck, check_link

ACTIVE = ("new", "seen")
ABSENCES_TO_CLOSE = 2
REQUEST_SECONDS = 1.0           # a check, for the estimate only (most answer in less; a timeout takes 15 s)


def _site(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


class SitePacer:
    """Two requests to the same site at least config.DETAIL_PAUSE_SECONDS apart (from the end of the last
    one); the wait ends at once on a stop now (stopping.sleep)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] | None = None):
        self.clock, self.sleep = clock, sleep or stopping.sleep
        self.last: dict[str, float] = {}

    def wait(self, url: str) -> None:
        last = self.last.get(_site(url))
        if last is not None and (left := config.DETAIL_PAUSE_SECONDS - (self.clock() - last)) > 0:
            self.sleep(left)

    def done(self, url: str) -> None:
        self.last[_site(url)] = self.clock()

    def check(self, url: str, list_url: str = "", renderer: PageRenderer | None = None) -> LinkCheck:
        """check_link, paced."""
        self.wait(url)
        try:
            return check_link(url, list_url, renderer=renderer) if list_url else check_link(url, renderer=renderer)
        finally:
            self.done(url)


def estimate_seconds(offers: list[dict], request: float = REQUEST_SECONDS) -> float:
    """How long checking these links takes, in this order: each REQUEST_SECONDS, and the pause of SitePacer
    between two of the same site (the links of other sites fill it)."""
    now, last = 0.0, {}
    for offer in offers:
        site = _site(offer.get("link") or "")
        start = max(now, last[site] + config.DETAIL_PAUSE_SECONDS) if site in last else now
        now = last[site] = start + request
    return now


def _record(offer: dict, check: LinkCheck) -> str:
    """Store a check of one offer; "closed" when it closed it, else ""."""
    closed = check.result == "closed"
    store.record_link(offer["company"], offer["key"], status="closed" if closed else None,
                      note=f"{check.result}: {check.note}", checked=True)
    return "closed" if closed else ""


def close_missing(collections: list, log: Callable[[str], None] = lambda line: None,
                  renderer: PageRenderer | None = None, pacer: SitePacer | None = None) -> int:
    """The offers missing from complete readings of their company list (see the module docstring); the
    number of offers closed."""
    pacer = pacer or SitePacer()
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
            check = pacer.check(offer.get("link") or "", collection.url, renderer=renderer)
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
                 renderer: PageRenderer | None = None, pacer: SitePacer | None = None) -> int:
    """Check the links of the count active offers checked the longest ago; the number closed."""
    pacer = pacer or SitePacer()
    closed = 0
    for offer in active_offers()[:count]:
        check = pacer.check(offer["link"], renderer=renderer)
        if _record(offer, check):
            closed += 1
            log(f"  closed: {offer['title'][:60]!r} ({check.note})")
    return closed


def check_one(offer: dict) -> LinkCheck:
    """The link of one offer checked now (the detail of the app)."""
    check = check_link(offer.get("link") or "")
    _record(offer, check)
    return check


def check_offers(offers: list[dict], on_start: Callable[[int, dict], None] | None = None,
                 on_done: Callable[[dict, LinkCheck], None] | None = None,
                 stop: Callable[[], bool] | None = None) -> tuple[int, bool]:
    """Check these offers in their order, paced per site; (offers checked, every one was checked). A check
    that closes nothing (working, or unknown: blocked, an error) leaves the status as it was. Stopped now:
    the link in progress (or its pause) is left unchecked; each check is written alone."""
    pacer = SitePacer()
    with PageRenderer() as renderer:
        for index, offer in enumerate(offers):
            if (stop and stop()) or stopping.stop_requested():
                return index, False
            if on_start:
                on_start(index, offer)
            try:
                check = pacer.check(offer["link"], renderer=renderer)
            except stopping.Cancelled:
                return index, False
            _record(offer, check)
            if on_done:
                on_done(offer, check)
    return len(offers), True


def check_all(on_start: Callable[[int, dict], None] | None = None,
              on_done: Callable[[dict, LinkCheck], None] | None = None,
              stop: Callable[[], bool] | None = None) -> tuple[int, bool]:
    """Check every active offer, the longest ago first (check_offers); the date of the full check is kept
    only when it was not stopped."""
    checked, every = check_offers(active_offers(), on_start, on_done, stop)
    if every:
        store.set_meta("links_fully_checked", date.today().isoformat())
    return checked, every


def run_checks(collections: list, log: Callable[[str], None] = lambda line: None) -> str:
    """The checks of a collection: the offers missing from complete readings, then the oldest ones."""
    pacer = SitePacer()
    with PageRenderer() as renderer:
        closed = close_missing(collections, log, renderer, pacer)
        closed += check_oldest(config.LINK_CHECK_PER_RUN, log, renderer, pacer)
    return f"{closed} offers closed"
