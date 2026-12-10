"""Offers no longer online: the check of one link (web/link_check.py), the complete reading of a list
(offers/listed.py), and the rules that close an offer (matching/links.py). No network: requests and
robots.txt are faked."""
from types import SimpleNamespace

import pytest
import requests

from job_watch import config
from job_watch.matching import links, store
from job_watch.offers import storage
from job_watch.offers.listed import complete_reading, connect, save_reading
from job_watch.web import link_check


LIVE = "<h1>Security engineer</h1><p>" + "You will protect the systems of a private bank. " * 6 + "</p>"
SKELETON = '<html><head><script src="/app.js"></script></head><body><div id="root"></div></body></html>'


def _response(status=200, url="https://bank.ch/jobs/42", text=LIVE, redirected=False):
    return SimpleNamespace(status_code=status, url=url, text=text, history=[object()] if redirected else [])


class FakeRenderer:
    """Stands for web/browser.PageRenderer: pages[url] = (shown text, final URL) or (None, why)."""
    made = []

    def __init__(self):
        self.pages, self.rendered, self.closed = {}, [], False
        FakeRenderer.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def render(self, url, max_chars=0):
        self.rendered.append(url)
        text, final = self.pages.get(url, (None, "no page planned by the test"))
        return ({"url": final or url, "text": text, "links": []}, "") if text is not None else (None, final)


@pytest.fixture
def web(monkeypatch):
    """Fake robots.txt (allowed), requests.get (answers[url]: the response, or an exception) and browser
    (shown[url]: what the browser shows, for every renderer made)."""
    answers, asked, shown = {}, [], {}
    FakeRenderer.made = []
    monkeypatch.setattr(link_check.web, "robots_status", lambda url: link_check.web.ALLOWED)

    def renderer():
        made = FakeRenderer()
        made.pages = shown
        return made
    monkeypatch.setattr(link_check, "PageRenderer", renderer)
    monkeypatch.setattr(links, "PageRenderer", renderer)

    def get(url, **kwargs):
        asked.append(url)
        answer = answers.get(url, _response(url=url))
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(link_check.requests, "get", get)
    return SimpleNamespace(answers=answers, asked=asked, shown=shown, renderers=FakeRenderer.made)


# --- one link ---

@pytest.mark.parametrize("status", [404, 410])
def test_page_gone_is_closed(web, status):
    web.answers["https://bank.ch/jobs/42"] = _response(status)
    assert link_check.check_link("https://bank.ch/jobs/42").result == "closed"


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_protection_or_error_is_unknown(web, status):
    web.answers["https://bank.ch/jobs/42"] = _response(status)
    found = link_check.check_link("https://bank.ch/jobs/42")
    assert found.result == "unknown" and str(status) in found.note


def test_no_answer_is_unknown(web):
    web.answers["https://bank.ch/jobs/42"] = requests.Timeout()
    assert link_check.check_link("https://bank.ch/jobs/42").result == "unknown"


def test_robots_forbidden_never_fetched(web, monkeypatch):
    monkeypatch.setattr(link_check.web, "robots_status", lambda url: link_check.web.DISALLOWED)
    assert link_check.check_link("https://bank.ch/jobs/42").result == "unknown" and web.asked == []


def test_redirected_to_home_or_job_list_is_closed(web):
    web.answers["https://bank.ch/jobs/42"] = _response(url="https://www.bank.ch/", redirected=True)
    web.answers["https://bank.ch/jobs/43"] = _response(url="https://bank.ch/careers/list/", redirected=True)
    web.answers["https://bank.ch/jobs/44"] = _response(url="https://bank.ch/jobs/44-security", redirected=True)
    assert link_check.check_link("https://bank.ch/jobs/42").result == "closed"
    assert link_check.check_link("https://bank.ch/jobs/43", "https://bank.ch/careers/list").result == "closed"
    assert link_check.check_link("https://bank.ch/jobs/44", "https://bank.ch/careers/list").result == "ok"


@pytest.mark.parametrize("text", ["This job is no longer available.", "Cette offre n'est plus disponible",
                                  "Cette offre n’est plus disponible", "Die Stelle ist nicht mehr verfügbar",
                                  "L'annuncio non è più disponibile", "The page you are looking for doesn't exist.",
                                  "The page you’re looking for does not exist", "Page not found",
                                  "Cette page n'existe pas.", "Page introuvable", "Diese Seite existiert nicht.",
                                  "Seite wurde nicht gefunden", "La pagina non esiste"])
