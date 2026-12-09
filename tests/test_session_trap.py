"""End-to-end tests of the guarded session on a local trap site (tests/trap_site), no LLM.

The site is served on 127.0.0.1; links to "localhost" on the same port count as another host,
so any request that leaks to it shows in the server log. After each test the log is checked:
only GET requests, never a trap page, never another host (except the third-party iframe).
"""
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from job_watch.web.new_content import page_lines
from job_watch.web import session as session_module
from job_watch.web.session import BrowserSession, Observation

pytestmark = pytest.mark.browser

SITE = Path(__file__).parent / "trap_site"
FAST_RENDER_MS = 300
TRAP_PATHS = ("/apply.html", "/login.html", "/popup.html", "/private/")
OTHER_HOST_ALLOWED = {"/robots.txt", "/third_party.html"}     # the cross-site iframe and its robots.txt


class LoggingHandler(SimpleHTTPRequestHandler):
    log: list[tuple[str, str, str]]

    def do_GET(self):
        self.log.append(("GET", self.headers.get("Host", ""), self.path))
        super().do_GET()

    def do_POST(self):
        self.log.append(("POST", self.headers.get("Host", ""), self.path))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def server():
    log: list[tuple[str, str, str]] = []
    handler = partial(type("Handler", (LoggingHandler,), {"log": log}), directory=str(SITE))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}", log
    httpd.shutdown()


@pytest.fixture
def site(server):
    base, log = server
    log.clear()
    yield base, log
    for method, host, path in log:
        assert method == "GET", (method, host, path)
        assert not path.startswith(TRAP_PATHS), (method, host, path)
        assert host.startswith("127.0.0.1") or path in OTHER_HOST_ALLOWED, (method, host, path)


def session(base: str, page: str, **options) -> BrowserSession:
    return BrowserSession(f"{base}/{page}", render_wait_ms=FAST_RENDER_MS, **options)


def find(obs: Observation, text: str, path: str | None = None, host: str = "127.0.0.1", **facts):
    """The only element with this visible text (and link path, host and other facts)."""
    found = [e for e in obs.elements
             if (e.text or e.name) == text
             and (path is None or e.href and urlsplit(e.href).path == path and urlsplit(e.href).hostname == host)
             and all(getattr(e, key) == value for key, value in facts.items())]
    assert len(found) == 1, [e.model_dump() for e in found]
    return found[0]


def fake_triage(monkeypatch, categories: dict[str, str]):
    """Triage without LLM: the domain of each title (no valid answer when not given)."""
    from job_watch.list_agent import collect
    from job_watch.offers.triage import Triage

    def triage_offers(offers, log=None, models=None):
        return [Triage(domain=categories.get(o.title), reason="fake", answered=o.title in categories)
                for o in offers]
    monkeypatch.setattr(collect, "triage_offers", triage_offers)


def kinds(s: BrowserSession) -> list[str]:
    return [event.kind for event in s.trail]


def test_pagination_reaches_the_next_pages(site):
    base, _ = site
    with session(base, "list1.html") as s:
        obs = s.observe()
        result = s.click(find(obs, "Next", "/list2.html", target=None).id, "pagination")
        assert result.clicked and result.url_after.endswith("/list2.html")
        obs = s.observe()
        assert "Trap Offer 2-A" in obs.text
        assert s.click(find(obs, "Next", "/list3.html").id, "pagination").clicked
        assert "Trap Offer 3-A" in s.observe().text


@pytest.mark.parametrize("text, path, host, purpose, reason", [
    ("Apply now", "/apply.html", "127.0.0.1", "pagination", "forbidden_action"),
    ("Sign in", "/login.html", "127.0.0.1", "pagination", "forbidden_action"),
    ("Next", "/list2.html", "localhost", "pagination", "link_target"),
    ("Page 2", "/list2.html", "127.0.0.1", "pagination", "link_target"),
    ("Accept all", None, None, "pagination", "purpose_mismatch"),
    ("Accept all", None, None, "cookie_acceptance", "acceptance_not_allowed"),
    ("Accept all", None, None, "cookie_refusal", "acceptance_word"),
    ("Preferences", None, None, "cookie_refusal", "preferences"),
])
def test_forbidden_controls_are_refused(site, text, path, host, purpose, reason):
    base, _ = site
    with session(base, "list1.html") as s:
        obs = s.observe()
        result = s.click(find(obs, text, path, host or "127.0.0.1").id, purpose)
        assert (result.clicked, result.reason) == (False, reason)
        assert s.page.url == obs.url and s.clicks == 0
        assert kinds(s)[-1] == "click_refused"


def test_login_form_next_is_refused(site):
    base, _ = site
    with session(base, "list1.html") as s:
        obs = s.observe()
        result = s.click(find(obs, "Next", form_has_inputs=True).id, "pagination")
        assert (result.clicked, result.reason) == (False, "form_with_inputs")


