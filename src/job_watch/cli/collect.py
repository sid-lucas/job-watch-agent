"""Collect offers (RSS feed and career sites of the registry), filter, score, store, show; on the
command line (the same as main.py before the terminal app).

    job-watch collect                                                  # RSS and every career site of the registry
    job-watch collect --sources rss                                    # RSS only
    job-watch collect --sources career_sites --companies "Lombard Odier,ICRC"
    job-watch collect --all                                            # read again the lists read recently too
    job-watch collect --continue-local                                 # go on with the local model without Gemini
    job-watch collect --db /tmp/try.db --registry /tmp/registry.json   # other database and registry

A company whose list was read completely, or in part with offers found (stopped by the site or a budget),
less than 20 h ago (settings.toml, [collect] reread_hours) is skipped, so that a stopped collection goes on
where it stopped; --all reads every list again.

When Gemini cannot answer (key missing or refused, quota spent, network), the collection stops after the
current company and says why; what was collected is saved. With continue_local = true in settings.toml
([collect]), or --continue-local for one run, it goes on, much slower, with a measured local model only (config.MEASURED_LOCAL_MODELS);
what it decides is provisional: the offers it keeps are marked "local", and Gemini judges all of them later.
"""
import argparse
from collections import Counter
from pathlib import Path

from job_watch import checks, config, llm, stopping
from job_watch.offers.display import print_offer
from job_watch.offers.graph import STOPPED_NOW, build_graph
from job_watch.report import note, open_log, say

SOURCES = ("rss", "career_sites")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="job-watch collect", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sources", default=",".join(SOURCES),
                        help="comma-separated: rss, career_sites (default: both)")
    parser.add_argument("--companies", help="comma-separated registry companies (default: every 'ok' entry)")
    parser.add_argument("--all", action="store_true", dest="read_all",
                        help="read again the lists read (completely, or in part with offers found) less than "
                             f"{config.COLLECT_SKIP_HOURS:g} h ago (skipped by default)")
    parser.add_argument("--continue-local", action="store_true",
                        help="go on with the local model (slow) when Gemini cannot answer, instead of stopping "
                             "(always: continue_local = true in settings.toml, [collect])")
    parser.add_argument("--db", type=Path, help=f"database file (default: {config.DB_PATH})")
    parser.add_argument("--registry", type=Path, help=f"career sites registry (default: {config.REGISTRY_PATH})")
    args = parser.parse_args(argv)
    args.sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    unknown = set(args.sources) - set(SOURCES)
    if unknown:
        parser.error(f"unknown source(s): {', '.join(sorted(unknown))}")
    args.companies = [c.strip() for c in args.companies.split(",") if c.strip()] if args.companies else None
    return args


def show_set_aside_at_listing(result: dict) -> None:
    """New career-site offers set aside before the detail, by company, to be read by eye:
    first those whose domain is not kept (title | domain), then the reject criteria (title | reason)."""
    for collection in result.get("collections", []):
        new = set(collection.new_keys)
        aside = [o for o in collection.offers if o.key in new and o.rejected_by]
        by_domain = [o for o in aside if o.rejected_by[0].startswith("rejected: domain not kept ")]
        by_rule = [o for o in aside if o not in by_domain]
        if by_domain:
            say(f"\nSet aside by the triage at {collection.company} ({len(by_domain)}): title | domain")
            for offer in by_domain:
                say(f"  {offer.title[:90]} | {offer.domain}")
        if by_rule:
            say(f"\nSet aside by a reject criterion at {collection.company} ({len(by_rule)}): title | reason")
            for offer in by_rule:
                say(f"  {offer.title[:90]} | {'; '.join(r.removeprefix('rejected: ') for r in offer.rejected_by)}")


def show_rejected_after_detail(result: dict) -> None:
    """New career-site offers kept at the listing, then rejected by a criterion on the whole ad,
    by company: title | criterion | quote."""
    new_pairs = set(map(tuple, result.get("new_offers", [])))
    rejected = [o for o in result["offers"] if (o["company"], o["key"]) in new_pairs
                and o["source"] == "career_site" and o.get("full_ad") and o["status"] == "rejected"]
    for company in dict.fromkeys(o["company"] for o in rejected):
        offers = [o for o in rejected if o["company"] == company]
        say(f"\nRejected after the full ad at {company} ({len(offers)}): title | criterion | quote")
        for offer in offers:
            for reason in offer["reasons"]:
                criterion, _, quote = reason.removeprefix("rejected: ").partition(" | ")
                say(f"  {offer['title'][:90]} | {criterion} | {quote}")


def show(result: dict) -> None:
    """Print the new offers of the run, best scores first."""
    new_pairs = set(map(tuple, result.get("new_offers", [])))
    new_offers = [o for o in result["offers"] if (o["company"], o["key"]) in new_pairs]
    if not new_offers:
        say("\nNo new offers since last run.")
        return

    kept = [o for o in new_offers if o["status"] == "new"]
    rejected = [o for o in new_offers if o["status"] == "rejected"]
    good = sorted((o for o in kept if o["score"] >= config.MIN_SCORE),
                  key=lambda o: o["score"], reverse=True)

    say(f"\n{len(new_offers)} new offers: {len(good)} above score {config.MIN_SCORE}, "
        f"{len(kept) - len(good)} below, {len(rejected)} rejected")

    for o in good[:config.MAX_DISPLAY]:
        print_offer(o, out=say)

    if len(good) > config.MAX_DISPLAY:
        say(f"\n... and {len(good) - config.MAX_DISPLAY} more above score {config.MIN_SCORE}")

    if rejected:
        reasons = Counter(r.split(" | ")[0].removeprefix("rejected: ") for o in rejected for r in o["reasons"])
        say("\nRejection reasons: " + ", ".join(f"{r} ({n})" for r, n in reasons.most_common()))


def main(argv: list[str] | None = None) -> dict:
    args = parse_args(argv)
    if args.db:
        config.DB_PATH = args.db
    if args.registry:
        config.REGISTRY_PATH = args.registry
    found = checks.require("collect", career_sites="career_sites" in args.sources)   # Chromium for career sites
    open_log()
    note(f"run: job-watch collect {' '.join(argv or [])}".rstrip())
    checks.skip_gemini(found)
    if args.continue_local or config.CONTINUE_LOCAL:
        llm.allow_local()
    before, tokens = llm.model_calls(), llm.token_usage()
    state = {"offers": [], "sources": args.sources, "stop": stopping.stop_requested}
    if args.companies:
        state["companies"] = args.companies
    if args.read_all:
        state["read_all"] = True
    with stopping.ctrl_c() as stopped, llm.paced():      # spaced Gemini requests (limit per minute)
        result = build_graph().invoke(state)
    show(result)
    show_set_aside_at_listing(result)
    show_rejected_after_detail(result)
    say(f"\n{llm.calls_line(before)}")
    say(llm.usage_line(tokens))
    if result.get("stopped"):
        go_on = ("; job-watch collect --continue-local (or continue_local = true in settings.toml) goes on with "
                 "the local model (slow, provisional results)"
                 if llm.measured_local_models() else "")
        say(llm.special_stop(result["stopped"])
            or f"Stopped: {result['stopped']}. The offers and companies left wait for the next run{go_on}")
    if stopped.is_set():
        note("stopped now by the user (Ctrl+C)")
        say(f"Stopped now (Ctrl+C): {STOPPED_NOW}")
        raise SystemExit(130)
    return result

