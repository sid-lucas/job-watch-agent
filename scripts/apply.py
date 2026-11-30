"""Application documents for one stored offer (step 3). Brick 1 only for now: the CV.

The offer needs its stored requirements and its matching (scripts/match_offers.py). The local model
of MATCH_CHAIN chooses projects and skills of data/personal/cv_catalog.md by id; the code inserts
their exact text into data/personal/templates/CV.typ, compiles it with Typst on one page, and writes
data/personal/applications/<date>_<company>_<title>/ (CV.typ, CV.pdf, notes.md).

    python -u -m scripts.apply --offer-id 42 --cv-only --dry-run      # the choice only, nothing written
    python -u -m scripts.apply --offer-id 42 --cv-only
"""
import argparse
from pathlib import Path

from job_watch import config
from job_watch.application.catalog import read_catalog, read_cv_template
from job_watch.application.cv import make_cv
from job_watch.matching.compare import stored_results
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import stored_requirements
from job_watch.offers import storage


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offer-id", type=int, required=True, help="stored offer (id shown by match_offers)")
    parser.add_argument("--cv-only", action="store_true", help="the CV only (the letter comes next)")
    parser.add_argument("--dry-run", action="store_true", help="show the choice, write and compile nothing")
    parser.add_argument("--db", type=Path, help=f"database file (default: {config.DB_PATH})")
    args = parser.parse_args(argv)
    if not args.cv_only:
        parser.error("only --cv-only exists for now (the letter comes next)")
    if args.db:
        config.DB_PATH = args.db

    profile = read_profile()                    # stops here if MATCH_CHAIN holds a cloud model
    offer = storage.offer_by_id(args.offer_id)
    if offer is None:
        raise SystemExit(f"No offer with id {args.offer_id} in {config.DB_PATH}")
    requirements = stored_requirements(offer)
    if not requirements:
        raise SystemExit("No stored requirements for this offer: run scripts.match_offers on it first")
    results, why = stored_results(offer, requirements, profile)
    if results is None:
        raise SystemExit(f"No usable matching for this offer: {why}")
    catalog, template = read_catalog(), read_cv_template()

    print(f"#{offer['id']}  {offer['title']} @ {offer['company']}")
    result = make_cv(offer, results, catalog, template, dry_run=args.dry_run,
                     log=lambda line: print(f"      {line}", flush=True))
    s = result.selection
    print(f"  projects: {', '.join(p.id for p in s.projects) or '-'}")
    for category in catalog.categories():
        items = [sk.id for sk in s.skills if sk.category == category]
        if items:
            print(f"  {category}: {', '.join(items)}")
    for line in s.ignored:
        print(f"  ignored: {line}")
    for line in s.changes:
        print(f"  completed by the code: {line}")
    for line in result.removed:
        print(f"  taken out to fit one page: {line}")
    if result.failure:
        raise SystemExit(f"CV failed: {result.failure}")
    if args.dry_run:
        print("  dry run: nothing written")
    else:
        print(f"  {result.pages} page(s): {result.folder} ({', '.join(sorted(p.name for p in result.folder.iterdir()))})")


if __name__ == "__main__":
    main()
