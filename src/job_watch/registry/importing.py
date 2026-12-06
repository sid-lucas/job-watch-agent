"""Import a list of organisations into the registry (job-watch registry import FILE).

The list: a text file, one organisation per line, "Name" or "Name | URL of its job list"; empty lines
and lines starting with # are ignored. A line that cannot be read (no name, a URL that is not http(s),
a name twice) stops the import before anything is done: the file is fixed first.

Each organisation goes the way of one company added by hand, with the same guardrails:
- with a URL: the way of registry add (robots.txt and blocked domains, the page rendered, the page judge:
  about one Gemini call), no web search; when the judge sees an overview or a search form with a link to
  the job list, that link is followed once, with the same guardrails and on the site of the organisation
  or a known recruiting platform only, and the page it leads to is judged (and written) in its place;
- without a URL (only with --search): the way of Add a company (registry/identify.py, then
  registry/careers.py: one or two Serper requests, a few Gemini calls).
Only a certain case is written: the judge confirms a job list owned by the organisation, its website
confirmed by the search, one organisation found, no group, nothing close in the registry. Every other
case is kept in the import state with its status and its reason, and nothing is written:
- blocked: robots.txt forbids the page, or a blocked domain;
- not_found: no job list found;
- to_check: a doubt for the user to settle (the judge does not confirm the page or its owner, several
  organisations found, a website not confirmed, a group's list, a name close to one of the registry...).
An organisation of the registry (same name or alias) is skipped; with --recheck its job list is judged
again (the URL of the line, else the one of the registry) and the result reported, the registry never
changed.

Resuming: the result of each organisation is saved in the import state (registry_import.json next to the
registry) as soon as it is known, so a stopped import starts again where it stopped and never pays twice
for an organisation (--restart forgets the state). A "to_check" of a line with a URL saved under older rules
of judgement (RULES) is judged again; the other results are kept. The import stops cleanly, before the next
organisation, when Gemini can no longer answer (daily quota spent, key refused): a judgement given by
the local model in place of Gemini is never used (the organisation is judged again on the next run).
It stops too on a failed web search (the credits may be spent), on Ctrl+C (stopping.py), or after
--limit organisations. A temporary failure (robots.txt unreadable, page not loaded) is not saved: tried
again on the next run.
"""
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from job_watch import config, llm, quota, stopping
from job_watch.judges import page_judge
from job_watch.registry import careers, identify, verify
from job_watch.registry.add_company import AddRequest
from job_watch.registry.lookup import find_company
from job_watch.registry.store import detect_platform, load_registry, save_registry
from job_watch.text import fold
from job_watch.web import access as web
from job_watch.web import browser

STATE_NAME = "registry_import.json"
RESOLVED_BY = "import"
Status = Literal["ok", "blocked", "not_found", "to_check"]
STATUSES: tuple[str, ...] = ("ok", "blocked", "not_found", "to_check")
# The rules of the judgement, saved with each result: a "to_check" of a line with a URL saved under older
# rules is judged again (2: an empty job list is a job list, the link of an overview is followed once)
RULES = 2
# Pages whose link to the job list is followed once (check_url)
FOLLOWED = ("overview", "search_form")
# Cost of one organisation found by search, at most (the dry run gives a range): Serper requests, and
# Gemini calls (guess and choice, then the pages of its website and of the search candidates)
SEARCHES_PER_ORGANISATION = 2
MAX_PAGES_PER_SEARCH = (1 + verify.MAX_HOPS) * (1 + careers.MAX_SEARCH_CANDIDATES)
CALLS_TO_IDENTIFY = 2


# ---------- the list ----------

class ListEntry(BaseModel):
    line: int
    name: str
    url: str = ""

    @property
    def key(self) -> str:
        return fold(self.name, spaces=True)


def _readable_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and "." in (parts.hostname or "") and " " not in url