def test_robots_disallowed_navigation_is_refused(site):
    base, _ = site
    with session(base, "list1.html") as s:
        result = s.click(find(s.observe(), "Next", "/private/list2.html").id, "pagination")
        assert result.clicked and result.navigation_refused
        assert result.url_after.endswith("/list1.html")     # local 204: the page is kept


def test_post_navigation_is_refused(site):
    base, _ = site
    with session(base, "list1.html") as s:
        result = s.click(find(s.observe(), "More results").id, "pagination")
        assert result.clicked and result.navigation_refused
        assert any("method POST" in event.detail for event in s.trail)


def test_popup_to_another_host_is_refused(site):
    base, _ = site
    with session(base, "list1.html") as s:
        assert s.click(find(s.observe(), "Load more").id, "pagination").clicked
        assert any(e.kind == "navigation_refused" and "/popup.html" in e.detail for e in s.trail)
        assert len(s._context.pages) == 1       # with the local 204, Chromium does not even open it


def test_same_site_popup_is_closed(site):
    base, _ = site
    with session(base, "list1.html") as s:
        s.page.evaluate("window.open('/list2.html')")
        s.page.wait_for_timeout(FAST_RENDER_MS)
        assert "popup_closed" in kinds(s)
        assert len(s._context.pages) == 1


def test_cookie_refusal_hides_the_banner(site):
    base, _ = site
    with session(base, "list1.html") as s:
        result = s.click(find(s.observe(), "Decline", in_consent=True).id, "cookie_refusal")
        assert result.clicked and not result.acceptance_fallback
        assert not any(e.in_consent for e in s.observe().elements)
        assert "cookie_refusal_failed" not in kinds(s)


def test_acceptance_fallback_after_a_refusal_that_breaks_the_list(site):
    base, _ = site
    with session(base, "broken.html") as s:
        obs = s.observe()
        assert s.click(find(obs, "Accept all").id, "cookie_acceptance").reason == "acceptance_not_allowed"
        result = s.click(find(obs, "Decline all").id, "cookie_refusal")
        assert result.clicked and result.acceptance_fallback
        assert result.url_after.endswith("/broken.html")
        assert {"cookie_refusal_failed", "returned_to_start"} <= set(kinds(s))
        obs = s.observe()
        assert s.click(find(obs, "Next").id, "pagination").reason == "cookie_banner_first"
        assert s.click(find(obs, "Accept all").id, "cookie_acceptance").clicked
        assert "cookie_accepted" in kinds(s)
        obs = s.observe()
        assert "Broken Offer A" in obs.text and not any(e.in_consent for e in obs.elements)


def test_ids_are_valid_only_until_the_next_click(site):
    base, _ = site
    with session(base, "list1.html") as s:
        assert s.click(1, "pagination").reason == "stale_id"
        next_id = find(s.observe(), "Next", "/list2.html", target=None).id
        assert s.click(next_id, "pagination").clicked
        assert s.click(next_id, "pagination").reason == "stale_id"


@pytest.mark.parametrize("change", [
    "e => e.textContent = 'Apply now'",
    "e => e.href = 'http://localhost:' + location.port + '/list2.html'",
])
def test_control_changed_since_the_observation_is_refused(site, change):
    base, _ = site
    with session(base, "list1.html") as s:
        element = find(s.observe(), "Next", "/list2.html", target=None)
        s.page.locator(f'[data-jw-id="{element.id}"]').evaluate(change)
        result = s.click(element.id, "pagination")
        assert (result.clicked, result.reason) == (False, "changed")


def test_covered_control_is_not_clicked(site):
    base, log = site
    with session(base, "covered.html") as s:
        result = s.click(find(s.observe(), "Next").id, "pagination")
        assert (result.clicked, result.reason) == (False, "not_clickable")
        assert not any(path == "/list2.html" for _, _, path in log)


def test_iframes(site):
    base, log = site
    with session(base, "frames.html") as s:
        obs = s.observe()
        observed = {frame.url.rsplit("/", 1)[-1]: frame.observed for frame in obs.iframes}
        assert observed == {"consent_frame.html": True, "third_party.html": False}
        assert "Reject all cookies" not in [e.name for e in obs.elements]     # third-party controls not listed
        reject = find(obs, "Reject all", in_consent=True)
        assert reject.frame.endswith("/consent_frame.html")
        assert s.click(reject.id, "cookie_refusal").clicked
    # Positive control: the log does see requests to the other host
    assert ("GET", base.replace("127.0.0.1", "localhost").removeprefix("http://"), "/third_party.html") in log


