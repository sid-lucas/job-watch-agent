"""Collect the offers of one company job list and print a summary (try run: nothing is written).
"New" means not yet in listed_offers of the database. With --details, also open the pages of the
new offers kept and print what was extracted. To store offers, use main.py: it writes listed_offers
and offers together.

    job-watch dev collect-site COMPANY URL [--db PATH] [--details]   # default: data/offers.db
"""
import argparse
from pathlib import Path

from job_watch import config
from job_watch.list_agent.collect import collect_company, collect_details
from job_watch.offers.listed import connect
from job_watch.report import note, open_log, say


def log(line: str) -> None:
    say(f"  {line}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch dev collect-site", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("company")
    parser.add_argument("url")
    parser.add_argument("--db", type=Path, default=config.DB_PATH)
    parser.add_argument("--details", action="store_true", help="open the pages of the new offers kept")
    args = parser.parse_args(argv)

    open_log()
    note(f"run: job-watch dev collect-site {' '.join(argv or [])}".rstrip())
    conn = connect(args.db)
    try:
        result = collect_company(args.company, args.url, conn, log=log)
    finally:
        conn.close()
    say(f"{result.company}: {len(result.offers)} offers, {len(result.new_keys)} new, "
        f"{len(result.new_kept)} new and kept; pages {result.pages_reached}, stop {result.stop}, "
        f"failed chunks {result.failed_chunks}, {result.seconds}s")
    say("models: " + (", ".join(f"{n} {c}" for n, c in result.model_calls.items()) or "no LLM call"))
    for offer in result.new_kept:
        say(f"  kept: {offer.title[:70]!r} | {offer.location[:30]} | "
            f"{'verified' if offer.verified else 'unverified'} | {offer.link or '-'}")
    if not args.details:
        return

    details = collect_details(result, log=log)
    say(f"\ndetails: {len(details.details)} pages answered, {len(details.refused_pages)} pages refused, "
        f"{len(details.failed_extractions)} criteria calls failed, {len(details.skipped)} offers not opened")
    say("models: " + (", ".join(f"{n} {c}" for n, c in details.model_calls.items()) or "no LLM call"))
    for skipped in details.skipped:
        say(f"  not opened: {skipped.title[:60]!r} {skipped.reason}")
    for page in details.refused_pages:
        say(f"  refused: {page.key} {page.failure} ({page.detail})")
    for detail in details.details:
        answers = detail.asked.criteria_answers or []
        yes = [f"{a.id} {a.quote[:60]!r}" for a in answers if a.answer == "yes"]
        say(f"  {detail.key}: {detail.asked.criteria_model or '-'}, whole ad: {detail.asked.full_ad}; "
            f"yes: {'; '.join(yes) or 'none'}")