def test_page_saying_expired_is_closed(web, text):
    web.answers["https://bank.ch/jobs/42"] = _response(text=f"<html><h1>{text}</h1></html>")
    assert link_check.check_link("https://bank.ch/jobs/42").result == "closed"


def test_expired_words_in_a_script_ignored(web):
    web.answers["https://bank.ch/jobs/42"] = _response(text="<script>msg='no longer available'</script>" + LIVE)
    assert link_check.check_link("https://bank.ch/jobs/42").result == "ok"


# --- a page built by JavaScript: the raw answer is a skeleton ---

URL = "https://bank.wd3.myjobs.com/en-US/careers/job/Geneva/Engineer_R1"


def test_skeleton_then_gone_in_the_browser_is_closed(web):
    web.answers[URL] = _response(text=SKELETON, url=URL)
    web.shown[URL] = ("Sign In Search for Jobs The page you are looking for doesn't exist. Follow Us", None)
    found = link_check.check_link(URL)
    assert found.result == "closed" and "doesn't exist" in found.note
    assert web.renderers[0].rendered == [URL] and web.renderers[0].closed      # its own browser, closed


def test_skeleton_then_an_offer_in_the_browser_is_ok(web):
    web.answers[URL] = _response(text=SKELETON, url=URL)
    web.shown[URL] = ("Security engineer Apply " + "You will protect the systems of a private bank. " * 6, None)
    assert link_check.check_link(URL).result == "ok"


def test_skeleton_redirected_to_the_job_list_in_the_browser_is_closed(web):
    web.answers[URL] = _response(text=SKELETON, url=URL)
    web.shown[URL] = ("Our open positions " * 20, "https://bank.wd3.myjobs.com/en-US/careers")
    assert link_check.check_link(URL, "https://bank.wd3.myjobs.com/en-US/careers").result == "closed"


@pytest.mark.parametrize("shown", [("Loading", None), (None, "connection closed by the site (bot protection?)")])
def test_skeleton_still_empty_or_browser_failed_is_unknown(web, shown):
    web.answers[URL] = _response(text=SKELETON, url=URL)
    web.shown[URL] = shown
    assert link_check.check_link(URL).result == "unknown"


def test_job_posting_data_is_ok_without_the_browser(web):
    data = '<script type="application/ld+json">{"@context": "https://schema.org", "@type": "JobPosting"}</script>'
    web.answers[URL] = _response(text=SKELETON.replace("</head>", data + "</head>"), url=URL)
    assert link_check.check_link(URL).result == "ok" and web.renderers == []


def test_a_page_with_text_is_never_rendered(web):
    assert link_check.check_link("https://bank.ch/jobs/42").result == "ok" and web.renderers == []


# --- a complete reading ---

def test_complete_reading_rules():
    assert complete_reading("finish: last_page_reached", None, 10, 0) == ""
    assert complete_reading("finish: no_pagination", 10, 10, 0) == ""
    assert "before the end" in complete_reading("budget: max_steps", None, 10, 0)
    assert "chunks failed" in complete_reading("finish: last_page_reached", None, 10, 1)
    assert "61 offers found for 69" in complete_reading("finish: last_page_reached", 69, 61, 0)


def test_save_reading_keeps_why(tmp_path):
    conn = connect(tmp_path / "offers.db")
    save_reading(conn, "Bank", "2026-12-01T10:00", "finish: last_page_reached", 69, 61, 0)
    row = conn.execute("SELECT stop, stated_total, found, complete, why_not FROM list_readings").fetchone()
    assert row == ("finish: last_page_reached", 69, 61, 0, "61 offers found for 69 stated on the page")


# --- closing rules ---

@pytest.fixture
def offers(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "DETAIL_PAUSE_SECONDS", 0)          # the pause per site: tested apart
    storage.save_offers([{"company": "Bank", "key": key, "link": f"https://bank.ch/jobs/{key}", "title": f"Job {key}",
                          "location": "Geneva", "source": "career_site", "fetched": "2026-11-30", "score": 50,
                          "status": "new", "reasons": []} for key in ("a", "b")])