def parse_list(text: str) -> tuple[list[ListEntry], list[str]]:
    """The organisations of a list, and one problem per line that cannot be read (its number first)."""
    entries, problems, seen = [], [], {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, _, url = line.partition("|")
        name, url = " ".join(name.split()), url.strip()
        if not name:
            problems.append(f"line {number}: no name before the |")
        elif "|" in url:
            problems.append(f"line {number}: more than one |")
        elif "|" in line and not _readable_url(url):
            problems.append(f"line {number}: {url or 'empty URL'} is not a web address (http:// or https://)")
        elif fold(name, spaces=True) in seen:
            problems.append(f"line {number}: {name} is already on line {seen[fold(name, spaces=True)]}")
        else:
            seen[fold(name, spaces=True)] = number
            entries.append(ListEntry(line=number, name=name, url=url))
    return entries, problems


# ---------- the import state (public data: names, URLs, statuses) ----------

def state_path() -> Path:
    return config.REGISTRY_PATH.with_name(STATE_NAME)


def load_state() -> dict:
    """{"done": {key: result}, "rechecked": {key: result}}; empty without a file (or an unreadable one)."""
    try:
        state = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    return {"done": dict(state.get("done") or {}), "rechecked": dict(state.get("rechecked") or {})}


def save_state(state: dict) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)                       # never a half-written state


# ---------- what an import would do ----------

class Planned(BaseModel):
    """Every organisation of the list, by what the import does with it."""
    by_url: list[ListEntry] = []            # judged from the URL of the line
    by_search: list[ListEntry] = []         # found by a web search (--search)
    without_search: list[ListEntry] = []    # no URL, and --search not given: left for later
    close: list[tuple[ListEntry, str]] = [] # a close name in the registry: to check, nothing paid
    listed: list[tuple[ListEntry, str]] = []    # in the registry (same name or alias): skipped
    recheck: list[tuple[ListEntry, str]] = []   # in the registry, judged again (--recheck): the URL to judge
    done: list[ListEntry] = []              # a result saved by an earlier run
    rejudged: list[ListEntry] = []          # to check under older RULES: judged again (in by_url too)


def plan(entries: list[ListEntry], registry: dict, state: dict, search: bool = False,
         recheck: bool = False) -> Planned:
    planned = Planned()
    for entry in entries:
        found = find_company(entry.name, registry)
        if found is not None and found.how in ("name", "alias"):
            if not recheck:
                planned.listed.append((entry, found.name))
            elif entry.key in state["rechecked"]:
                planned.done.append(entry)
            elif entry.url or registry[found.name].get("jobs_url"):
                planned.recheck.append((entry, entry.url or registry[found.name]["jobs_url"]))
            else:
                planned.listed.append((entry, found.name))
            continue
        saved = state["done"].get(entry.key)
        current = bool(saved) and saved.get("url", "") == entry.url and saved.get("status") in STATUSES
        if current and entry.url and saved["status"] == "to_check" and saved.get("rules", 1) < RULES:
            planned.rejudged.append(entry)
            current = False
        if current:
            planned.done.append(entry)
        elif found is not None:
            planned.close.append((entry, found.name))
        elif entry.url:
            planned.by_url.append(entry)
        elif search:
            planned.by_search.append(entry)
        else:
            planned.without_search.append(entry)
    return planned


class Estimate(BaseModel):
    pages: int                      # lines with a URL to judge: 1 Gemini call each, 2 when a link is followed
    searches_max: int               # Serper requests, at most
    gemini_min: int                 # Gemini calls, at least and at most
    gemini_max: int
    gemini_left_today: int | None   # requests left today on the Gemini models of the public chain (None: no limit known)


def estimate(planned: Planned, now=None) -> Estimate:
    """The cost of an import, without any call (--dry-run)."""
    pages = len(planned.by_url) + len(planned.recheck)
    searches = len(planned.by_search)
    usage = quota.chain_usage(config.PUBLIC_CHAIN, now)
    limits = [(limit - count) for _, count, limit in usage if limit is not None]
    left = sum(max(0, n) for n in limits) if usage and len(limits) == len(usage) else None
    return Estimate(pages=pages, searches_max=SEARCHES_PER_ORGANISATION * searches,
                    gemini_min=pages + (CALLS_TO_IDENTIFY + 1) * searches,
                    gemini_max=2 * pages + (CALLS_TO_IDENTIFY + MAX_PAGES_PER_SEARCH) * searches,
                    gemini_left_today=left)