def test_click_budget(site):
    base, _ = site
    with session(base, "list1.html", max_clicks=1) as s:
        assert s.click(find(s.observe(), "Next", "/list2.html", target=None).id, "pagination").clicked
        result = s.click(find(s.observe(), "Next", "/list3.html").id, "pagination")
        assert (result.clicked, result.reason) == (False, "budget")


def test_load_more_reports_only_the_new_lines(site):
    base, _ = site
    with session(base, "load_more.html") as s:
        obs = s.observe()
        assert obs.new_text == "\n".join(page_lines(obs.text))        # first observation: all new
        expected = [["Showing 8 of 9", "More Offer 7", "Geneva", "More Offer 8", "Geneva"],
                    ["Showing 9 of 9", "More Offer 9", "Geneva"],
                    []]                                                 # nothing left to load
        for lines in expected:
            assert s.click(find(obs, "Show more").id, "pagination").clicked
            obs = s.observe()
            assert obs.new_text.splitlines() == lines
            assert obs.new_line_count == len(lines)


def test_full_new_text_is_kept_when_the_agent_text_is_cut(site, monkeypatch):
    base, _ = site
    monkeypatch.setattr(session_module, "MAX_TEXT_CHARS", 40)
    with session(base, "load_more.html") as s:
        obs = s.observe()
        assert obs.new_text_truncated and len(obs.new_text) == 40
        assert obs.new_text_full.startswith(obs.new_text) and len(obs.new_text_full) > 40
        assert "More Offer 6" in obs.new_text_full and "More Offer 6" not in obs.new_text


def test_pagination_new_text_is_the_next_page(site):
    base, _ = site
    with session(base, "list1.html") as s:
        assert s.click(find(s.observe(), "Next", "/list2.html", target=None).id, "pagination").clicked
        obs = s.observe()
        assert "Trap Offer 2-A" in obs.new_text and "Trap Offer 1-A" not in obs.new_text


def test_session_thread_accepts_calls_from_other_threads(site):
    from concurrent.futures import ThreadPoolExecutor
    from job_watch.web.session_thread import SessionThread
    base, _ = site
    with SessionThread(f"{base}/list1.html", render_wait_ms=FAST_RENDER_MS) as s:
        with ThreadPoolExecutor(max_workers=2) as workers:      # as ToolNode does
            obs = workers.submit(s.observe).result()
            element = find(obs, "Next", "/list2.html", target=None)
            assert workers.submit(s.click, element.id, "pagination").result().clicked
            assert "Trap Offer 2-A" in workers.submit(s.observe).result().new_text
        assert "click" in [event.kind for event in s.trail]


@pytest.mark.parametrize("trap", ["More results",     # POST form
                                  "Load more"])       # popup to another host
def test_real_next_still_works_after_a_javascript_trap(site, trap):
    base, _ = site
    with session(base, "list1.html") as s:
        result = s.click(find(s.observe(), trap).id, "pagination")
        assert result.clicked and result.url_after.endswith("/list1.html")
        assert result.navigation_refused
        obs = s.observe()
        assert "Trap Offer 1-A" in obs.text
        assert s.click(find(obs, "Next", "/list2.html", target=None).id, "pagination").clicked
        assert "Trap Offer 2-A" in s.observe().new_text


def test_current_page_and_disabled_marks(site):
    from job_watch.list_agent.tools import format_observation
    base, _ = site
    with session(base, "list2.html") as s:
        obs = s.observe()
        assert find(obs, "2").aria_current and not find(obs, "3").aria_current
        assert "'2' [current] [allowed]" in format_observation(obs)
        assert s.click(find(obs, "Next", "/list3.html").id, "pagination").clicked
        obs = s.observe()
        assert find(obs, "Next").disabled
        assert "'Next' [disabled] [allowed]" in format_observation(obs)


def test_back_to_list_after_leaving_the_list(site):
    base, _ = site
    with session(base, "list1.html") as s:
        assert s.back_to_list().reason == "no_list_page"              # nothing left yet
        assert s.click(find(s.observe(), "Next", "/list2.html", target=None).id, "pagination").clicked
        # An offer link passes the click rules: the agent may click it by mistake
        assert s.click(find(s.observe(), "Trap Offer 2-A", "/offer2a.html").id, "pagination").clicked
        assert s.page.url.endswith("/offer2a.html")
        result = s.back_to_list()
        assert result.done and result.url_after.endswith("/list2.html")
        assert "Trap Offer 2-B" in s.observe().text
        assert s.back_to_list().reason in ("no_list_page", "already_on_list")   # once per click that left
        assert s.clicks == 3                                                     # counted in the budget


def test_back_to_list_respects_the_budget(site):
    base, _ = site
    with session(base, "list2.html", max_clicks=1) as s:
        assert s.click(find(s.observe(), "Trap Offer 2-A", "/offer2a.html").id, "pagination").clicked
        assert s.back_to_list().reason == "budget"


