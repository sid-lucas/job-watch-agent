"""Matching of stored offers against the profile (step 2).

Brick 1, the requirements of the ad (public data: REQUIREMENTS_CHAIN, local fallback), stored with
the offer in offers.db. Brick 2, each requirement compared with data/personal/profile.md (personal
data: MATCH_CHAIN, local models only), stored in data/personal/matching.db. Stored results are
reused; --refresh asks again (the requirements with --requirements-only, else the comparison).
The run journal (logs/<date>.log) gets one line per offer (label, percent, models, time, or the cause of a
skip or a failure) and the counts at the end (matching/run.py): never a line of the profile or a reason.

    job-watch match --top 3                       # match % and gaps, per offer
    job-watch match --top 3 --details             # every requirement with its proof
    job-watch match --requirements-only --top 3   # requirements only
    job-watch match --offer-id 42 --refresh
    job-watch match --rescore [--dry-run]         # scores again from the stored answers, no LLM
    job-watch match --facts-only                  # the facts of the whole ad again (roles...), then --rescore

--facts-only: for each matched offer whose extraction is not the current one (a new [roles], new rules of the
facts), one call that gives the facts of the whole ad only (role class, level, degree, languages, vague years);
its requirements and its comparison are kept, its fingerprint is updated. Cloud models only (free Gemini
first, Kie within its daily budget): it stops when none is left, and the next run resumes.
"""
import argparse
from collections import Counter
from pathlib import Path

from job_watch import checks, config, llm, report, stopping
from job_watch.llm import llm_chain
from job_watch.matching.compare import Matched, Matching, rescore_all
from job_watch.matching.labels import label
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import Requirement
from job_watch.matching.run import (OfferRun, facts_all, facts_end_line, facts_offers, journal_end, journal_offer,
                                    journal_start, match_offers)
from job_watch.offers import storage


def describe(r: Requirement) -> str:
    """Label with its options, years and level: "Python (Python | Go, 3+ y)"."""
    extra = [" | ".join(r.options)] if r.options else []
    extra += [f"{r.min_years}+ y"] if r.min_years is not None else []
    extra += [r.level] if r.level else []
    return r.label + (f" ({', '.join(extra)})" if extra else "")


def show_match(m: Matched) -> None:
    option = f" [{m.option}]" if m.option else ""
    line = f"{m.line.id} {m.line.text[:70]}" if m.line else "-"
    print(f"      {m.kind:4} {m.verdict:8} {m.level.text():18} {(m.label + option)[:40]:40} {line}")
    if m.reason:
        print(f"           {m.reason}")
    for note in m.notes:
        print(f"           code: {note}")


VERDICTS = ("covered", "partial", "missing", "unknown")


