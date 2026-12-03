"""Step 3 of adding a company (registry/add_company.py): find and verify the job list of the company
chosen at step 2, then prepare what the registry gets; written only after the user's final OK.

Find, within a budget fixed in code:
1. its website first, no Serper: the home page, then the links the LLM page judge proposes towards the
   job list (registry/verify.py: robots.txt before every page, blocked domains stay blocked, pages only
   opened and links followed, never a form), at most 1 + MAX_HOPS pages;
2. else one web search (one Serper request, no confirmation: asking to add a company is the agreement):
   the group's job list when the company has a parent group ("Nestlé careers jobs Switzerland"), else
   its own ("<name> careers jobs Switzerland"); at most MAX_SEARCH_CANDIDATES candidates on the domain
   of the company or of its group, or on a known recruiting platform, each verified the same way.
A domain that failed (bot protection, unreachable, robots.txt...) is never tried again in the same
search: it is skipped, and named once with its cause.
The judge is given "<company> (part of <group>)": the job list of the group counts as its own. A list
of the group (its URL holds a word of the group's name, not of the company's) makes the group the
registry entry: its name is the key, the typed name and the brand become aliases.
"""
import re
from collections.abc import Callable
from datetime import date
from typing import Literal

from pydantic import BaseModel

from job_watch.registry import verify as registry_verify
from job_watch.registry.identify import Proposal, domain, not_a_company_site, same_site, significant_words
from job_watch.registry.lookup import find_company
from job_watch.text import fold
from job_watch.registry.store import detect_platform, load_registry, save_registry
from job_watch.web import search

MAX_SEARCH_CANDIDATES = 3
SEARCH_SUFFIX = "careers jobs Switzerland"
RESOLVED_BY = "add company (app)"


class CareersPage(BaseModel):
    url: str | None = None                  # the verified job list
    owner: Literal["company", "group"] = "company"
    reason: str = ""                        # why it was accepted, or why nothing was found
    failures: list[str] = []                # one line per site tried that failed: "nespresso.com: <cause>"
    trail: list[dict] = []                  # pages judged (as registry "verified" trails)
    serper_requests: int = 0
    pages: int = 0                          # pages opened


def judge_label(proposal: Proposal) -> str:
    return f"{proposal.name} (part of {proposal.parent_group})" if proposal.parent_group else proposal.name


def owner_of(url: str, proposal: Proposal) -> Literal["company", "group"]:
    """The group's list when its URL holds a word of the group's name and none of the company's (or is not
    on the company's website); else the company's."""
    if not proposal.parent_group or (proposal.website and same_site(domain(url), proposal.website)):
        return "company"
    text = re.sub(r"[^a-z0-9]+", " ", fold(url, spaces=True))
    mine = any(word in text for word in significant_words(proposal.name))
    group = any(word in text for word in significant_words(proposal.parent_group))
    return "group" if group and not mine else "company"


def search_candidates(results: list[dict], proposal: Proposal) -> list[str]:
    """At most MAX_SEARCH_CANDIDATES links: on the company's or the group's domain, or on a known
    recruiting platform; never a site of NOT_COMPANY_SITES; the most job-like first."""
    words = significant_words(proposal.name) + significant_words(proposal.parent_group)
    kept = []
    for result in sorted(results, key=lambda r: registry_verify.score({"title": r.get("title", ""), "url": r["link"]}),
                         reverse=True):
        site = domain(result["link"])
        if not site or not_a_company_site(site) or result["link"] in kept:
            continue
        own = (proposal.website and same_site(site, proposal.website)) or any(w in site for w in words)
        if own or detect_platform(result["link"]):
            kept.append(result["link"])
    return kept[:MAX_SEARCH_CANDIDATES]


