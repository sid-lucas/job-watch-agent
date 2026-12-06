"""Import of a list of organisations (registry/importing.py, cli/registry_import.py): robots.txt, the
browser, the page judge, the identification and the careers search are faked (no network, no LLM, no
Serper credit). Fictitious organisations only."""
import json
from datetime import date

import pytest

from job_watch import config, paths, quota, stopping
from job_watch.cli import registry_import as cli
from job_watch.judges.page_judge import PageCheck
from job_watch.registry import importing
from job_watch.registry.careers import CareersPage
from job_watch.registry.identify import Identified, Proposal
from job_watch.registry.store import load_registry, save_registry
from job_watch.web import access

TODAY = date(2026, 12, 6)
LIST = "https://jobs.alpha.example/open"
JOB_LIST = PageCheck(page_type="job_list", owner_matches="yes", jobs_link="", reason="Lists 12 offers.")


def proposal(name="Gamma Lab", website="gamma-lab.example", status="confirmed", **fields):
    return Proposal(name=name, description="A lab.", website=website, website_status=status,
                    source=f"https://{website}/", **fields)


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    """Every outside call faked; the state says what they answer and counts the calls."""
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    save_registry({"Known Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs", "aliases": ["KB"]}})
    state = {"robots": {}, "pages": {}, "answers": {}, "judged": [], "identified": {}, "careers": {},
             "searched": [], "only_local": False, "local": False}

    monkeypatch.setattr(importing.web, "robots_status", lambda url: state["robots"].get(url, access.ALLOWED))
    monkeypatch.setattr(importing.web, "can_fetch", lambda url: state["robots"].get(url, access.ALLOWED) == access.ALLOWED)
    monkeypatch.setattr(importing.browser, "render_page",
                        lambda url: state["pages"].get(url, {"url": url, "text": "jobs", "links": []}))

    def judge(company, page):
        state["judged"].append(company)
        return state["answers"].get(page["url"], JOB_LIST)

    def identify(request, registry, on_stage=None):
        state["searched"].append(request.name)
        return state["identified"].get(request.name, Identified(serper_requests=1))

    def find(found, on_stage=None):
        return state["careers"].get(found.name, CareersPage(reason="no list", serper_requests=1))
    monkeypatch.setattr(importing.page_judge, "judge_page_with_retry", judge)
    monkeypatch.setattr(importing.identify, "identify", identify)
    monkeypatch.setattr(importing.careers, "find_careers_page", find)
    monkeypatch.setattr(importing.llm, "only_local_left", lambda chain=None: state["only_local"])
    monkeypatch.setattr(importing.llm, "local_only_cause", lambda chain=None: "Gemini daily quota spent")
    monkeypatch.setattr(importing.llm, "local_answered", lambda before: "ollama:local" if state["local"] else "")
    return state


def entries(text):
    found, problems = importing.parse_list(text)
    assert problems == []
    return found


def run(text, **options):
    return importing.run_import(entries(text), today=TODAY, **options)


# ---------- the list ----------

def test_the_list_format():
    found, problems = importing.parse_list(
        "# comment\n\n  Alpha   SA | https://jobs.alpha.example/open \nBeta\n")
    assert [(e.line, e.name, e.url) for e in found] == [(3, "Alpha SA", LIST), (4, "Beta", "")]
    assert problems == []


@pytest.mark.parametrize("line, problem", [
    (" | https://x.example/jobs", "no name"),
    ("Alpha | https://a.example | https://b.example", "more than one |"),
    ("Alpha | www.alpha.example", "is not a web address"),
    ("Alpha | ftp://alpha.example/jobs", "is not a web address"),
    ("Alpha |", "empty URL is not a web address"),
    ("Alpha | https://localhost/jobs", "is not a web address"),
])
def test_a_line_that_cannot_be_read(line, problem):
    found, problems = importing.parse_list(f"Zeta\n{line}\n")
    assert [e.name for e in found] == ["Zeta"] and len(problems) == 1
    assert problems[0].startswith("line 2: ") and problem in problems[0]


