"""Step 3 of adding a company: its job list found and verified (its site first, then one web search),
the registry entry planned, written only on request (no network, no browser, no LLM: fake verify and
search)."""

import pytest

from job_watch import config
from job_watch.registry import careers
from job_watch.registry.careers import find_careers_page, owner_of, plan, search_candidates, write
from job_watch.registry.identify import Proposal
from job_watch.registry.store import load_registry, save_registry

NESPRESSO = Proposal(name="Nespresso", description="Coffee.", website="nespresso.com", website_status="confirmed",
                     source="https://www.nespresso.com/ch/en/", parent_group="Nestlé")


def step(url, page_type="job_list", reason="a list of open positions"):
    return {"url": url, "page_type": page_type, "owner": "yes", "reason": reason}


@pytest.fixture(autouse=True)
def registry_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    save_registry({"Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs", "aliases": []}})


def fake_verify(monkeypatch, answers: dict):
    """verify(company, url) by start URL: (outcome, list url, trail); the calls made."""
    calls = []

    def verify(company, url):
        calls.append((company, url))
        return answers.get(url, ("not_found", None, [step(url, "other", "no job list here")]))
    monkeypatch.setattr(careers.registry_verify, "verify", verify)
    return calls


def test_the_list_of_the_company_or_of_its_group():
    assert owner_of("https://www.nespresso.com/ch/en/jobs", NESPRESSO) == "company"
    assert owner_of("https://jobs.nestle.com/search", NESPRESSO) == "group"
    assert owner_of("https://nestle.wd3.myworkdayjobs.com/External", NESPRESSO) == "group"       # a platform
    assert owner_of("https://nestle.wd3.myworkdayjobs.com/nespresso", NESPRESSO) == "company"   # its brand
    alone = NESPRESSO.model_copy(update={"parent_group": ""})
    assert owner_of("https://jobs.nestle.com/search", alone) == "company"


def test_search_candidates_on_its_sites_or_a_platform_never_a_job_board():
    results = [{"title": "Nespresso jobs - jobs.ch", "link": "https://www.jobs.ch/en/nespresso"},
               {"title": "Nestlé careers", "link": "https://jobs.nestle.com/search"},
               {"title": "Coffee news", "link": "https://news.example/nespresso"},
               {"title": "Jobs at Nespresso", "link": "https://nestle.wd3.myworkdayjobs.com/External"},
               {"title": "Nespresso", "link": "https://www.nespresso.com/ch/en/"},
               {"title": "Careers at Nespresso", "link": "https://www.nespresso.com/careers"}]
    found = search_candidates(results, NESPRESSO)
    assert "https://www.jobs.ch/en/nespresso" not in found and len(found) == 3
    assert found[0] in ("https://jobs.nestle.com/search", "https://nestle.wd3.myworkdayjobs.com/External",
                        "https://www.nespresso.com/careers")                    # the most job-like first


def test_its_website_first_without_any_web_search(monkeypatch):
    calls = fake_verify(monkeypatch, {"https://nespresso.com/": (
        "ok", "https://www.nespresso.com/ch/en/jobs", [step("https://nespresso.com/", "overview"),
                                                       step("https://www.nespresso.com/ch/en/jobs")])})
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: pytest.fail("no Serper request"))
    found = find_careers_page(NESPRESSO)
    assert (found.url, found.owner, found.serper_requests, found.pages) == \
        ("https://www.nespresso.com/ch/en/jobs", "company", 0, 2)
    assert calls == [("Nespresso (part of Nestlé)", "https://nespresso.com/")]       # the group counts as its own


def test_else_one_web_search_and_the_group_list(monkeypatch):
    calls = fake_verify(monkeypatch, {"https://jobs.nestle.com/search": (
        "ok", "https://jobs.nestle.com/search", [step("https://jobs.nestle.com/search")])})
    queries = []
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: queries.append(query) or [
        {"title": "Nestlé jobs", "link": "https://jobs.nestle.com/search"}])
    stages = []
    found = find_careers_page(NESPRESSO, stages.append)
    assert queries == ["Nestlé careers jobs Switzerland"] and found.serper_requests == 1        # the group's list
    assert (found.url, found.owner) == ("https://jobs.nestle.com/search", "group")
    assert [url for _, url in calls] == ["https://nespresso.com/", "https://jobs.nestle.com/search"]
    assert stages == ["checking nespresso.com…", "searching the web…", "checking jobs.nestle.com…"]


def test_robots_txt_forbids_it_nothing_found_with_the_reason(monkeypatch):
    fake_verify(monkeypatch, {"https://nespresso.com/": (
        "blocked", "https://nespresso.com/", [{"url": "https://nespresso.com/", "page_type": "not fetched",
                                                "reason": "forbidden by robots.txt"}])})
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: [])
    found = find_careers_page(NESPRESSO)
    assert found.url is None and found.pages == 0
    assert found.failures == ["nespresso.com: forbidden by robots.txt",
                              "web search: no result on the site of Nestlé or a recruiting platform"]