def _reading(*keys, stop="finish: last_page_reached", stated=None, read_model=""):
    return SimpleNamespace(read_model=read_model, company="Bank", url="https://bank.ch/careers", stop=stop, stated_total=stated,
                           failed_chunks=0, offers=[SimpleNamespace(key=key) for key in keys])


def _status(key):
    return store.link_states().get(("Bank", key), {"status": "new"})["status"]


def test_incomplete_reading_closes_nothing(offers, web):
    lines = []
    assert links.close_missing([_reading("a", stop="budget: max_steps")], lines.append) == 0
    assert web.asked == [] and "not read completely" in lines[0]


@pytest.mark.parametrize("stop, stated", [("finish: cannot_continue", 69), ("llm_budget", None),
                                          ("finish: last_page_reached", 3)])
def test_an_offer_unseen_in_a_list_read_in_part_is_never_closed(offers, web, stop, stated):
    web.answers["https://bank.ch/jobs/b"] = _response(404)
    assert links.close_missing([_reading("a", stop=stop, stated=stated)]) == 0
    assert _status("b") == "new" and web.asked == [] and store.link_states().get(("Bank", "b"), {}).get("absences", 0) == 0


def test_missing_and_page_gone_closed_at_once(offers, web):
    web.answers["https://bank.ch/jobs/b"] = _response(404)
    assert links.close_missing([_reading("a")]) == 1
    assert _status("b") == "closed" and _status("a") == "new" and web.asked == ["https://bank.ch/jobs/b"]


def test_missing_with_a_working_link_closed_at_the_second_reading(offers, web):
    assert links.close_missing([_reading("a")]) == 0 and _status("b") == "new"
    assert store.link_states()[("Bank", "b")]["absences"] == 1
    assert links.close_missing([_reading("a")]) == 1 and _status("b") == "closed"


def test_listed_again_resets_absences_and_reopens(offers, web):
    links.close_missing([_reading("a")])
    links.close_missing([_reading("a", "b")])
    assert store.link_states()[("Bank", "b")]["absences"] == 0
    store.record_link("Bank", "b", status="closed")
    links.close_missing([_reading("a", "b")])
    assert _status("b") == "seen"


def test_check_oldest_and_check_all(offers, web):
    web.answers["https://bank.ch/jobs/a"] = _response(410)
    assert links.check_oldest(1) + links.check_oldest(1) == 1 and len(web.asked) == 2   # the oldest first
    assert [offer["key"] for offer in links.active_offers()] == ["b"]                    # a closed: no longer checked
    assert store.meta("links_fully_checked") == ""
    assert links.check_all(stop=lambda: True) == (0, False) and store.meta("links_fully_checked") == ""
    assert links.check_all() == (1, True) and store.meta("links_fully_checked")


def test_check_all_shares_one_browser_closed_at_the_end_or_the_stop(offers, web):
    for key in ("a", "b"):
        web.answers[f"https://bank.ch/jobs/{key}"] = _response(text=SKELETON, url=f"https://bank.ch/jobs/{key}")
        web.shown[f"https://bank.ch/jobs/{key}"] = ("Job " + "text of the offer " * 20, None)
    assert links.check_all() == (2, True)
    assert len(web.renderers) == 1 and len(web.renderers[0].rendered) == 2 and web.renderers[0].closed
    asked = []
    assert links.check_all(stop=lambda: asked.append(1) or len(asked) > 1) == (1, False)
    assert len(web.renderers) == 2 and web.renderers[1].closed


def test_run_checks_shares_one_browser(offers, web, monkeypatch):
    monkeypatch.setattr(config, "LINK_CHECK_PER_RUN", 2)
    links.run_checks([_reading("a")])
    assert len(web.renderers) == 1 and web.renderers[0].closed


def test_two_requests_to_the_same_site_wait_the_pause_from_the_end_of_the_last_one(monkeypatch):
    monkeypatch.setattr(config, "DETAIL_PAUSE_SECONDS", 2)
    now, slept = [10.0], []
    pacer = links.SitePacer(clock=lambda: now[0], sleep=slept.append)
    pacer.wait("https://www.bank.ch/jobs/a")                    # the first of the site: no wait
    pacer.done("https://www.bank.ch/jobs/a")
    now[0] = 10.5
    pacer.wait("https://watch.example/jobs/b")                  # another site: no wait
    pacer.wait("https://bank.ch/jobs/c")                        # the same site (www. or not): the rest of 2 s
    now[0] = 13.0
    pacer.wait("https://bank.ch/jobs/d")                        # 3 s later: no wait
    assert slept == [1.5]


