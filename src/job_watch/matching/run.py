"""The matching run of several stored offers: requirements of each ad (public data, REQUIREMENTS_CHAIN),
then the comparison with the profile (personal data, MATCH_CHAIN, local only), one offer after the
other. Used by job-watch match and the Match tab of the terminal app.

The lines of log and the results hold personal data (profile lines, gaps): they are shown locally
only, never written to the run journal (job_watch/report.py). The journal gets only the lines built
here (journal_*): the start (offers, models), one line per offer (company | title -> label and percent,
models, seconds; or why it was skipped or failed: a short cause, never a reason of the comparison), and
the end (counts per label, calls per model).
"""
import time
from collections import Counter
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from job_watch import config, llm, report, stopping
from job_watch.matching import labels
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
    profile are no longer the ones its answers were given on (compare.unusable), or its requirements were
    extracted by other instructions or another version of the schema (requirements.prompt_id: extracted
    again by the match). The profile and the stored matches are read once here (no call); without a
    readable profile nothing is marked."""
    from job_watch.matching.compare import unusable
    from job_watch.matching.requirements import prompt_id, stored_requirements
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
        if not requirements:
            return False
        return offer.get("ad_requirements_prompt") != current or bool(unusable(match, requirements, profile))
    current = prompt_id()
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
    matching = match_offer(offer, extraction.requirements, profile, refresh=refresh, log=log, facts=extraction.facts)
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


# The run journal of a matching (report.py): only these lines are written, never a line of the profile,
# a requirement judged against it or a reason of the comparison
SKIPS = {"no_text": "skipped: no ad text stored", "no_requirement": "skipped: no requirement found in the ad"}


def run_label(run: OfferRun) -> str:
    """The label of a matched offer and its percent ("Long shot 62%"), as the Match tab shows it."""
    score = run.matching.score
    musts = sum(r.kind == "must" for r in run.extraction.requirements) if run.extraction else None
    return f"{labels.label(score.percent, score.blocking, musts, score.excluded, score.parts.capped)} {score.percent:.0f}%"


def journal_start(command: str, count: int, compare: bool = True) -> dict[str, int]:
    """The journal opened, the run said (where from, how many offers, which models); the calls of the
    models so far, for journal_end."""
    report.open_log()
    models = f"requirements: {', '.join(m for _, m in llm.llm_chain(config.REQUIREMENTS_CHAIN))}"
    if compare:
        models += f"; comparison: {', '.join(m for _, m in llm.llm_chain(config.MATCH_CHAIN))} (local)"
    report.note(f"run: {command}: {count} {'offer' if count == 1 else 'offers'}; {models}")
    return llm.model_calls()


def offer_line(run: OfferRun) -> str:
    """One offer of the run: "company | title -> label percent, models, seconds", or its skip or failure."""
    head = f"match: {run.offer['company']} | {run.offer['title']} -> "
    if run.status in SKIPS:
        return head + SKIPS[run.status]
    extraction, matching = run.extraction, run.matching
    requirements = " ".join(["requirements", *([extraction.model] if extraction.model else []),
                             *(["stored"] if extraction.reused else [])]) \
        if extraction and (extraction.model or extraction.reused) else ""
    comparison = " ".join(["comparison", *([matching.model] if matching.model else []),
                           *(["stored"] if matching.reused else [])]) \
        if matching and (matching.model or matching.reused) else ""
    what = {"requirements_failed": f"requirements failed ({extraction.failure if extraction else '?'})",
            "requirements_only": f"{len(extraction.requirements) if extraction else 0} requirements",
            "comparison_failed": f"comparison failed ({matching.failure if matching else '?'})"}.get(run.status)
    took = f"{run.requirements_seconds + run.match_seconds:.0f}s"
    return head + ", ".join(part for part in (what or run_label(run), requirements, comparison, took) if part)


def journal_offer(run: OfferRun) -> None:
    report.note(offer_line(run))


def end_line(runs: list[OfferRun], total: int) -> str:
    """The end of the run: offers done, counts per label, skips and failures."""
    found = Counter(run_label(run).rsplit(" ", 1)[0] for run in runs if run.status == "matched")
    by_label = ", ".join(f"{name} {found[name]}" for name in labels.LABELS if found[name]) or "none"
    skipped = sum(run.status in SKIPS for run in runs)
    failed = sum(run.status in ("requirements_failed", "comparison_failed") for run in runs)
    only = sum(run.status == "requirements_only" for run in runs)
    return (f"match: {len(runs)} of {total} offers done; matched: {by_label}"
            + (f"; requirements only {only}" if only else "") + f"; skipped {skipped}; failed {failed}")


def journal_end(runs: list[OfferRun], total: int, before: dict[str, int], stopped: str = "",
                error: BaseException | None = None) -> None:
    """The end of the run in the journal: its counts, the calls per model, why it stopped. An error: its
    type, and its message only for a SystemExit (written by the code: no profile, a cloud model)."""
    report.note(end_line(runs, total))
    report.note(llm.calls_line(before))
    if stopped:
        report.note(f"stopped: {stopped}")
    if error is not None:
        cause = f": {error}" if isinstance(error, SystemExit) and isinstance(error.code, str) else ""
        report.note(f"match failed: {type(error).__name__}{cause}")


# job-watch match --facts-only: the facts of the whole ad extracted again alone, for the matched offers
# whose extraction is not the current one (a new list of roles, new rules of the facts); requirements and
# comparisons kept. The journal gets the start, one line per failure and the counts, never a fact or a quote.
def facts_offers() -> list[dict]:
    """The matched offers with stored requirements and ad text whose fingerprint of the extraction is not the
    current one (requirements.prompt_id): done ones are left out, so a stopped run resumes."""
    from job_watch.matching.requirements import prompt_id, stored_requirements
    from job_watch.matching.store import all_stored
    current = prompt_id()
    found = []
    for match in all_stored():
        offer = storage.offer_by_key(match["company"], match["key"])
        if offer and (offer.get("description") or "").strip() and offer.get("ad_requirements_prompt") != current \
                and stored_requirements(offer):
            found.append(offer)
    return found


class FactsRun(BaseModel):
    done: int = 0
    failed: int = 0
    total: int = 0
    stopped: str = ""                   # why the run stopped before the end ("" when it did not)
    models: Counter = Counter()
    seconds: float = 0.0


def facts_all(offers: list[dict], log: Callable[[str], None] | None = None,
              on_done: Callable[[dict, object, float], None] | None = None) -> FactsRun:
    """requirements.facts_of for each offer in order. Stops before an offer when only local models are left in
    REQUIREMENTS_CHAIN (the free quotas and the Kie budget of today spent: run again later, the offers done
    are kept), or when a stop is requested (stopping.py)."""
    from job_watch.matching.requirements import facts_of
    result, start = FactsRun(total=len(offers)), time.monotonic()
    for offer in offers:
        if stopping.stop_requested():
            result.stopped = "stopped now (Ctrl+C)"
            break
        if llm.only_local_left(config.REQUIREMENTS_CHAIN):
            result.stopped = llm.local_only_cause(config.REQUIREMENTS_CHAIN) or "no cloud model left"
            break
        began = time.monotonic()
        try:
            found = facts_of(offer, log)
        except stopping.Cancelled:
            result.stopped = "stopped now (Ctrl+C)"
            break
        if found.failure:
            result.failed += 1
            report.note(f"facts: {offer['company']} | {offer['title']} -> failed ({found.failure})")
        else:
            result.done += 1
            result.models[found.model] += 1
        if on_done:
            on_done(offer, found, time.monotonic() - began)
    result.seconds = time.monotonic() - start
    return result


def facts_end_line(result: FactsRun) -> str:
    models = ", ".join(f"{model} {count}" for model, count in result.models.most_common()) or "none"
    return (f"facts: {result.done} of {result.total} offers done, {result.failed} failed, "
            f"{result.total - result.done - result.failed} left; models: {models}; {result.seconds:.0f}s")
