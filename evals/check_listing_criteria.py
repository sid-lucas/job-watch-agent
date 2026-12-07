"""Measure the criteria on listing titles (offers/scoring.screen_listings) on the public sample titles of
evals/cases/list_agent.json, with the example criteria of the package (examples/criteria.example.toml), never
the criteria of the job-watch folder. Gemini only: the local model is never used, and a run stops without a
report as soon as a title is left without an answer of Gemini (daily quota, key, billing...).

    python -u -m evals.check_listing_criteria --alone            # one title per call
    python -u -m evals.check_listing_criteria                    # config.CRITERIA_BATCH_SIZE titles per call
    python -u -m evals.check_listing_criteria --compare A.json B.json

The Gemini key comes from the environment (GEMINI_API_KEY) or from the .env of JOB_WATCH_HOME. Each run writes
evals/reports/<date>_listing_criteria_<mode>.json: per title, kept or set aside, the reasons and the answers;
--compare lists the titles whose verdict or answers differ between two reports. Gemini answers vary a little
from one run to the next: compare two runs of the same mode to see that noise.
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from job_watch import config, llm
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers.scoring import screen_listings
from job_watch.user_settings import parse_files

CASES_FILE = Path(__file__).parent / "cases" / "list_agent.json"
REPORTS_DIR = Path(__file__).parent / "reports"


def example_settings():
    """The criteria of the example files of the package."""
    read = lambda name: (config.EXAMPLES_DIR / name).read_text(encoding="utf-8")  # noqa: E731
    return parse_files(read("settings.example.toml"), read("criteria.example.toml"))[1]


def titles_by_company() -> dict[str, list[str]]:
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    cases = cases["cases"] if isinstance(cases, dict) else cases
    return {case["company"]: [sample["title"] for sample in case["sample_titles"]] for case in cases}


def run(alone: bool) -> dict:
    """Every title judged, by company as in a collection; exits without a report when Gemini stops answering."""
    if cause := llm.local_only_cause():
        sys.exit(f"Gemini cannot answer: {cause}. No report written.")
    config.SETTINGS = example_settings()
    if alone:
        config.CRITERIA_BATCH_SIZE = 1
    results, before, start = [], llm.model_calls(), time.perf_counter()
    with llm.paced():
        for company, titles in titles_by_company().items():
            offers = [CheckedOffer(title=title, location="", link="", reference="", verified=False, key=str(n))
                      for n, title in enumerate(titles)]
            screen_listings(offers, company, log=lambda line: print(f"  {line}", flush=True))
            if cause := llm.local_only_cause() or ("no answer of Gemini" if any(o.asked is None for o in offers)
                                                   else ""):
                sys.exit(f"Stopped at {company}: {cause}. No report written.")
            for offer in offers:
                answers = {answer.id: answer.answer for answer in offer.asked.criteria_answers or []}
                results.append({"company": company, "title": offer.title, "kept": not offer.rejected_by,
                                "rejected_by": offer.rejected_by, "answers": answers,
                                "model": offer.asked.criteria_model})
            print(f"{company}: {len(offers)} titles, {sum(not o.rejected_by for o in offers)} kept", flush=True)
    return {"mode": "alone" if alone else f"batches of {config.CRITERIA_BATCH_SIZE}",
            "calls": llm.calls_since(before), "seconds": round(time.perf_counter() - start, 1), "titles": results}


def compare(first: dict, second: dict) -> None:
    """The titles whose verdict, or answers, differ between two reports."""
    other = {(t["company"], t["title"]): t for t in second["titles"]}
    verdicts = answers = 0
    for title in first["titles"]:
        found = other.get((title["company"], title["title"]))
        if found is None:
            print(f"only in the first report: {title['company']} | {title['title']}")
            continue
        if title["kept"] != found["kept"] or title["rejected_by"] != found["rejected_by"]:
            verdicts += 1
            print(f"verdict: {title['company']} | {title['title']}: {title['rejected_by'] or 'kept'} -> "
                  f"{found['rejected_by'] or 'kept'}")
        changed = sorted(key for key in title["answers"].keys() | found["answers"].keys()
                         if title["answers"].get(key) != found["answers"].get(key))
        if changed:
            answers += 1
            print(f"answers: {title['company']} | {title['title']}: "
                  + ", ".join(f"{key} {title['answers'].get(key)} -> {found['answers'].get(key)}" for key in changed))
    for name, report in (("first", first), ("second", second)):
        print(f"{name}: {report['mode']}, {sum(report['calls'].get(k, 0) for k in report['calls'] if ' ' not in k)} "
              f"calls answered, {report['seconds']} s, {sum(t['kept'] for t in report['titles'])} of "
              f"{len(report['titles'])} kept")
    print(f"{len(first['titles'])} titles: {verdicts} verdicts changed, {answers} with other answers")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--alone", action="store_true", help="one title per call")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("FIRST", "SECOND"))
    args = parser.parse_args()
    if args.compare:
        compare(*(json.loads(path.read_text(encoding="utf-8")) for path in args.compare))
        return
    report = run(args.alone)
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / f"{datetime.now():%Y-%m-%d_%H%M}_listing_criteria_{'alone' if args.alone else 'batches'}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(report['titles'])} titles, calls: {report['calls']}, {report['seconds']} s\nreport: {path}")


if __name__ == "__main__":
    main()
