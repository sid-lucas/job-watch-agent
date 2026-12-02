"""Check the page judge against pages verified by hand (evals/cases/page_judge.json, one LLM call per case)."""
import json
from pathlib import Path

from job_watch.judges.page_judge import judge_page_with_retry
from job_watch.web.browser import render_page

CASES_PATH = Path(__file__).parent / "cases" / "page_judge.json"


def load_cases() -> list[dict]:
    """Pages verified by hand: company, url, accepted (should the page be accepted as the company's job
    list?), and an optional context given to the judge."""
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def main():
    cases = load_cases()
    correct, judged = 0, 0
    for case in cases:
        company, url, expected = case["company"], case["url"], case["accepted"]
        page = render_page(url)
        if page is None:
            print(f"SKIP  {company:22} page not allowed or failed to load")
            continue
        answer = judge_page_with_retry(company, page, case.get("context", ""))
        if answer is None:
            print(f"SKIP  {company:22} LLM unavailable")
            continue
        judged += 1
        accepted = answer.page_type == "job_list" and answer.owner_matches != "no"
        ok = accepted == expected
        correct += ok
        print(f"{'OK  ' if ok else 'FAIL'}  {company:22} {answer.page_type:13} owner={answer.owner_matches:8} {answer.reason}")
        if answer.jobs_link:
            print(f"      next link: {answer.jobs_link}")
    print(f"\n{correct} / {judged} correct ({len(cases) - judged} skipped)")


if __name__ == "__main__":
    main()