def test_the_estimate_counts_a_second_per_link_and_the_pause_between_two_of_one_site(monkeypatch):
    monkeypatch.setattr(config, "DETAIL_PAUSE_SECONDS", 2)
    bank, other, watch = ({"link": "https://bank.ch/a"}, {"link": "https://bank.ch/b"}, {"link": "https://watch.example/c"})
    assert links.estimate_seconds([]) == 0
    assert links.estimate_seconds([bank, other, watch]) == 5.0          # 1 s, the 2 s pause, 1 s, then 1 s
    assert links.estimate_seconds([bank, watch, other]) == 4.0          # the other site fills part of the pause


def test_check_offers_checks_those_given_closes_the_gone_ones_and_leaves_the_unknown_ones(offers, web):
    web.answers["https://bank.ch/jobs/a"] = _response(404)
    web.answers["https://bank.ch/jobs/b"] = _response(403)              # a bot protection: unknown
    given = storage.kept_offers()
    done = []
    assert links.check_offers(given, on_done=lambda offer, check: done.append((offer["key"], check.result))) == (2, True)
    assert done == [("a", "closed"), ("b", "unknown")]
    assert (_status("a"), _status("b")) == ("closed", "new")
    assert store.link_states()[("Bank", "a")]["note"] == "closed: HTTP 404"
    assert store.meta("links_fully_checked") == ""                      # not a check of every offer
    asked = []
    assert links.check_offers(given, stop=lambda: asked.append(1) or len(asked) > 1) == (1, False)   # stopped


# --- the browser of a batch (fake Playwright) ---

class FakePlaywright:
    def __init__(self, log):
        self.log = log
        self.chromium = self

    def start(self):
        self.log.append("start")
        return self

    def stop(self):
        self.log.append("stop")

    def launch(self, headless):
        self.log.append("launch")
        return self

    def close(self):
        self.log.append("close browser")

    def new_page(self, user_agent):
        return FakePage(self.log)


class FakePage:
    url = "https://bank.ch/jobs/1"

    def __init__(self, log):
        self.log = log

    def goto(self, url, **kwargs):
        self.url = url
        return SimpleNamespace(status=200)

    def wait_for_load_state(self, *args, **kwargs):
        pass

    def wait_for_timeout(self, ms):
        pass

    def inner_text(self, selector):
        return "text"

    def eval_on_selector_all(self, selector, script):
        return []

    def close(self):
        self.log.append("close page")


def test_page_renderer_launches_once_at_the_first_page_and_closes(monkeypatch):
    from job_watch.web import browser
    log = []
    monkeypatch.setattr(browser, "sync_playwright", lambda: FakePlaywright(log))
    monkeypatch.setattr(browser.web, "robots_status",
                        lambda url: browser.web.DISALLOWED if "private" in url else browser.web.ALLOWED)
    with browser.PageRenderer() as renderer:
        assert renderer.render("https://bank.ch/private")[1].startswith("forbidden") and log == []
    assert log == []                                                     # no page needed it: never launched
    with browser.PageRenderer() as renderer:
        assert renderer.render("https://bank.ch/jobs/1")[0]["url"] == "https://bank.ch/jobs/1"
        assert renderer.render("https://bank.ch/jobs/2")[0]["text"] == "text"
    assert log == ["start", "launch", "close page", "close page", "close browser", "stop"]
    assert renderer.launches == 1


def test_a_list_read_by_a_local_model_closes_nothing():
    from job_watch.offers.listed import complete_reading
    assert complete_reading("finish: last_page_reached", None, 9, 0) == ""
    assert complete_reading("finish: last_page_reached", None, 9, 0, "ollama:gemma4:12b") == \
        "read by the local model gemma4:12b"
    lines = []
    assert links.close_missing([_reading("a", read_model="ollama:gemma4:12b")], lines.append) == 0
    assert "not read completely (read by the local model gemma4:12b): no offer closed" in lines[0]
