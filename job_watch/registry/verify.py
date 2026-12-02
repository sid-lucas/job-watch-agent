"""Check a job list with the LLM page judge, following the links it proposes (Add a company)."""
from job_watch.web import access as web
from job_watch.web.browser import render_page_with_reason
from job_watch.judges.page_judge import judge_page_with_retry

MAX_HOPS = 2            # links followed after the first page

STRONG_WORDS = ("job", "offre", "emploi", "poste", "vacanc", "opening", "opportunit", "stellen")
WEAK_WORDS = ("career", "carri", "karriere")


def verify(company: str, start_url: str) -> tuple[str, str | None, list[dict]]:
    """Check one URL. Return (outcome, url, trail): "ok", "blocked", "not_found" or "retry"."""
    url, trail, visited = start_url, [], set()
    for hop in range(MAX_HOPS + 1):
        visited.add(url)
        access = web.robots_status(url)
        if access == web.ERROR:
            problem = web.robots_problem(url) or "unknown cause"
            trail.append({"url": url, "page_type": "not fetched",
                          "reason": f"robots.txt unreadable ({problem}): not opened, by caution"})
            return "retry", None, trail
        if access == web.DISALLOWED:
            trail.append({"url": url, "page_type": "not fetched", "reason": "forbidden by robots.txt"})
            return "blocked", url, trail
        page, problem = render_page_with_reason(url)
        if page is None:
            trail.append({"url": url, "page_type": "not fetched", "reason": f"page failed to load: {problem}"})
            return "retry", None, trail

        answer = judge_page_with_retry(company, page)
        if answer is None:
            trail.append({"url": page["url"], "page_type": "not judged", "reason": "LLM unavailable"})
            return "retry", None, trail
        trail.append({"url": page["url"], "page_type": answer.page_type,
                      "owner": answer.owner_matches, "reason": answer.reason})
        if answer.owner_matches == "no":
            return "not_found", None, trail     # page of another organisation: never accepted
        if answer.page_type == "job_list":
            return "ok", page["url"], trail
        if not answer.jobs_link or answer.jobs_link in visited or hop == MAX_HOPS:
            return "not_found", None, trail
        url = answer.jobs_link
    return "not_found", None, trail


def score(candidate: dict) -> int:
    text = (candidate.get("title", "") + " " + candidate["url"]).lower()
    return 2 * sum(w in text for w in STRONG_WORDS) + sum(w in text for w in WEAK_WORDS)
