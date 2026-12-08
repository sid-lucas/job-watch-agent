"""Why a page or a robots.txt could not be read, in plain words (no network: fake errors and answers).
The real cases: nespresso.com closes the connection of the headless browser at once (bot protection,
net::ERR_HTTP2_PROTOCOL_ERROR), www.nestle.ch cannot be reached (network unreachable)."""
import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from job_watch.registry import verify
from job_watch.web import access
from job_watch.web.browser import browser_problem, http_problem


def test_browser_errors_in_plain_words():
    assert browser_problem(PlaywrightError("Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://nespresso.com/")) == \
        "connection closed by the site (bot protection?)"
    assert browser_problem(PlaywrightError("net::ERR_NAME_NOT_RESOLVED")) == "unknown domain"
    assert browser_problem(PlaywrightError("net::ERR_CONNECTION_REFUSED")) == "site unreachable, connection refused"
    assert browser_problem(PlaywrightTimeoutError("Timeout 30000ms exceeded")) == "no answer within 30 s"
    assert browser_problem(PlaywrightError("something new")) == "browser error (something new)"
    assert http_problem(403) == "HTTP 403 (bot protection?)" and http_problem(500) == "HTTP 500"


def test_the_cause_of_an_unreadable_robots_txt_is_kept(monkeypatch):
    def unreachable(url, **options):
        raise requests.ConnectionError("Failed to establish a new connection: [Errno 101] Network is unreachable")
    monkeypatch.setattr(access, "_robots_cache", {})
    monkeypatch.setattr(access.requests, "get", unreachable)
    assert access.robots_status("https://www.nestle.ch/") == access.ERROR
    assert access.robots_problem("https://www.nestle.ch/jobs") == "site unreachable, network unreachable"

    class Refused:
        status_code, ok, text, headers, url = 403, False, "", {}, "https://guarded.example/robots.txt"
    monkeypatch.setattr(access.requests, "get", lambda url, **options: Refused())
    assert access.robots_status("https://guarded.example/") == access.ERROR
    assert access.robots_problem("https://guarded.example/") == "HTTP 403, bot protection?"

    def slow(url, **options):
        raise requests.ReadTimeout("read timed out")
    monkeypatch.setattr(access.requests, "get", slow)
    access.robots_status("https://slow.example/")
    assert access.robots_problem("https://slow.example/").startswith("no answer within ")


def test_verify_writes_the_precise_cause_in_its_trail(monkeypatch):
    monkeypatch.setattr(verify.web, "robots_status", lambda url: verify.web.ALLOWED)
    monkeypatch.setattr(verify, "render_page_with_reason",
                        lambda url: (None, "connection closed by the site (bot protection?)"))
    outcome, url, trail = verify.verify("Nespresso", "https://nespresso.com/")
    assert outcome == "retry" and trail[-1]["reason"] == \
        "page failed to load: connection closed by the site (bot protection?)"
    monkeypatch.setattr(verify.web, "robots_status", lambda url: verify.web.ERROR)
    monkeypatch.setattr(verify.web, "robots_problem", lambda url: "site unreachable, network unreachable")
    _, _, trail = verify.verify("Nestlé", "https://www.nestle.ch/")
    assert trail[-1]["reason"] == "robots.txt unreadable (site unreachable, network unreachable): not opened, by caution"