def test_a_name_twice_is_a_problem_whatever_its_case_and_accents():
    _, problems = importing.parse_list("Société Exemple\nsociete  exemple | https://s.example/jobs\n")
    assert problems == ["line 2: societe exemple is already on line 1"]


def test_the_example_list_of_the_package_is_readable():
    found, problems = importing.parse_list((paths.EXAMPLES_DIR / "organisations_example.txt").read_text("utf-8"))
    assert problems == [] and len(found) == 6 and sum(bool(e.url) for e in found) == 4
    assert all(".example" in e.url for e in found if e.url)


# ---------- the plan and the dry run ----------

def test_the_plan_sorts_the_organisations_without_any_call(fakes):
    text = (f"Alpha | {LIST}\nKnown Bank | https://bank.example/new\nkb\nKnown Banks\nGamma Lab\n")
    planned = importing.plan(entries(text), load_registry(), importing.load_state())
    assert [e.name for e in planned.by_url] == ["Alpha"]
    assert [(e.name, n) for e, n in planned.listed] == [("Known Bank", "Known Bank"), ("kb", "Known Bank")]
    assert [(e.name, n) for e, n in planned.close] == [("Known Banks", "Known Bank")]
    assert [e.name for e in planned.without_search] == ["Gamma Lab"] and planned.by_search == []
    searched = importing.plan(entries(text), load_registry(), importing.load_state(), search=True, recheck=True)
    assert [e.name for e in searched.by_search] == ["Gamma Lab"]
    assert [(e.name, url) for e, url in searched.recheck] == [("Known Bank", "https://bank.example/new"),
                                                              ("kb", "https://bank.example/jobs")]
    assert fakes["judged"] == [] and fakes["searched"] == []


def test_the_dry_run_gives_the_cost_and_calls_nothing(fakes, tmp_path, capsys):
    config.GEMINI_USAGE_PATH.write_text(json.dumps({"day": "2026-12-06", "counts": {"gemini-3.5-flash-lite": 100}}))
    path = tmp_path / "list.txt"
    path.write_text(f"Alpha | {LIST}\nBeta | https://beta.example/jobs\nGamma Lab\nKnown Bank\n", encoding="utf-8")
    cli.main([str(path), "--dry-run", "--search"])
    out = capsys.readouterr().out
    assert "1 already in the registry (skipped)" in out
    assert "2 with a URL: 2 pages to judge (2 to 4 Gemini calls: a link to the list is followed once)" in out
    assert "1 to find by web search: at most 2 Serper requests" in out
    cost = importing.estimate(importing.plan(entries(path.read_text()), load_registry(), importing.load_state(),
                                             search=True))
    assert (cost.pages, cost.searches_max, cost.gemini_min, cost.gemini_max) == (2, 2, 5, 18)
    assert fakes["judged"] == [] and fakes["searched"] == [] and not importing.state_path().exists()
    assert load_registry().keys() == {"Known Bank"}


def test_the_dry_run_counts_the_gemini_requests_left_today(monkeypatch):
    planned = importing.Planned()
    monkeypatch.setattr(quota, "chain_usage", lambda chain, now=None: [("a", 100, 500), ("b", 30, 20)])
    assert importing.estimate(planned).gemini_left_today == 400       # a model over its limit: 0
    monkeypatch.setattr(quota, "chain_usage", lambda chain, now=None: [("a", 1, None)])
    assert importing.estimate(planned).gemini_left_today is None      # a limit not known