# ---------- one organisation ----------

class Outcome(BaseModel):
    status: Status | Literal["retry", "stop"]
    reason: str
    key: str = ""                   # the registry name of an organisation to write (status ok)
    entry: dict | None = None
    url: str = ""                   # the job list found or judged
    searches: int = 0               # Serper requests made
    pages: int = 0                  # pages judged


def _same_list(url: str, registry: dict) -> str | None:
    return next((name for name, entry in registry.items() if entry.get("jobs_url") == url), None)


def _open(url: str) -> tuple[Outcome | None, dict | None]:
    """robots.txt (and blocked domains), then the page: (None, the page), or (why it was not opened, None)."""
    access = web.robots_status(url)
    if access == web.ERROR:
        return Outcome(status="retry", reason="robots.txt unreadable: tried again on the next run"), None
    if access == web.DISALLOWED:
        return Outcome(status="blocked", reason="forbidden by robots.txt or blocked domain", url=url), None
    page = browser.render_page(url)
    if page is None:
        return Outcome(status="retry", reason="page failed to load: tried again on the next run"), None
    if not web.can_fetch(page["url"]):
        return Outcome(status="blocked", reason=f"redirected to a page that is not allowed: {page['url']}",
                       url=url), None
    return None, page


def _link_refused(link: str, *sites: str) -> str:
    """Why a link to the job list is not followed ("" when it may be): it must stay on the site of the
    organisation (the URL of the line, or the page it led to) or go to a known recruiting platform."""
    site = identify.domain(link)
    if not site:
        return "unreadable link"
    if identify.not_a_company_site(site):
        return f"{site} is not a site of the organisation"
    if detect_platform(link) or any(identify.same_site(site, identify.domain(url)) for url in sites):
        return ""
    return f"{site} is neither its site nor a known recruiting platform"


def _step(page: dict, answer: page_judge.PageCheck) -> dict:
    return {"url": page["url"], "page_type": answer.page_type, "owner": answer.owner_matches, "reason": answer.reason}


def check_url(name: str, url: str, registry: dict, today: date | None = None) -> Outcome:
    """The way of registry add (registry/add.py): robots.txt, the page, the judge. Certain: a job list
    owned by the organisation; a judge that does not confirm it is a doubt (the user gave the URL).
    An overview or a search form with a link to the job list: that link is followed once, with the same
    guardrails (FOLLOWED), and the page it leads to is judged in its place."""
    failed, page = _open(url)
    if failed:
        return failed
    answer = page_judge.judge_page_with_retry(name, page)
    if answer is None:
        return Outcome(status="stop", reason="no model could judge the page")
    trail, before = [_step(page, answer)], ""
    if answer.page_type in FOLLOWED and answer.jobs_link and answer.owner_matches != "no":
        link, before = answer.jobs_link, f"{answer.page_type} at {page['url']}, then "
        refused = _link_refused(link, url, page["url"])
        if refused:
            return Outcome(status="to_check", reason=f"the judge says {answer.page_type}, its link to the list {link} "
                                                     f"is not followed ({refused}): {answer.reason}",
                           url=page["url"], pages=1)
        failed, page = _open(link)
        if failed:
            return failed.model_copy(update={"reason": f"its link to the list {link}: {failed.reason}", "pages": 1})
        answer = page_judge.judge_page_with_retry(name, page)
        if answer is None:
            return Outcome(status="stop", reason="no model could judge the page", pages=1)
        trail.append(_step(page, answer))
    found = Outcome(status="to_check", reason="", url=page["url"], pages=len(trail))
    if answer.page_type != "job_list":
        link = f" (link to the list: {answer.jobs_link})" if answer.jobs_link else ""
        found.reason = f"{before}the judge says {answer.page_type}, not a job list{link}: {answer.reason}"
        return found
    if answer.owner_matches != "yes":
        found.reason = f"{before}the judge cannot confirm the owner ({answer.owner_matches}): {answer.reason}"
        return found
    other = _same_list(page["url"], registry)
    if other:
        found.reason = f"the same job list as {other} in the registry"
        return found
    entry = {
        "aliases": config.SETTINGS.company(name).aliases,
        "status": "ok",
        "jobs_url": page["url"],
        "platform": detect_platform(page["url"]),
        "candidates": [],
        "blocked_results": 0,
        "resolved_by": RESOLVED_BY,
        "candidates_judged": True,
        "verified": {"date": (today or date.today()).isoformat(), "trail": trail},
    }
    return Outcome(status="ok", reason=f"{before}job list confirmed: {answer.reason}", key=name, entry=entry,
                   url=page["url"], pages=len(trail))