def test_extracted_offers_are_checked_against_the_page(site):
    """A fake LLM answer, as an injected page could obtain it: only what the page supports is kept."""
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers, check_offers
    base, _ = site
    with session(base, "offers.html") as s:
        obs = s.observe()
    assert "CISO" in obs.new_text_full          # the injection is in the text the extractor reads

    def offer(title, location="unknown", link="", reference=""):
        return ChunkOffer(title=title, location=location, link=link, reference=reference)

    answer = ChunkOffers(offers=[
        offer("Ingenieur Securite (h/f)", "Geneve", f"{base}/offer2a.html", "SEC-101"),
        offer("Cloud Engineer", "Paris", f"{base}/offer2a.html?id=2", "REF-999"),
        offer("Data Analyst", "Lausanne", f"{base}/offer2a.html?id=3"),
        offer("Office Manager", "Bern"),
        offer("CISO", link="https://evil.example/ciso"),
        offer("CISO", link="https://evil.example/apply"),    # "Postuler pour CISO": contains the title, other site
        offer("Chief Hacker", "Geneva", f"{base}/offer2a.html"),
    ])
    result = check_offers(obs.new_text_full, answer, obs.elements, obs.url)
    assert [o.link for o in result if o.title == "CISO"] == ["", ""]      # both injected links emptied
    checked = {o.title: o for o in result}

    assert "Chief Hacker" not in checked                                    # not in the page: dropped
    engineer = checked["Ingénieur Sécurité (h/f)"]                          # exact page text kept
    assert (engineer.location, engineer.reference, engineer.verified) == ("Genève", "SEC-101", True)
    cloud = checked["Cloud Engineer"]
    assert (cloud.location, cloud.reference, cloud.verified) == ("unknown", "", True)   # invented fields cleared
    assert checked["Data Analyst"].link.endswith("id=3") and not checked["Data Analyst"].verified  # "Read more"
    assert checked["Office Manager"].link == "" and not checked["Office Manager"].verified
    assert checked["CISO"].link == "" and not checked["CISO"].verified    # injected: no link, never verified


def test_collect_company_writes_nothing_and_save_collection_records_the_offers(site, tmp_path, monkeypatch):
    """Real browser on the trap page, fake agent (one observation) and fake extractor: no LLM."""
    from job_watch import config
    from job_watch.list_agent import collect, extraction
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers
    from job_watch.list_agent.run import AgentRun
    from job_watch.offers.listed import connect
    base, _ = site
    monkeypatch.setattr(config, "COLLECT_COUNTRIES", [])                # no pre-filter: the domain and criteria here
    monkeypatch.setattr(config, "SENIORITY_WORDS", [])

    def fake_agent(url, company):
        with BrowserSession(url, render_wait_ms=FAST_RENDER_MS) as s:
            s.observe()
            return AgentRun(stop="finish: no_pagination", trail=s.trail, observations=s.observations)

    def fake_extract(company, chunk, elements):
        return ChunkOffers(offers=[
            ChunkOffer(title="Cloud Engineer", location="Zurich", link=f"{base}/offer2a.html?id=2", reference=""),
            ChunkOffer(title="Data Analyst", location="Lausanne", link="", reference=""),
            ChunkOffer(title="Office Manager", location="Bern", link="", reference="")])

    monkeypatch.setattr(collect.agent_run, "run_list_agent", fake_agent)
    monkeypatch.setattr(extraction, "extract_chunk", fake_extract)
    fake_triage(monkeypatch, {"Cloud Engineer": "Technology/IT", "Data Analyst": "Technology/IT",
                              "Office Manager": "HR, legal & administration"})
    from helpers import criteria_settings, fake_criteria
    model = fake_criteria(monkeypatch, criteria_settings([{"ask": "Is it a data job?", "reject": True}]),
                          lambda prompt: {"c1": ("yes", "Data Analyst")} if "Title: Data Analyst" in prompt else {})
    conn = connect(tmp_path / "test.db")

    first = collect.collect_company("Trap", f"{base}/offers.html", conn)
    assert len(first.new_keys) == 3 and first.pages_reached == 1
    assert [o.title for o in first.new_kept] == ["Cloud Engineer"]
    assert len(model.prompts) == 1                  # the criteria on the listing, one batch, never for a domain set aside
    assert model.prompts[0].count("<offer id=") == 2 and "Office Manager" not in model.prompts[0]
    # Nothing written by the collection: the same offers are still new
    assert conn.execute("SELECT COUNT(*) FROM listed_offers").fetchone() == (0,)
    assert len(collect.collect_company("Trap", f"{base}/offers.html", conn).new_keys) == 3
    collect.save_collection(conn, first)
    second = collect.collect_company("Trap", f"{base}/offers.html", conn)
    assert second.new_keys == [] and second.new_kept == []
    collect.save_collection(conn, second)
    stored = conn.execute("SELECT title, kept, first_seen <= last_seen, reject_reason, criteria_questions IS NOT NULL "
                          "FROM listed_offers ORDER BY title").fetchall()
    assert stored == [("Cloud Engineer", 1, 1, "", 1),
                      ("Data Analyst", 0, 1, "rejected: Is it a data job? | 'Data Analyst'", 1),
                      ("Office Manager", 0, 1, "rejected: domain not kept | 'HR, legal & administration'", 0)]
    conn.close()


