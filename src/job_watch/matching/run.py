"""The matching run of several stored offers: requirements of each ad (public data, REQUIREMENTS_CHAIN),
then the comparison with the profile (personal data, MATCH_CHAIN, local only), one offer after the
other. Used by job-watch match and the Match tab of the terminal app.

The lines of log and the results hold personal data (profile lines, gaps): they are shown locally
only, never written to the run journal (job_watch/report.py).
"""
import time
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from job_watch import config, stopping
from job_watch.matching.compare import Matched, Matching, match_offer, stored_results
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import Extraction, requirements_of
from job_watch.matching.store import scores
from job_watch.offers import storage

Status = Literal["no_text", "requirements_failed", "requirements_only", "no_requirement", "comparison_failed",
                 "matched"]


class OfferRun(BaseModel):
    """What the run did for one offer."""
    offer: dict
    status: Status
    extraction: Extraction | None = None
    matching: Matching | None = None
    requirements_seconds: float = 0.0
    match_seconds: float = 0.0


def waiting_offers() -> tuple[list[dict], int]:
    """The kept offers with a score of at least MIN_SCORE not matched yet (no stored match percent: never
    matched, or the last match failed), best score first; and how many of them have no ad text (they can
    never be matched: left out of the list)."""
    matched = scores()
    todo = [o for o in storage.kept_offers(min_score=config.MIN_SCORE) if (o["company"], o["key"]) not in matched]
    with_text = [o for o in todo if (o.get("description") or "").strip()]
    return with_text, len(todo) - len(with_text)


def redo_checker() -> Callable[[dict], bool]:
    """A test of whether the stored match of an offer must be done again: its stored requirements or the
    profile are no longer the ones its answers were given on (compare.unusable). The profile and the
    stored matches are read once here (no call); without a readable profile nothing is marked."""
    from job_watch.matching.compare import unusable
    from job_watch.matching.requirements import stored_requirements
    from job_watch.matching.store import all_stored
    try:
        profile = read_profile()
    except SystemExit:                          # no profile, or a cloud model in MATCH_CHAIN
        return lambda offer: False
    stored = {(match["company"], match["key"]): match for match in all_stored()}

    def to_redo(offer: dict) -> bool:
        match = stored.get((offer["company"], offer["key"]))
        if match is None or match["score"] is None:
            return False
        requirements = stored_requirements(offer)
        return bool(requirements) and bool(unusable(match, requirements, profile))
    return to_redo


def offers_to_redo() -> list[dict]:
    """The kept offers with a score of at least MIN_SCORE whose stored match must be done again
    (redo_checker), with ad text, best score first."""
    to_redo = redo_checker()
    return [o for o in storage.kept_offers(min_score=config.MIN_SCORE)
            if (o.get("description") or "").strip() and to_redo(o)]


def match_one(offer: dict, profile: str | None, refresh: bool = False,
              log: Callable[[str], None] | None = None,
              on_requirements: Callable[[OfferRun], None] | None = None) -> OfferRun:
    """Requirements of one offer, then (with a profile) the comparison; stored results reused unless
    refresh. profile None: the requirements only (refresh then extracts them again).
    on_requirements: called with the run so far once the requirements are known (or failed), before
    the comparison."""
    if not (offer.get("description") or "").strip():
        return OfferRun(offer=offer, status="no_text")
    start = time.monotonic()
    extraction = requirements_of(offer, refresh=refresh and profile is None, log=log)
    run = OfferRun(offer=offer, status="requirements_only", extraction=extraction,
                   requirements_seconds=time.monotonic() - start)
    if extraction.failure:
        run = run.model_copy(update={"status": "requirements_failed"})
    elif profile is not None and not extraction.requirements:
        run = run.model_copy(update={"status": "no_requirement"})
    if on_requirements:
        on_requirements(run)
    if run.status != "requirements_only" or profile is None:
        return run
    start = time.monotonic()
    matching = match_offer(offer, extraction.requirements, profile, refresh=refresh, log=log)
    return run.model_copy(update={"status": "comparison_failed" if matching.failure else "matched",
                                  "matching": matching, "match_seconds": time.monotonic() - start})


def match_offers(offers: list[dict], profile: str | None, refresh: bool = False,
                 log: Callable[[str], None] | None = None,
                 on_start: Callable[[int, dict], None] | None = None,
                 on_requirements: Callable[[int, OfferRun], None] | None = None,
                 on_done: Callable[[int, OfferRun], None] | None = None,
                 stop: Callable[[], bool] | None = None) -> list[OfferRun]:
    """match_one for each offer in order. on_start / on_done: called before and after each offer (its
    index), on_requirements between its two steps; stop: asked before each offer, True ends the run
    there (the current offer is finished). Stopped now (stopping.py): the offer in progress is dropped, its
    match not written (its requirements are kept once read), and the run ends."""
    runs = []
    for index, offer in enumerate(offers):
        if (stop and stop()) or stopping.stop_requested():
            break
        if on_start:
            on_start(index, offer)
        try:
            run = match_one(offer, profile, refresh, log,
                            (lambda partial, i=index: on_requirements(i, partial)) if on_requirements else None)
        except stopping.Cancelled:
            break
        runs.append(run)
        if on_done:
            on_done(index, run)
    return runs


def match_with_profile(offers: list[dict], **callbacks) -> list[OfferRun]:
    """match_offers with the profile read here (it stops on a cloud model in MATCH_CHAIN): the terminal
    app runs the matching without ever holding the profile text. callbacks: those of match_offers."""
    return match_offers(offers, read_profile(), **callbacks)


def stored_matching(offer: dict) -> tuple[list[Matched] | None, str]:
    """The requirements of a stored offer judged from its stored answers (no call): (results, "") or
    (None, why); for the terminal app, which never holds the profile text."""
    from job_watch.matching.requirements import stored_requirements
    requirements = stored_requirements(offer)
    if not requirements:
        return None, "not matched yet"
    return stored_results(offer, requirements, read_profile())