def show_summary(offer: dict, matching: Matching) -> None:
    """Match %, step 1 score, counts by kind, strengths and gaps."""
    musts = sum(m.kind == "must" for m in matching.results)
    print(f"      {label(matching.score.percent, matching.score.blocking, musts, matching.score.excluded,
                        matching.score.parts.capped)} | match "
          f"{matching.score.percent:.0f}% | step 1 score {offer['score']}")
    for kind in ("must", "nice"):
        counts = Counter(m.verdict for m in matching.results if m.kind == kind)
        print(f"      {kind}: " + ", ".join(f"{counts[v]} {v}" for v in VERDICTS))
    def labels(results):
        return ", ".join(m.label + (f" [{m.option}]" if m.option else "") for m in results) or "-"
    must_covered = [m for m in matching.results if m.kind == "must" and m.verdict == "covered"]
    strengths = sorted(must_covered, key=lambda m: m.category == "soft_skill")[:3]
    print(f"      strengths: {labels(strengths)}")
    print(f"      must gaps: {labels(m for m in matching.results if m.kind == 'must' and m.verdict == 'missing' and m.counted)}")
    for reason in matching.score.excluded:
        print(f"      NOT ELIGIBLE: {reason}")
    if matching.score.blocking:
        print(f"      TO CHECK: {'; '.join(matching.score.blocking)}")
    print(f"      nice gaps: {labels(m for m in matching.results if m.kind == 'nice' and m.verdict == 'missing')}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch match", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--requirements-only", action="store_true", help="extract and show the requirements only")
    parser.add_argument("--top", type=int, default=3, help="best kept offers (default: 3)")
    parser.add_argument("--offer-id", type=int, help="one stored offer by its id (shown in this output)")
    parser.add_argument("--refresh", action="store_true", help="ask again, even if stored")
    parser.add_argument("--details", action="store_true", help="every requirement with its verdict and proof")
    parser.add_argument("--rescore", action="store_true",
                        help="judge the stored answers again with the current rules and settings, no LLM call")
    parser.add_argument("--dry-run", action="store_true", help="with --rescore: report only, nothing written")
    parser.add_argument("--facts-only", action="store_true",
                        help="extract the facts of the whole ad again for the matched offers (one cloud call each), "
                             "keep their requirements and comparison; then --rescore")
    parser.add_argument("--db", type=Path, help=f"database file (default: {config.DB_PATH})")
    args = parser.parse_args(argv)
    if args.top < 1:
        parser.error("--top must be at least 1")
    if args.db:
        config.DB_PATH = args.db
    if args.dry_run and not args.rescore:
        parser.error("--dry-run goes with --rescore")
    if args.facts_only and (args.rescore or args.requirements_only or args.refresh or args.offer_id is not None):
        parser.error("--facts-only goes alone")
    if args.facts_only:
        facts_only(argv)
        return
    if args.rescore:
        rescored = rescore_all(read_profile(), write=not args.dry_run)
        print(f"{rescored.rescored} matches judged again{' (dry run, nothing written)' if args.dry_run else ''}, "
              f"{len(rescored.changes)} scores changed, {len(rescored.not_rescored)} not judged again")
        for line in rescored.changes:
            print(f"  {line}")
        for line in rescored.not_rescored:
            print(f"  not judged again: {line}")
        for line in rescored.not_eligible:
            print(f"  not eligible: {line}")
        return
    if not args.requirements_only:
        checks.require("match")                # Ollama and the models of MATCH_CHAIN
    profile = None if args.requirements_only else read_profile()    # stops here on a cloud model in MATCH_CHAIN

    if args.offer_id is not None:
        found = storage.offer_by_id(args.offer_id)
        if found is None:
            raise SystemExit(f"No offer with id {args.offer_id} in {config.DB_PATH}")
        offers = [found]
    else:
        offers = storage.kept_offers(min_score=config.MIN_SCORE)[:args.top]
    print(f"{len(offers)} offer(s); requirements: {', '.join(m for _, m in llm_chain(config.REQUIREMENTS_CHAIN))}"
          + ("" if profile is None else f"; profile: {', '.join(m for _, m in llm_chain(config.MATCH_CHAIN))} "
                                         f"(local only, reasoning {'on' if config.MATCH_THINK else 'off'})"))
    log = lambda line: print(f"      {line}", flush=True)     # noqa: E731

    def on_start(index: int, offer: dict) -> None:
        print(f"\n#{offer['id']}  {offer['score']}  {offer['title']} @ {offer['company']}  [{offer['source']}]")

    before = journal_start(f"job-watch match {' '.join(argv or [])}".rstrip(), len(offers),
                           compare=profile is not None)
    runs: list[OfferRun] = []

    def on_done(index: int, run: OfferRun) -> None:
        runs.append(run)
        journal_offer(run)
        show_result(run, args.details)
    try:
        with stopping.ctrl_c() as stopped, report.unjournaled():
            match_offers(offers, profile, refresh=args.refresh, log=log, on_start=on_start,
                         on_requirements=lambda index, run: show_requirements(run, every_one=profile is None),
                         on_done=on_done)
    except (Exception, SystemExit) as error:
        journal_end(runs, len(offers), before, error=error)
        raise
    journal_end(runs, len(offers), before, stopped="stopped now (Ctrl+C)" if stopped.is_set() else "")
    if stopped.is_set():
        print(f"\nStopped now (Ctrl+C): {len(runs)} of {len(offers)} offers finished and kept; "
              + ("the offer in progress is matched again on the next run (its requirements are kept once read)."
                 if len(runs) < len(offers) else "nothing was left to do."))
        raise SystemExit(130)


def facts_only(argv: list[str] | None) -> None:
    """job-watch match --facts-only: the facts of the matched offers extracted again, then the counts."""
    offers = facts_offers()
    print(f"{len(offers)} matched offer(s) with facts to extract again; models: "
          f"{', '.join(m for p, m in llm_chain(config.REQUIREMENTS_CHAIN) if p not in config.LOCAL_PROVIDERS)}")
    log = lambda line: print(f"      {line}", flush=True)     # noqa: E731

    def on_done(offer: dict, found, seconds: float) -> None:
        what = (f"failed ({found.failure})" if found.failure else
                f"role {found.facts.role_class}, level {found.facts.seniority} | {found.model}")
        print(f"#{offer['id']}  {offer['title']} @ {offer['company']}: {what}, {seconds:.0f}s", flush=True)
    before = journal_start(f"job-watch match {' '.join(argv or [])}".rstrip(), len(offers), compare=False)
    try:
        with stopping.ctrl_c(), report.unjournaled():
            result = facts_all(offers, log, on_done)
    except (Exception, SystemExit) as error:
        report.note(f"facts failed: {type(error).__name__}")
        raise
    line = facts_end_line(result)
    report.note(line)
    report.note(llm.calls_line(before))
    if result.stopped:
        report.note(f"stopped: {result.stopped}")
    print(f"\n{line}")
    if result.stopped:
        print(f"Stopped: {result.stopped}. Run it again later: the offers done are kept, the others follow.")
    print("Then: job-watch match --rescore")


def show_requirements(run: OfferRun, every_one: bool) -> None:
    """The requirements of one offer (every one with --requirements-only), or why they failed."""
    extraction = run.extraction
    took = f"{run.requirements_seconds:.0f}s"
    if run.status == "requirements_failed":
        print(f"      requirements failed ({extraction.failure}) after {took}: next offer")
        return
    source = "stored, checked again" if extraction.reused else took
    print(f"      {len(extraction.requirements)} requirements, {len(extraction.dropped)} dropped"
          f" | {extraction.model} {source}")
    if every_one:
        for r in extraction.requirements:
            print(f"      {r.kind:4} {r.category:13} {describe(r):40} '{r.quote}'")
        for note in extraction.notes:
            print(f"      corrected: {note}")
        for d in extraction.dropped:
            print(f"      dropped ({d.reason}): {d.item}")


def show_result(run: OfferRun, details: bool) -> None:
    """The end of one offer: no text, no requirement, or the comparison and its summary."""
    if run.status == "no_text":
        print("      no ad text stored: nothing to extract")
    elif run.status == "no_requirement":
        print("      no requirement: nothing to compare")
    elif run.status == "comparison_failed":
        print(f"      comparison failed ({run.matching.failure}) after {run.match_seconds:.0f}s: next offer")
    elif run.status == "matched":
        matching = run.matching
        took = f"{run.match_seconds:.0f}s"
        print(f"      compared with the profile | {matching.model} "
              f"{'stored, checked again' if matching.reused else took}")
        show_summary(run.offer, matching)
        if details:
            for result in matching.results:
                show_match(result)