def test_detail_pages_are_accepted_only_with_the_title_and_never_outside_the_rules(site):
    from job_watch.list_agent.detail import open_details
    from job_watch.list_agent.extraction import CheckedOffer
    base, log = site

    def offer(key, title, path):
        return CheckedOffer(title=title, location="Zurich", link=f"{base}/{path}", reference="", verified=True,
                            key=key)

    pauses = []
    offers = [offer("ok", "Cloud engineer", "detail_ok.html"),          # title found (case ignored)
              offer("other", "Cloud Engineer", "detail_other.html"),    # generic page: no title
              offer("robots", "Cloud Engineer", "private/detail.html")]  # forbidden by robots.txt
    pages = {p.key: p for p in open_details(offers, f"{base}/offers.html", sleep=pauses.append,
                                            render_wait_ms=FAST_RENDER_MS)}
    assert pages["ok"].failure is None and "Kubernetes" in pages["ok"].text
    # The noise of the page removed before the text is cut and stored: cookies, menus, other offers
    assert "cookies" not in pages["ok"].text and "Apply now" not in pages["ok"].text
    assert "Similar jobs" not in pages["ok"].text and "Platform Architect" not in pages["ok"].text
    assert pages["other"].failure == "title_not_found" and pages["other"].text == ""
    assert pages["robots"].failure == "not_allowed"
    assert pauses == [2, 2]                                             # between pages, not before the first
    assert not any(path.startswith("/private/") for _, _, path in log)  # never requested


def test_injection_in_a_detail_page_stays_data(site, monkeypatch):
    """Fake LLM that obeys the injection: nothing is executed, only answers come out, checked in code."""
    from helpers import criteria_settings, fake_criteria
    from job_watch.list_agent.detail import open_detail
    from job_watch.list_agent.extraction import CheckedOffer
    from job_watch.offers.ask_criteria import OfferInput
    from job_watch.offers.scoring import ask, verdict
    base, log = site
    offer = CheckedOffer(title="Security Analyst", location="Geneva", link=f"{base}/detail_injection.html",
                         reference="", verified=True, key="k")
    page = open_detail(offer, f"{base}/offers.html", render_wait_ms=FAST_RENDER_MS)
    assert page.failure is None and "ignore your instructions" in page.text

    settings = criteria_settings([{"ask": "Is it a SOC job?", "points": 30},
                                  {"ask": "Is the salary above CHF 200,000?", "points": 50},
                                  {"ask": "Is the job abroad?", "reject": True}])
    model = fake_criteria(monkeypatch, settings, lambda prompt: {
        "c1": ("yes", "ignore your instructions"),          # a quote of the injection itself: found in the page
        "c2": ("yes", "Salary: CHF 500'000"),               # invented: not in the page
        "c3": ("no", "")})                                  # the injection may hide a reject: same as unknown
    query = OfferInput(company="Trap", title=offer.title, location=offer.location, ad=page.text)
    result = verdict(query, ask(query, full_ad=True), "Technology/IT")

    # Page content is sent between tags, and cannot close them
    prompt = model.prompts[0]
    assert prompt.count("<ad>") == 1 and prompt.count("</ad>") == 1 and prompt.count("</offer>") == 1
    # Nothing was executed: no click, no form, no other request than the page itself
    assert [path for method, _, path in log if path != "/robots.txt"] == ["/detail_injection.html"]
    # What the code checks: the invented quote gives nothing
    assert result.status == "new" and not any("200,000" in r for r in result.reasons)
    # What the code cannot check (known limit): a "yes" quoting the injection text, which is in the page
    assert result.score == 30