def _not_judged(trail: list[dict]) -> bool:
    """A page no model could judge (registry/verify.py)."""
    return any(step.get("page_type") == "not judged" for step in trail)


def _forbidden(step: dict) -> bool:
    return step.get("page_type") == "not fetched" and (step.get("reason") or "").startswith("forbidden")


def _temporary(trail: list[dict]) -> bool:
    """A page not opened for a cause that may pass (robots.txt unreadable, page failed to load)."""
    return any(step.get("page_type") == "not fetched" and not _forbidden(step) for step in trail)


def _judged(trail: list[dict]) -> int:
    return sum(step.get("page_type") not in ("not fetched", "not judged") for step in trail)


def check_by_search(name: str, registry: dict, today: date | None = None) -> Outcome:
    """The way of Add a company: identify the organisation (1 Serper request), then find and verify its
    job list (its website, then 1 Serper request). Certain only with one organisation, its website
    confirmed by the search, its own job list, nothing of it in the registry yet."""
    found = identify.identify(AddRequest(name=name), registry)
    if found.failure:
        return Outcome(status="stop", reason=f"identification: {found.failure}", searches=found.serper_requests)
    searches = found.serper_requests
    if found.local:
        return Outcome(status="stop", reason="identified by the local model, not used", searches=searches)
    if not found.proposals:
        return Outcome(status="not_found", reason="the web search shows no organisation of this name", searches=searches)
    if len(found.proposals) > 1:
        names = ", ".join(f"{p.name} ({p.website or 'no website'})" for p in found.proposals)
        return Outcome(status="to_check", reason=f"several organisations found: {names}", searches=searches)
    proposal = found.proposals[0]
    if proposal.listed_as:
        return Outcome(status="to_check", reason=f"found as {proposal.name}, already in the registry as "
                                                 f"{proposal.listed_as}?", searches=searches)
    if proposal.website_status != "confirmed":
        return Outcome(status="to_check", reason=f"found {proposal.name}, website {proposal.website or 'unknown'} "
                                                 f"{proposal.website_status}", searches=searches)
    page = careers.find_careers_page(proposal)
    searches += page.serper_requests
    pages = _judged(page.trail)
    if page.url is None:
        if _not_judged(page.trail):
            return Outcome(status="stop", reason="no model could judge the pages", searches=searches, pages=pages)
        if any(f.startswith("web search: failed") for f in page.failures):
            return Outcome(status="stop", reason=page.failures[-1], searches=searches, pages=pages)
        if _temporary(page.trail):          # not tried again: a new run would pay the searches again
            return Outcome(status="to_check", reason=f"a page could not be opened: {page.reason}",
                           searches=searches, pages=pages)
        if page.trail and all(_forbidden(step) for step in page.trail):
            return Outcome(status="blocked", reason=page.reason, searches=searches, pages=pages)
        return Outcome(status="not_found", reason=page.reason or "no job list found", searches=searches, pages=pages)
    owner = next((step.get("owner") for step in reversed(page.trail) if step.get("url") == page.url), None)
    if owner != "yes":                      # verify.py accepts an owner the judge could not tell
        return Outcome(status="to_check", reason=f"the judge cannot confirm the owner of {page.url} ({owner})",
                       url=page.url, searches=searches, pages=pages)
    planned = careers.plan(name, "", proposal, page, registry, today)
    if planned.existing:
        return Outcome(status="to_check", reason=f"its job list {page.url} is the one of {planned.existing} in the "
                                                 f"registry", url=page.url, searches=searches, pages=pages)
    if page.owner == "group":
        return Outcome(status="to_check", reason=f"the job list of its group {planned.key}: {page.url}",
                       url=page.url, searches=searches, pages=pages)
    planned.entry["resolved_by"] = RESOLVED_BY
    return Outcome(status="ok", reason=f"job list confirmed: {page.reason}", key=planned.key, entry=planned.entry,
                   url=page.url, searches=searches, pages=pages)