def find_careers_page(proposal: Proposal, on_stage: Callable[[str], None] | None = None) -> CareersPage:
    """The verified job list of the company (or of its group), within the budget of the module docstring."""
    stage = on_stage or (lambda text: None)
    found = CareersPage()
    label, failed = judge_label(proposal), {}      # failed: domain -> its cause, named once

    def check(url: str) -> bool:
        if any(same_site(domain(url), site) for site in failed):
            return False                            # failed already in this search: never tried again
        stage(f"checking {domain(url) or url}…")
        outcome, list_url, trail = registry_verify.verify(label, url)
        found.trail += trail
        found.pages += sum(step.get("page_type") not in ("not fetched",) for step in trail)
        if outcome == "ok" and list_url:
            found.url, found.owner = list_url, owner_of(list_url, proposal)
            found.reason = trail[-1].get("reason", "")
            return True
        last = trail[-1] if trail else {"url": url, "reason": outcome}
        failed.setdefault(domain(last.get("url") or url) or domain(url), last.get("reason") or outcome)
        return False

    def give_up(*extra: str) -> CareersPage:
        found.failures = [f"{site}: {cause}" for site, cause in failed.items()] + list(extra)
        found.reason = "; ".join(found.failures)
        return found

    if proposal.website and check(f"https://{proposal.website}/"):
        return found
    owner = proposal.parent_group or proposal.name          # the group's job list when it has a group
    stage("searching the web…")
    found.serper_requests = 1
    try:
        results = search.web_search(f"{owner} {SEARCH_SUFFIX}", 8)
    except Exception as error:
        return give_up(f"web search: failed ({type(error).__name__})")
    candidates = search_candidates(results, proposal)
    for url in candidates:
        if check(url):
            return found
    return give_up(*([] if candidates else [f"web search: no result on the site of {owner} or a recruiting platform"]))


class Plan(BaseModel):
    """What the registry would get, shown in the final question and written only after the user's OK."""
    key: str                                # the registry name (the company, or its group)
    aliases: list[str]
    existing: str | None = None             # already in the registry under this name: only aliases to add
    entry: dict | None = None               # the new entry (None when existing)


def plan(typed_name: str, context: str, proposal: Proposal, page: CareersPage, registry: dict,
         today: date | None = None) -> Plan:
    key = proposal.parent_group if page.owner == "group" else proposal.name
    names = [proposal.name, typed_name] if page.owner == "group" else [typed_name]   # the brand as written first
    aliases = []
    for name in names:
        if fold(name, spaces=True) != fold(key, spaces=True) and fold(name, spaces=True) not in [fold(a, spaces=True) for a in aliases]:
            aliases.append(name)
    existing = find_company(key, registry)
    if existing is None:
        existing_name = next((n for n, e in registry.items() if e.get("jobs_url") == page.url), None)
    else:
        existing_name = existing.name
    if existing_name:
        known = [fold(existing_name, spaces=True)] + [fold(a, spaces=True) for a in registry[existing_name].get("aliases") or []]
        brand = [proposal.name] if fold(proposal.name, spaces=True) not in [fold(a, spaces=True) for a in aliases] else []
        return Plan(key=existing_name, aliases=[a for a in brand + aliases if fold(a, spaces=True) not in known],
                    existing=existing_name)
    entry = {
        "aliases": aliases,
        "status": "ok",
        "jobs_url": page.url,
        "platform": detect_platform(page.url),
        "candidates": [],
        "blocked_results": 0,
        "resolved_by": RESOLVED_BY,
        "candidates_judged": True,
        "website": proposal.website if page.owner == "company" else "",
        "parent_group": proposal.parent_group if page.owner == "company" else "",
        "verified": {"date": (today or date.today()).isoformat(), "trail": page.trail},
    }
    if page.owner == "group":
        entry["added_for"] = proposal.name
    if context:
        entry["context"] = context
    return Plan(key=key, aliases=aliases, entry=entry)


def write(planned: Plan) -> str:
    """Write the plan to the registry, read again just before (another run may have changed it).
    Return "" when written, else why nothing was written."""
    registry = load_registry()
    if planned.existing:
        entry = registry.get(planned.existing)
        if entry is None:
            return f"“{planned.existing}” is no longer in your list: nothing written."
        entry["aliases"] = list(entry.get("aliases") or []) + [a for a in planned.aliases
                                                              if a not in (entry.get("aliases") or [])]
    else:
        if find_company(planned.key, registry) is not None or planned.key in registry:
            return f"“{planned.key}” was added to your list meanwhile: nothing written."
        registry[planned.key] = planned.entry
    save_registry(registry)
    return ""
