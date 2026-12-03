"""Delete everything stored about the offers of one company, to collect it again from scratch.

    job-watch dev forget-company "COMPANY" --dry-run    # what would be deleted, nothing changed
    job-watch dev forget-company "COMPANY"

In offers.db: its offers, its listed offers and the readings of its job list; in matching.db (personal
data): the matching results and the statuses of its offers (seen, dismissed, links checked). The name
is the exact name of the registry, case included. Kept: the company in the registry (the next
collection reads its job list again) and the CVs and letters already written.
"""
import argparse

from job_watch.matching import store
from job_watch.offers import storage


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch dev forget-company", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("company", help="exact name of the company, as in the registry")
    parser.add_argument("--dry-run", action="store_true", help="show what would be deleted, change nothing")
    args = parser.parse_args(argv)
    counts = {**storage.company_rows(args.company), **store.company_rows(args.company)}
    if not any(counts.values()):
        raise SystemExit(f"Nothing stored for {args.company!r} (the exact name, as in the registry: "
                         f"job-watch registry show).")
    lines = ", ".join(f"{count} in {table}" for table, count in counts.items())
    if args.dry_run:
        print(f"Would delete for {args.company}: {lines}. Nothing changed (dry run).")
        return
    storage.company_rows(args.company, delete=True)
    store.company_rows(args.company, delete=True)
    print(f"Deleted for {args.company}: {lines}. Its registry entry is kept: the next collection reads it again.")