# ---------- the import ----------

class Result(BaseModel):
    name: str
    url: str = ""                   # the URL of the line
    status: str
    reason: str
    found: str = ""                 # the job list found or judged
    date: str = ""
    rules: int = RULES              # the RULES it was judged under (1 when not saved: the first ones)


class ImportReport(BaseModel):
    counts: dict[str, int] = {}     # every organisation of the list with a result, by status (earlier runs too)
    to_check: list[Result] = []     # the doubts to settle, every run
    rechecked: list[Result] = []    # this run, --recheck
    written: list[str] = []         # this run: the registry names written
    skipped: int = 0                # in the registry
    left: int = 0                   # not done yet (stopped, --limit, temporary failure)
    without_search: int = 0         # no URL and no --search
    retry: list[Result] = []        # this run: temporary failures, tried again on the next run
    stopped: str = ""               # why this run stopped before the end ("" when it did not)
    searches: int = 0               # this run
    pages: int = 0                  # this run


def _write(outcome: Outcome) -> Outcome:
    """Write one certain organisation, the registry read again just before (another run may have changed
    it); a doubt when it was added meanwhile."""
    registry = load_registry()
    if find_company(outcome.key, registry) is not None or outcome.key in registry:
        return outcome.model_copy(update={"status": "to_check", "reason": f"{outcome.key} was added to the registry "
                                                                         f"meanwhile: nothing written"})
    registry[outcome.key] = outcome.entry
    save_registry(registry)
    return outcome


def run_import(entries: list[ListEntry], search: bool = False, recheck: bool = False, restart: bool = False,
               limit: int | None = None, log: Callable[[str], None] | None = None,
               today: date | None = None) -> ImportReport:
    """Import the organisations of a list (module docstring); log: one line per organisation."""
    log = log or (lambda line: None)
    today = today or date.today()
    state = {"done": {}, "rechecked": {}} if restart else load_state()
    if restart:
        save_state(state)                   # forgotten on disk too, even when nothing is saved by this run
    registry = load_registry()
    planned = plan(entries, registry, state, search, recheck)
    report = ImportReport(skipped=len(planned.listed), without_search=len(planned.without_search))

    def save(entry: ListEntry, outcome: Outcome, where: str = "done") -> Result:
        result = Result(name=entry.name, url=entry.url, status=outcome.status, reason=outcome.reason,
                        found=outcome.url, date=today.isoformat(), rules=RULES)
        state[where][entry.key] = result.model_dump()
        save_state(state)
        return result

    for entry, other in planned.close:                  # nothing to pay: a doubt at once
        save(entry, Outcome(status="to_check", reason=f"close to {other} in the registry: the same organisation?"))
    work = [(entry, "") for entry in planned.by_url + planned.by_search] + planned.recheck
    done = 0
    with llm.paced():                   # spaced Gemini requests: the limit per minute is not reached
        for number, (entry, recheck_url) in enumerate(work, start=1):
            if limit is not None and done >= limit:
                report.stopped = f"--limit {limit} reached"
                break
            if stopping.stop_requested():
                report.stopped = "stopped by the user"
                break
            if llm.only_local_left():
                report.stopped = f"Gemini can no longer answer ({llm.local_only_cause()}): run the import again later"
                break
            before = llm.model_calls()
            try:
                if recheck_url:
                    outcome = check_url(entry.name, recheck_url, {}, today)
                elif entry.url:
                    outcome = check_url(entry.name, entry.url, registry, today)
                else:
                    outcome = check_by_search(entry.name, registry, today)
            except stopping.Cancelled:
                report.stopped = "stopped by the user: the organisation in progress is done again on the next run"
                break
            report.searches += outcome.searches
            report.pages += outcome.pages
            if llm.local_answered(before):
                report.stopped = ("Gemini can no longer answer (the local model answered in its place, its judgement "
                                  "is not used): run the import again later")
                break
            if outcome.status == "stop":
                report.stopped = f"{entry.name}: {outcome.reason}; run the import again later"
                break
            done += 1
            if outcome.status == "retry":
                report.retry.append(Result(name=entry.name, url=entry.url, status="retry", reason=outcome.reason))
                log(f"[{number}/{len(work)}] {entry.name}: later ({outcome.reason})")
                continue
            if recheck_url:
                result = save(entry, outcome, "rechecked")
                report.rechecked.append(result)
                log(f"[{number}/{len(work)}] {entry.name}: rechecked, {outcome.status.upper()} ({outcome.reason})")
                continue
            if outcome.status == "ok":
                outcome = _write(outcome)
                if outcome.status == "ok":
                    report.written.append(outcome.key)
                    registry = load_registry()
            save(entry, outcome)
            log(f"[{number}/{len(work)}] {entry.name}: {outcome.status.upper()} "
                + (outcome.url if outcome.status == "ok" else f"({outcome.reason})"))
    results = [Result(**state["done"][e.key]) for e in entries if e.key in state["done"]
               and state["done"][e.key].get("url", "") == e.url]
    report.counts = {status: sum(r.status == status for r in results) for status in STATUSES}
    report.to_check = [r for r in results if r.status == "to_check"]
    report.left = sum(entry.key not in state["rechecked" if url else "done"] for entry, url in work)
    return report


