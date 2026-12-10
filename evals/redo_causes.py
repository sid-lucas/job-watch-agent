"""Why matched offers are marked ↻ (to redo), by cause, counts only (no LLM call, no text of an ad or of the
profile printed). An offer is ↻ when (matching/run.redo_checker):
- its extraction fingerprint is not the current one (requirements.prompt_id): extracted with other role names
  (no [roles] then: "before the roles"), or with other rules or another version of the schema;
- the basis of its stored match is not the current one (compare.basis_id): its requirements as checked
  now, or the profile, differ from those the comparison was given on (job-watch match --rescore then
  judges it again no more: only a new match can).

    python -u -m evals.redo_causes                  # counts, nothing written
    python -u -m evals.redo_causes --mark-current   # also: the offers ↻ only for being extracted before the
                                                    # roles get the current fingerprint (their requirements
                                                    # are those of the current rules)

--mark-current keeps the stored facts as they are: run job-watch match --facts-only first for facts given
with the roles (it leaves an offer it did out of this case).
"""
import argparse
from collections import Counter

from job_watch.matching import compare
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import prompt_id, stored_requirements
from job_watch.matching.store import all_stored
from job_watch.offers import storage

NO_ROLES = {"target": [], "secondary": [], "excluded": []}


def causes(profile: str) -> tuple[Counter, list[dict]]:
    """(counts by cause, the offers ↻ only for being extracted before the roles)."""
    current, before_roles = prompt_id(), prompt_id(NO_ROLES)
    found, marked = Counter(), []
    for match in all_stored():
        offer = storage.offer_by_key(match["company"], match["key"])
        requirements = stored_requirements(offer) if offer else None
        if match["score"] is None or not requirements:
            found["not counted (no score or no stored requirements)"] += 1
            continue
        stored = offer.get("ad_requirements_prompt")
        extraction = "" if stored == current else "before the roles" if stored == before_roles else "other rules"
        basis = bool(compare.unusable(match, requirements, profile))
        if not extraction and not basis:
            found["current"] += 1
        elif extraction and not basis:
            found[f"extraction fingerprint only ({extraction})"] += 1
            if extraction == "before the roles":
                marked.append(offer)
        elif basis and not extraction:
            found["match basis only (requirements or profile changed)"] += 1
        else:
            found[f"both (extraction: {extraction}; match basis)"] += 1
    return found, marked


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.redo_causes", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mark-current", action="store_true",
                        help="give the current fingerprint to the offers ↻ only for being extracted before the roles")
    args = parser.parse_args(argv)
    found, marked = causes(read_profile())
    print(f"{sum(found.values())} matched offers")
    for cause, count in found.most_common():
        print(f"  {count:>4}  {cause}")
    if args.mark_current:
        for offer in marked:
            storage.mark_current(offer["company"], offer["key"], prompt_id())
        print(f"{len(marked)} offers marked current (extraction fingerprint); stored facts kept")
    elif marked:
        print(f"{len(marked)} of them can be marked current: --mark-current")


if __name__ == "__main__":
    main()