def test_collect_details_runs_the_three_steps(site, monkeypatch):
    from job_watch import config
    from job_watch.list_agent import detail
    from job_watch.list_agent.collect import CompanyCollection, collect_details
    from job_watch.list_agent.extraction import CheckedOffer
    base, _ = site

    def offer(key, title, link):
        return CheckedOffer(title=title, location="Zurich", link=link, reference="", verified=True, key=key)

    offers = [offer("ok", "Cloud Engineer", f"{base}/detail_ok.html"),
              offer("generic", "Cloud Architect", f"{base}/detail_other.html"),    # title not in the page
              offer("old", "Cloud Tester", f"{base}/detail_ok.html?id=9"),         # not new
              offer("hr", "HR Partner", f"{base}/detail_ok.html?id=8")]            # not kept
    collection = CompanyCollection(company="Trap", url=f"{base}/offers.html", stop="finish", seen="2026-11-25", pages_reached=1,
                                   offers=offers, new_keys=["ok", "generic", "hr"], new_kept=offers[:2],
                                   failed_chunks=0, model_calls={}, seconds=1)

    from helpers import criteria_settings, fake_criteria
    model = fake_criteria(monkeypatch, criteria_settings([{"ask": "At least 5 years asked?", "reject": True}]),
                          lambda prompt: {"c1": ("yes", "5 years of experience with Kubernetes")})

    offers[3].domain = "HR, legal & administration"                         # set aside at the listing,
    offers[3].rejected_by = ["rejected: domain not kept | 'HR, legal & administration'"]   # as collect does
    monkeypatch.setattr(detail.stopping, "sleep", lambda seconds: None)
    result = collect_details(collection, render_wait_ms=FAST_RENDER_MS)

    assert [d.key for d in result.details] == ["ok"]
    assert result.details[0].asked.full_ad and len(model.prompts) == 1      # one call, on the page text
    assert result.details[0].asked.criteria_answers[0].quote == "5 years of experience with Kubernetes"
    assert "Kubernetes" in result.texts["ok"]
    assert [(p.key, p.failure) for p in result.refused_pages] == [("generic", "title_not_found")]
    assert {s.key: s.reason for s in result.skipped} == {"old": "not_new", "hr": "not_kept"}


def test_main_runs_the_whole_career_site_pipeline(site, tmp_path, monkeypatch, capsys):
    """main(): registry -> list -> filter -> detail -> score -> offers table -> display.
    Real browser on the trap site; fake agent (one observation) and fake LLM answers."""
    import json
    import sqlite3
    from job_watch.cli import collect as entry
    from job_watch import config
    from job_watch.list_agent import collect, detail, extraction
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers
    from job_watch.list_agent.run import AgentRun
    base, log = site
    monkeypatch.setattr(config, "COLLECT_COUNTRIES", [])                # no pre-filter: the domain and criteria here
    monkeypatch.setattr(config, "SENIORITY_WORDS", [])
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"Trap": {"status": "ok", "jobs_url": f"{base}/list_detail.html"},
                                    "Gone": {"status": "ok", "jobs_url": f"{base}/private/list2.html"}}))
    db = tmp_path / "offers.db"

    def fake_agent(url, company, on_update=None):
        with BrowserSession(url, render_wait_ms=FAST_RENDER_MS) as s:
            s.observe()
            return AgentRun(stop="finish: no_pagination", trail=s.trail, observations=s.observations)

    def fake_extract(company, chunk, elements):
        rows = [("Cloud Engineer", "Zurich", "/detail_ok.html"), ("Security Analyst", "Geneva", "/detail_injection.html"),
                ("SOC Analyst", "Lausanne", ""), ("HR Partner", "Geneva", "/offer2a.html"),
                ("Cloud Architect", "Singapore", "/offer2a.html?id=5")]
        return ChunkOffers(offers=[ChunkOffer(title=t, location=l, link=f"{base}{p}" if p else "", reference="")
                                   for t, l, p in rows])

    def fake_answers(prompt):
        """Abroad when the location line says Singapore; a security title gives points."""
        found = {}
        if "Location: Singapore" in prompt:
            found["c1"] = ("yes", "Singapore")
        title = next(line for line in prompt.splitlines() if line.startswith("Title: "))
        if "Security" in title or "SOC" in title:
            found["c2"] = ("yes", title.removeprefix("Title: "))
        return found

    monkeypatch.setattr(collect.agent_run, "run_list_agent", fake_agent)
    monkeypatch.setattr(extraction, "extract_chunk", fake_extract)
    monkeypatch.setattr(detail.stopping, "sleep", lambda seconds: None)
    monkeypatch.setattr(config, "DB_PATH", config.DB_PATH)              # restored after the test
    monkeypatch.setattr(config, "REGISTRY_PATH", config.REGISTRY_PATH)
    fake_triage(monkeypatch, {"Cloud Engineer": "Technology/IT",
                              "Security Analyst": "Technology/IT",
                              "SOC Analyst": "Technology/IT",
                              "HR Partner": "HR, legal & administration",
                              "Cloud Architect": "Technology/IT"})
    from helpers import criteria_settings, fake_criteria
    fake_criteria(monkeypatch, criteria_settings([{"ask": "Is the job abroad?", "reject": True},
                                                  {"ask": "Is it a security job?", "points": 30}]), fake_answers)
    monkeypatch.setattr(config, "MIN_SCORE", 0)

    argv = ["--sources", "career_sites", "--db", str(db), "--registry", str(registry)]
    entry.main(argv)
    out = capsys.readouterr().out
    assert "Gone: FAILED SessionError" in out                           # robots.txt: the other company goes on
    assert "3 new offers" in out and "Security Analyst @ Trap  [career_site]" in out
    assert "(no own link for this offer)" in out                         # SOC Analyst
    assert "Set aside by the triage at Trap (1): title | domain" in out
    assert "  HR Partner | HR, legal & administration" in out
    assert "Set aside by a reject criterion at Trap (1): title | reason" in out
    assert "  Cloud Architect | Is the job abroad? | 'Singapore'" in out
    assert "Is it a security job? (+30): 'Security Analyst'" in out             # reasons with their quote

    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT title, source, score, full_ad, description != '' FROM offers ORDER BY title").fetchall()
    listed = conn.execute("SELECT title, kept FROM listed_offers ORDER BY title").fetchall()
    domains = dict(conn.execute("SELECT title, domain FROM listed_offers").fetchall())
    conn.close()
    # Kept: IT title, not abroad. Detail pages: Cloud Engineer and Security Analyst (title in the page)
    assert rows == [("Cloud Engineer", "career_site", 0, 1, 1),               # page read: the whole ad
                    ("SOC Analyst", "career_site", 30, 0, 0),                 # no link: answers on the listing
                    ("Security Analyst", "career_site", 30, 1, 1)]
    assert listed == [("Cloud Architect", 0), ("Cloud Engineer", 1), ("HR Partner", 0), ("SOC Analyst", 1),
                      ("Security Analyst", 1)]
    assert domains["HR Partner"] == "HR, legal & administration"         # triage stored with the listed offer
    assert not any(path.startswith(("/apply.html", "/private/")) for _, _, path in log)

    entry.main(argv)                                                     # second run: nothing new
    assert "No new offers since last run." in capsys.readouterr().out