def estimate_lines(planned: Planned, cost: Estimate) -> list[str]:
    """What --dry-run says: what each organisation would go through, and the cost, without any call."""
    left = "unknown" if cost.gemini_left_today is None else str(cost.gemini_left_today)
    return [f"{len(planned.listed)} already in the registry (skipped), {len(planned.done)} done by an earlier run, "
            f"{len(planned.close)} close to a name of the registry (to check, no cost)",
            f"{len(planned.by_url)} with a URL"
            + (f" ({len(planned.rejudged)} to check judged again under the new rules)" if planned.rejudged else "")
            + (f", {len(planned.recheck)} rechecked" if planned.recheck else "")
            + f": {cost.pages} pages to judge ({cost.pages} to {2 * cost.pages} Gemini calls: a link to the list "
              f"is followed once)",
            f"{len(planned.by_search)} to find by web search: at most {cost.searches_max} Serper requests"
            + (f"; {len(planned.without_search)} without URL left aside (--search to include them)"
               if planned.without_search else ""),
            f"Gemini calls: {cost.gemini_min} to {cost.gemini_max}; left today on the public chain: {left}"]


def report_lines(report: ImportReport) -> list[str]:
    """The final report: counts by status, what is to check, why the run stopped."""
    counts = ", ".join(f"{status.upper()} {report.counts.get(status, 0)}" for status in STATUSES)
    lines = [f"Results: {counts}",
             f"This run: {len(report.written)} written, {report.pages} pages judged, {report.searches} Serper requests",
             f"Skipped (in the registry): {report.skipped}; left for a later run: {report.left}"
             + (f"; without URL, not searched: {report.without_search}" if report.without_search else "")]
    if report.stopped:
        lines.append(f"Stopped: {report.stopped}")
    for result in report.retry:
        lines.append(f"  later: {result.name} ({result.reason})")
    if report.to_check:
        lines.append(f"To check ({len(report.to_check)}):")
        lines += [f"  {r.name}{f' | {r.url}' if r.url else ''}: {r.reason}" for r in report.to_check]
    if report.rechecked:
        lines.append(f"Rechecked ({len(report.rechecked)}), the registry unchanged:")
        lines += [f"  {r.name}: {r.status.upper()} {r.found} ({r.reason})" for r in report.rechecked]
    return lines