def test_the_page_budget(monkeypatch):
    calls = fake_verify(monkeypatch, {})
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: [
        {"title": f"Nespresso careers {i}", "link": f"https://careers.nespresso-{i}.ch/"} for i in range(6)])
    found = find_careers_page(NESPRESSO)
    assert len(calls) == 1 + careers.MAX_SEARCH_CANDIDATES and found.url is None    # each at most 1 + MAX_HOPS pages


def test_the_entry_of_the_company_written_only_on_request():
    page = careers.CareersPage(url="https://www.nespresso.com/ch/en/jobs", trail=[step("https://x")])
    planned = plan("nespreso", "coffee", NESPRESSO, page, load_registry())
    assert (planned.key, planned.aliases, planned.existing) == ("Nespresso", ["nespreso"], None)
    assert "Nespresso" not in load_registry()                                       # planned, not written
    assert write(planned) == ""
    entry = load_registry()["Nespresso"]
    assert entry | {"verified": None} == {
        "aliases": ["nespreso"], "status": "ok", "jobs_url": "https://www.nespresso.com/ch/en/jobs", "platform": None,
        "candidates": [], "blocked_results": 0, "resolved_by": "add company (app)", "candidates_judged": True,
        "website": "nespresso.com", "parent_group": "Nestlé", "context": "coffee", "verified": None}
    assert entry["verified"]["trail"] == [step("https://x")] and "Bank" in load_registry()
    assert write(planned) == "“Nespresso” was added to your list meanwhile: nothing written."   # checked just before


def test_the_group_is_the_entry_and_a_listed_group_gets_aliases_only():
    page = careers.CareersPage(url="https://jobs.nestle.com/search", owner="group")
    planned = plan("nespresso", "", NESPRESSO, page, load_registry())
    assert (planned.key, planned.aliases) == ("Nestlé", ["Nespresso"])               # the brand as written
    assert planned.entry["added_for"] == "Nespresso" and planned.entry["website"] == ""
    registry = load_registry() | {"Nestle": {"status": "ok", "jobs_url": "https://jobs.nestle.com/search", "aliases": []}}
    save_registry(registry)
    listed = plan("nespresso", "", NESPRESSO, page, load_registry())
    assert (listed.existing, listed.aliases, listed.entry) == ("Nestle", ["Nespresso"], None)   # no accent: same group
    assert write(listed) == "" and load_registry()["Nestle"]["aliases"] == ["Nespresso"]
    assert set(load_registry()) == {"Bank", "Nestle"}
    by_list = plan("Bank Two", "", Proposal(name="Bank Two", description="A bank.", website="bank.example",
                                           website_status="likely", source="https://bank.example"),
                   careers.CareersPage(url="https://bank.example/jobs"), load_registry())
    assert by_list.existing == "Bank"                                               # the same job list


def test_a_site_that_failed_is_never_tried_again_and_named_once_with_its_cause(monkeypatch):
    """The real case: nespresso.com closes the connection of the headless browser (bot protection), and
    the search finds it again; nestle.ch cannot be reached."""
    calls = fake_verify(monkeypatch, {
        "https://nespresso.com/": ("retry", None, [{"url": "https://nespresso.com/", "page_type": "not fetched",
                                   "reason": "page failed to load: connection closed by the site (bot protection?)"}]),
        "https://www.nestle.ch/jobs": ("retry", None, [{"url": "https://www.nestle.ch/jobs", "page_type": "not fetched",
                                       "reason": "robots.txt unreadable (site unreachable, network unreachable): "
                                                 "not opened, by caution"}])})
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: [
        {"title": "Nespresso careers", "link": "https://www.nespresso.com/careers"},
        {"title": "Jobs at Nestlé Switzerland", "link": "https://www.nestle.ch/jobs"},
        {"title": "Nespresso jobs", "link": "https://nespresso.com/ch/jobs"}])
    found = find_careers_page(NESPRESSO)
    assert [url for _, url in calls] == ["https://nespresso.com/", "https://www.nestle.ch/jobs"]   # once each
    assert found.url is None and found.failures == [
        "nespresso.com: page failed to load: connection closed by the site (bot protection?)",
        "nestle.ch: robots.txt unreadable (site unreachable, network unreachable): not opened, by caution"]


def test_without_a_group_the_search_is_for_the_company_itself(monkeypatch):
    fake_verify(monkeypatch, {})
    queries = []
    monkeypatch.setattr(careers.search, "web_search", lambda query, n: queries.append(query) or [])
    find_careers_page(NESPRESSO.model_copy(update={"parent_group": "", "website": ""}))
    assert queries == ["Nespresso careers jobs Switzerland"]