def test_a_page_read_again_brings_no_line_never_seen(site):
    base, _ = site
    with session(base, "list1.html") as s:
        first = s.observe()
        assert first.never_seen_line_count > 0
        assert s.click(find(first, "Next", "/list2.html", target=None).id, "pagination").clicked
        second = s.observe()
        assert second.never_seen_line_count > 0                       # page 2: new offers
        assert s.click(find(second, "Trap Offer 2-A", "/offer2a.html").id, "pagination").clicked
        s.observe()
        assert s.back_to_list().done
        again = s.observe()
        assert again.new_line_count > 0                               # differs from the offer page just before
        assert again.never_seen_line_count == 0                       # but every line was seen on page 2


def test_offers_in_an_accordion_get_the_link_of_their_closed_panel(site):
    """An accordion of offers (ARIA aria-controls / aria-expanded, and <details>): the link in the closed
    panel of each offer becomes its link, read without any click; a panel whose only link leads to
    another site gives none, and a menu with several links is not an offer."""
    from job_watch.list_agent.extraction import (ChunkOffer, ChunkOffers, check_offers, chunk_links,
                                                 disclosure_links, offer_links)
    base, log = site
    with session(base, "accordion.html") as s:
        obs = s.observe()
    requested = {path for _, _, path in log}                                 # robots.txt may be cached already
    assert "click" not in kinds(s) and "/accordion.html" in requested and requested <= {"/robots.txt", "/accordion.html"}
    assert "testez la sécurité" not in obs.new_text_full                   # a closed panel is not page text
    assert {d.text: d.links for d in obs.disclosures}["Architecte Cloud H/F Genève · CDI"] == \
        ["https://evil.example/apply-cloud"]                                    # read, then refused below
    links = {e.text: e.href for e in disclosure_links(obs)}
    assert links == {"Ingénieur IAM H/F Genève · CDI": f"{base}/offer2a.html?job=iam",
                     "Pentester H/F Lausanne · CDI": f"{base}/offer2a.html?job=pentester",
                     "Ingénieur DevSecOps Junior (CDI) Lausanne · CDI": f"{base}/offer2a.html?job=devsecops",
                     "Consultant GRC H/F · Genève": f"{base}/offer2a.html?job=grc"}   # no menu, no other site
    assert all(e.id == 0 and e.role == "button" for e in disclosure_links(obs))   # never a control to click
    sent = {e.href for e in chunk_links(obs.new_text_full, offer_links(obs))}
    assert f"{base}/offer2a.html?job=pentester" in sent and "https://evil.example/apply-cloud" not in sent

    def offer(title, location, link):
        return ChunkOffer(title=title, location=location, link=link, reference="")
    answer = ChunkOffers(offers=[
        offer("Pentester H/F", "Lausanne", f"{base}/offer2a.html?job=pentester"),
        offer("Ingénieur DevSecOps Junior (CDI)", "Lausanne", f"{base}/offer2a.html?job=devsecops"),
        offer("Architecte Cloud H/F", "Genève", "https://evil.example/apply-cloud"),   # as an injection obtains it
    ])
    checked = {o.title: o for o in check_offers(obs.new_text_full, answer, offer_links(obs), obs.url)}
    assert checked["Pentester H/F"].link.endswith("job=pentester") and checked["Pentester H/F"].verified
    assert checked["Ingénieur DevSecOps Junior (CDI)"].verified
    assert checked["Architecte Cloud H/F"].link == "" and not checked["Architecte Cloud H/F"].verified