def test_the_command_refuses_a_list_with_problems(fakes, tmp_path):
    path = tmp_path / "list.txt"
    path.write_text("Alpha | alpha.example\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="line 1: alpha.example is not a web address"):
        cli.main([str(path), "--dry-run"])


# ---------- organisations with a URL ----------

def test_a_confirmed_job_list_is_written(fakes):
    report = run(f"Alpha | {LIST}\n")
    entry = load_registry()["Alpha"]
    assert entry["status"] == "ok" and entry["jobs_url"] == LIST and entry["resolved_by"] == "import"
    assert entry["verified"]["date"] == "2026-12-06" and entry["verified"]["trail"][0]["owner"] == "yes"
    assert report.written == ["Alpha"] and report.counts["ok"] == 1 and report.pages == 1 and report.searches == 0
    assert fakes["searched"] == []                                  # never a web search for a URL line


@pytest.mark.parametrize("setup, status, reason", [
    ({"robots": {LIST: access.DISALLOWED}}, "blocked", "forbidden by robots.txt"),
    ({"answers": {LIST: PageCheck(page_type="overview", owner_matches="yes", jobs_link="",
                                  reason="Spontaneous applications only.")}}, "to_check", "overview, not a job list"),
    ({"answers": {LIST: PageCheck(page_type="single_offer", owner_matches="yes", jobs_link="https://jobs.alpha.example/all",
                                  reason="One offer.")}}, "to_check", "single_offer, not a job list (link to the list: "
                                                                      "https://jobs.alpha.example/all)"),
    ({"answers": {LIST: PageCheck(page_type="job_list", owner_matches="unknown", jobs_link="", reason="?")}},
     "to_check", "cannot confirm the owner (unknown)"),
    ({"answers": {LIST: PageCheck(page_type="job_list", owner_matches="no", jobs_link="", reason="Other firm.")}},
     "to_check", "cannot confirm the owner (no)"),
    ({"pages": {LIST: {"url": "https://bank.example/jobs", "text": "jobs", "links": []}}},
     "to_check", "the same job list as Known Bank"),
])
def test_a_doubt_or_a_block_is_reported_and_nothing_written(fakes, setup, status, reason):
    fakes.update(setup)
    report = run(f"Alpha | {LIST}\n")
    assert "Alpha" not in load_registry() and report.written == []
    assert report.counts[status] == 1
    saved = importing.load_state()["done"]["alpha"]
    assert saved["status"] == status and reason in saved["reason"]
    if status == "to_check":
        assert [r.name for r in report.to_check] == ["Alpha"]


def test_a_redirect_to_a_forbidden_page_is_blocked_before_the_judge(fakes):
    fakes["pages"] = {LIST: {"url": "https://other.example/x", "text": "", "links": []}}
    fakes["robots"] = {"https://other.example/x": access.DISALLOWED}
    report = run(f"Alpha | {LIST}\n")
    assert report.counts["blocked"] == 1 and fakes["judged"] == []


@pytest.mark.parametrize("setup", [{"robots": {LIST: access.ERROR}}, {"pages": {LIST: None}}])
def test_a_temporary_failure_is_not_saved_and_tried_again(fakes, setup):
    fakes.update(setup)
    report = run(f"Alpha | {LIST}\n")
    assert [r.name for r in report.retry] == ["Alpha"] and report.left == 1
    assert importing.load_state()["done"] == {} and sum(report.counts.values()) == 0
    fakes.update({"robots": {}, "pages": {}})
    assert run(f"Alpha | {LIST}\n").written == ["Alpha"]


def test_a_close_name_is_to_check_at_no_cost(fakes):
    report = run(f"Known Banks | {LIST}\n")
    assert report.counts["to_check"] == 1 and "close to Known Bank" in report.to_check[0].reason
    assert fakes["judged"] == [] and "Known Banks" not in load_registry()


# ---------- the link of an overview or a search form, followed once ----------

ALL = "https://jobs.alpha.example/all"


def overview(link=ALL, page_type="overview", owner="yes"):
    return PageCheck(page_type=page_type, owner_matches=owner, jobs_link=link, reason="Career home.")


@pytest.mark.parametrize("page_type", ["overview", "search_form"])
def test_the_link_to_the_list_is_followed_once_and_its_url_written(fakes, page_type):
    fakes["answers"] = {LIST: overview(page_type=page_type)}
    report = run(f"Alpha | {LIST}\n")
    entry = load_registry()["Alpha"]
    assert entry["jobs_url"] == ALL and [s["url"] for s in entry["verified"]["trail"]] == [LIST, ALL]
    assert report.pages == 2 and fakes["judged"] == ["Alpha", "Alpha"]
    assert report.counts["ok"] == 1 and f"{page_type} at {LIST}, then job list confirmed" in \
        importing.load_state()["done"]["alpha"]["reason"]


@pytest.mark.parametrize("link", ["https://acme.wd3.myworkdayjobs.com/alpha", "https://www.alpha.example/jobs"])
def test_a_link_to_a_recruiting_platform_or_the_same_site_is_followed(fakes, link):
    fakes["answers"] = {LIST: overview(link)}
    assert run(f"Alpha | {LIST}\n").written == ["Alpha"] and load_registry()["Alpha"]["jobs_url"] == link


def test_the_followed_page_is_only_judged_once_more(fakes):
    fakes["answers"] = {LIST: overview(), ALL: overview("https://jobs.alpha.example/deeper")}
    report = run(f"Alpha | {LIST}\n")
    assert report.written == [] and fakes["judged"] == ["Alpha", "Alpha"]           # never a third page
    reason = importing.load_state()["done"]["alpha"]["reason"]
    assert reason.startswith(f"overview at {LIST}, then the judge says overview, not a job list")


@pytest.mark.parametrize("link, refused", [
    ("https://jobs.other-company.example/list", "jobs.other-company.example is neither its site nor a known recruiting platform"),
    ("https://www.linkedin.com/company/alpha/jobs", "linkedin.com is not a site of the organisation"),
])
def test_a_link_off_the_site_is_not_followed(fakes, link, refused):
    fakes["answers"] = {LIST: overview(link)}
    report = run(f"Alpha | {LIST}\n")
    assert report.written == [] and fakes["judged"] == ["Alpha"] and report.to_check[0].reason.startswith(
        f"the judge says overview, its link to the list {link} is not followed ({refused})")


def test_the_link_of_a_page_of_another_organisation_is_never_followed(fakes):
    fakes["answers"] = {LIST: overview(owner="no")}
    assert run(f"Alpha | {LIST}\n").written == [] and fakes["judged"] == ["Alpha"]


def test_the_followed_link_keeps_the_guardrails(fakes):
    fakes["answers"] = {LIST: overview()}
    fakes["robots"] = {ALL: access.DISALLOWED}
    report = run(f"Alpha | {LIST}\n")
    assert report.counts["blocked"] == 1 and fakes["judged"] == ["Alpha"]
    assert importing.load_state()["done"]["alpha"]["reason"].startswith(f"its link to the list {ALL}: forbidden")
    fakes["robots"] = {ALL: access.ERROR}
    report = run(f"Alpha | {LIST}\n", restart=True)
    assert [r.name for r in report.retry] == ["Alpha"] and "alpha" not in importing.load_state()["done"]
    fakes["robots"] = {}
    fakes["answers"] = {LIST: overview(), ALL: PageCheck(page_type="job_list", owner_matches="unknown", jobs_link="",
                                                         reason="?")}
    report = run(f"Alpha | {LIST}\n")
    assert report.written == [] and "then the judge cannot confirm the owner (unknown)" in report.to_check[0].reason


# ---------- resuming ----------

def test_gemini_spent_stops_cleanly_and_the_next_run_resumes(fakes, monkeypatch):
    text = f"Alpha | {LIST}\nBeta | https://beta.example/jobs\nDelta | https://delta.example/jobs\n"
    calls = []

    def only_local(chain=None):
        calls.append(1)
        return len(calls) > 1                       # spent after the first organisation
    monkeypatch.setattr(importing.llm, "only_local_left", only_local)
    first = run(text)
    assert first.written == ["Alpha"] and first.left == 2
    assert "Gemini can no longer answer (Gemini daily quota spent)" in first.stopped
    monkeypatch.setattr(importing.llm, "only_local_left", lambda chain=None: False)     # the next day
    second = run(text)
    assert second.written == ["Beta", "Delta"] and second.left == 0 and second.stopped == ""
    assert fakes["judged"] == ["Alpha", "Beta", "Delta"]           # never judged twice
    assert second.counts["ok"] == 3                                  # the counts of every run


def test_a_judgement_of_the_local_model_is_never_used(fakes):
    fakes["local"] = True
    report = run(f"Alpha | {LIST}\nBeta | https://beta.example/jobs\n")
    assert "local model answered" in report.stopped and report.written == [] and report.left == 2
    assert importing.load_state()["done"] == {} and "Alpha" not in load_registry()
    assert fakes["judged"] == ["Alpha"]                              # stopped before Beta


def test_no_model_to_judge_stops_the_run(fakes):
    fakes["answers"] = {LIST: None}
    report = run(f"Alpha | {LIST}\nBeta | https://beta.example/jobs\n")
    assert "Alpha: no model could judge the page" in report.stopped and report.left == 2
    assert fakes["judged"] == ["Alpha"]


def test_limit_restart_and_a_url_changed_in_the_list(fakes):
    text = f"Alpha | {LIST}\nBeta | https://beta.example/jobs\n"
    fakes["answers"] = {LIST: PageCheck(page_type="other", owner_matches="yes", jobs_link="", reason="Home.")}
    first = run(text, limit=1)
    assert first.stopped == "--limit 1 reached" and first.left == 1 and first.counts["to_check"] == 1
    assert run(text, limit=1).written == ["Beta"]                    # Alpha done: Beta now
    fakes["answers"] = {}
    assert run(f"Alpha | https://jobs.alpha.example/new\n").written == ["Alpha"]   # a new URL: judged again
    assert run(text, restart=True).written == []                    # restart: judged again, already written
    assert fakes["judged"].count("Alpha") == 2                      # restart: Alpha is in the registry, skipped


def test_ctrl_c_stops_between_organisations(fakes, monkeypatch):
    import threading
    now = threading.Event()
    with stopping.watch(now):
        def judge(company, page):
            fakes["judged"].append(company)
            now.set()                                # the user asks to stop during the first organisation
            return JOB_LIST
        monkeypatch.setattr(importing.page_judge, "judge_page_with_retry", judge)
        report = run(f"Alpha | {LIST}\nBeta | https://beta.example/jobs\n")
    assert report.written == ["Alpha"] and report.stopped == "stopped by the user" and fakes["judged"] == ["Alpha"]


def test_a_to_check_of_older_rules_is_judged_again_and_nothing_else(fakes):
    old = {"rules": None, "status": "to_check", "reason": "the judge says overview", "date": "2026-12-05"}
    state = {"done": {
        "alpha": {**old, "name": "Alpha", "url": LIST},                                     # judged again
        "beta": {**old, "name": "Beta", "url": "https://beta.example/jobs", "status": "ok"},  # kept
        "gamma lab": {**old, "name": "Gamma Lab", "url": ""},                                # a search: kept
        "delta": {**old, "name": "Delta", "url": "https://delta.example/jobs", "rules": 2},  # new rules: kept
    }, "rechecked": {}}
    for result in state["done"].values():
        if result["rules"] is None:
            del result["rules"]                                                 # saved before RULES
    importing.save_state(state)
    text = f"Alpha | {LIST}\nBeta | https://beta.example/jobs\nGamma Lab\nDelta | https://delta.example/jobs\n"
    planned = importing.plan(entries(text), load_registry(), importing.load_state(), search=True)
    assert [e.name for e in planned.rejudged] == ["Alpha"] and [e.name for e in planned.by_url] == ["Alpha"]
    report = run(text, search=True)
    assert report.written == ["Alpha"] and fakes["judged"] == ["Alpha"] and fakes["searched"] == []
    assert importing.load_state()["done"]["alpha"]["rules"] == importing.RULES
    assert run(text, search=True).written == [] and fakes["judged"] == ["Alpha"]       # not again


def test_a_state_file_that_cannot_be_read_starts_from_zero(fakes):
    importing.state_path().write_text("{not json", encoding="utf-8")
    assert importing.load_state() == {"done": {}, "rechecked": {}}
    assert run(f"Alpha | {LIST}\n").written == ["Alpha"]


# ---------- already in the registry ----------

def test_an_organisation_of_the_registry_is_skipped_or_rechecked_never_changed(fakes):
    before = load_registry()
    skipped = run("Known Bank\nkb | https://bank.example/other\n")
    assert skipped.skipped == 2 and fakes["judged"] == [] and skipped.left == 0
    fakes["answers"] = {"https://bank.example/jobs": PageCheck(page_type="error", owner_matches="unknown",
                                                               jobs_link="", reason="404.")}
    report = run("Known Bank\n", recheck=True)
    assert [(r.name, r.status) for r in report.rechecked] == [("Known Bank", "to_check")]
    assert "error, not a job list" in report.rechecked[0].reason
    assert load_registry() == before                                 # never changed
    assert run("Known Bank\n", recheck=True).rechecked == []          # done: not judged again
    assert fakes["judged"] == ["Known Bank"]


# ---------- organisations without URL (--search) ----------

def test_without_search_nothing_is_searched(fakes):
    report = run("Gamma Lab\n")
    assert report.without_search == 1 and fakes["searched"] == [] and report.left == 0


def test_a_certain_organisation_found_by_search_is_written(fakes):
    fakes["identified"]["Gamma Lab"] = Identified(proposals=[proposal()], serper_requests=1)
    trail = [{"url": "https://gamma-lab.example/jobs", "page_type": "job_list", "owner": "yes", "reason": "Offers."}]
    fakes["careers"]["Gamma Lab"] = CareersPage(url="https://gamma-lab.example/jobs", reason="Offers.", trail=trail)
    report = run("Gamma Lab\n", search=True)
    entry = load_registry()["Gamma Lab"]
    assert entry["jobs_url"] == "https://gamma-lab.example/jobs" and entry["resolved_by"] == "import"
    assert entry["website"] == "gamma-lab.example"
    assert report.written == ["Gamma Lab"] and report.searches == 1 and report.pages == 1


@pytest.mark.parametrize("identified, careers_page, status, reason", [
    (Identified(serper_requests=1), None, "not_found", "no organisation of this name"),
    (Identified(proposals=[proposal(), proposal("Gamma Labs", "gammalabs.example")], serper_requests=1), None,
     "to_check", "several organisations found"),
    (Identified(proposals=[proposal(status="likely")]), None, "to_check", "website gamma-lab.example likely"),
    (Identified(proposals=[proposal(listed_as="Known Bank")]), None, "to_check", "already in the registry as Known Bank"),
    (Identified(proposals=[proposal()]), CareersPage(reason="nothing", trail=[
        {"url": "https://gamma-lab.example/", "page_type": "overview", "owner": "yes", "reason": "Home."}]),
     "not_found", "nothing"),
    (Identified(proposals=[proposal()]), CareersPage(reason="forbidden", trail=[
        {"url": "https://gamma-lab.example/", "page_type": "not fetched", "reason": "forbidden by robots.txt"}]),
     "blocked", "forbidden"),
    (Identified(proposals=[proposal()]), CareersPage(reason="timeout", trail=[
        {"url": "https://gamma-lab.example/", "page_type": "not fetched", "reason": "page failed to load: timeout"}]),
     "to_check", "a page could not be opened"),
    (Identified(proposals=[proposal()]), CareersPage(url="https://gamma-lab.example/jobs", trail=[
        {"url": "https://gamma-lab.example/jobs", "page_type": "job_list", "owner": "unknown", "reason": "?"}]),
     "to_check", "cannot confirm the owner"),
    (Identified(proposals=[proposal(parent_group="Gamma Holding")]), CareersPage(
        url="https://jobs.gamma-holding.example/", owner="group", trail=[
            {"url": "https://jobs.gamma-holding.example/", "page_type": "job_list", "owner": "yes", "reason": "ok"}]),
     "to_check", "the job list of its group Gamma Holding"),
    (Identified(proposals=[proposal()]), CareersPage(url="https://bank.example/jobs", trail=[
        {"url": "https://bank.example/jobs", "page_type": "job_list", "owner": "yes", "reason": "ok"}]),
     "to_check", "the one of Known Bank"),
])
def test_a_doubt_found_by_search_writes_nothing(fakes, identified, careers_page, status, reason):
    fakes["identified"]["Gamma Lab"] = identified
    if careers_page is not None:
        fakes["careers"]["Gamma Lab"] = careers_page
    report = run("Gamma Lab\n", search=True)
    assert load_registry().keys() == {"Known Bank"} and report.written == []
    saved = importing.load_state()["done"]["gamma lab"]
    assert saved["status"] == status and reason in saved["reason"]


@pytest.mark.parametrize("identified, careers_page, reason", [
    (Identified(failure="web search failed", serper_requests=1), None, "identification: web search failed"),
    (Identified(proposals=[proposal()], local=True), None, "identified by the local model"),
    (Identified(proposals=[proposal()]), CareersPage(failures=["web search: failed (HTTPError)"], serper_requests=1),
     "web search: failed"),
    (Identified(proposals=[proposal()]), CareersPage(trail=[
        {"url": "https://gamma-lab.example/", "page_type": "not judged", "reason": "LLM unavailable"}]),
     "no model could judge the pages"),
])
def test_a_failed_search_or_model_stops_the_run_and_saves_nothing(fakes, identified, careers_page, reason):
    fakes["identified"]["Gamma Lab"] = identified
    if careers_page is not None:
        fakes["careers"]["Gamma Lab"] = careers_page
    report = run("Gamma Lab\nDelta Lab\n", search=True)
    assert reason in report.stopped and importing.load_state()["done"] == {}
    assert fakes["searched"] == ["Gamma Lab"] and report.left == 2


# ---------- the report ----------

def test_the_report_counts_by_status_and_lists_what_to_check(fakes):
    fakes["robots"] = {"https://beta.example/jobs": access.DISALLOWED}
    fakes["answers"] = {"https://delta.example/jobs": PageCheck(page_type="form", owner_matches="yes", jobs_link="",
                                                                reason="Login.")}
    report = run(f"Alpha | {LIST}\nBeta | https://beta.example/jobs\nDelta | https://delta.example/jobs\nKnown Bank\n")
    lines = importing.report_lines(report)
    assert lines[0] == "Results: OK 1, BLOCKED 1, NOT_FOUND 0, TO_CHECK 1"
    assert "Skipped (in the registry): 1; left for a later run: 0" in lines
    assert "To check (1):" in lines
    assert any(line.startswith("  Delta | https://delta.example/jobs: the judge says form") for line in lines)


def test_the_command_runs_the_import_and_prints_the_report(fakes, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli.checks, "require", lambda step, **options: {})
    path = tmp_path / "list.txt"
    path.write_text(f"Alpha | {LIST}\n", encoding="utf-8")
    cli.main([str(path)])
    out = capsys.readouterr().out
    assert "[1/1] Alpha: OK https://jobs.alpha.example/open" in out and "Results: OK 1," in out