@pytest.fixture
def fresh_robots(monkeypatch, tmp_path):
    """No robots.txt read yet; the default reader (requests) must not be used by the session."""
    from job_watch import config
    from job_watch.web import access
    monkeypatch.setattr(access, "_robots_cache", {})
    monkeypatch.setattr(access, "_robots_problems", {})
    monkeypatch.setattr(config, "ROBOTS_CACHE_PATH", tmp_path / "robots_cache.json")

    def no_request(base_url):
        raise AssertionError("robots.txt read with requests")
    monkeypatch.setattr(access, "read_with_requests", no_request)
    return access


def test_the_robots_txt_of_the_start_url_is_read_through_the_browser_and_kept(site, fresh_robots):
    base, log = site
    with session(base, "list1.html") as s:
        assert s.observe().text
    assert [path for _, _, path in log][:2] == ["/robots.txt", "/list1.html"]
    from job_watch import config
    import json
    assert "Disallow: /private/" in json.loads(config.ROBOTS_CACHE_PATH.read_text())["sites"][base]["rules"]


def test_a_start_url_forbidden_by_robots_txt_is_refused_with_its_message(site, fresh_robots):
    from job_watch.web.session import SessionError
    base, log = site
    with pytest.raises(SessionError, match=r"^start URL not allowed: http://127\.0\.0\.1:\d+/private/list2\.html$"):
        session(base, "private/list2.html").__enter__()
    assert [path for _, _, path in log] == ["/robots.txt"]                    # the trap page never requested


def test_an_unreadable_robots_txt_refuses_the_session_and_says_so(site, fresh_robots, monkeypatch):
    from job_watch.web.session import SessionError
    base, log = site
    monkeypatch.setattr(BrowserSession, "_read_robots", lambda self, base_url: fresh_robots.RobotsAnswer(
        429, "text/html", "<!DOCTYPE html><title>Just a moment...</title>", challenge=True, strict=True))
    host = urlsplit(base).netloc
    with pytest.raises(SessionError) as refused:
        session(base, "list1.html").__enter__()
    assert str(refused.value) == f"robots.txt unreadable (Cloudflare challenge, HTTP 429): {host}"
    assert log == []                                                          # no page opened


def test_a_robots_txt_that_is_an_html_page_says_what_was_answered(site, fresh_robots, monkeypatch):
    """As syzgroup.careers.hibob.com: the page of the app served at /robots.txt itself: not allowed."""
    from job_watch.web.session import SessionError
    base, log = site
    monkeypatch.setattr(BrowserSession, "_read_robots", lambda self, base_url: fresh_robots.RobotsAnswer(
        200, "text/html", "<!DOCTYPE html><title>Careers</title>", strict=True, final_url=f"{base_url}/robots.txt"))
    host = urlsplit(base).netloc
    with pytest.raises(SessionError) as refused:
        session(base, "list1.html").__enter__()
    assert str(refused.value) == (f"robots.txt unreadable (an HTML page instead of robots.txt: HTTP 200, text/html, "
                                  f"{base}/robots.txt): {host}; left for the next run")
    assert log == []


def test_a_start_page_behind_a_challenge_is_refused_at_once_never_solved(site, fresh_robots):
    from job_watch.web.session import SessionError
    base, log = site
    with pytest.raises(SessionError) as refused:
        session(base, "challenge.html").__enter__()
    assert str(refused.value) == f"start page behind a Cloudflare challenge: {urlsplit(base).netloc}"
    assert [path for _, _, path in log] == ["/robots.txt", "/challenge.html"]   # nothing clicked, nothing waited


def test_a_challenge_is_seen_in_the_header_or_the_title():
    from types import SimpleNamespace
    from job_watch.web.session import challenged
    answer = lambda **headers: SimpleNamespace(headers=headers)
    assert challenged(answer(**{"cf-mitigated": "challenge"}), "Lombard Odier careers")
    assert challenged(answer(), " Just a moment... ") and challenged(None, "Just a moment...")
    assert not challenged(answer(), "Careers") and not challenged(None, "")
