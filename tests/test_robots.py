"""robots.txt reading (web/access.py): the strict reader of the browser session, the cache on disk shared by
every reader, kept 24 h, failures never kept. Fake answers only: no network, no browser."""
import json
from datetime import timedelta

import pytest

from job_watch import config
from job_watch.web import access
from job_watch.web.access import RobotsAnswer, RobotsUnreachable

BASE = "https://jobs.example"
RULES = "User-agent: *\nAllow: /Careers/\nDisallow: /refreshFacet/\nDisallow: /private\n"


@pytest.fixture(autouse=True)
def empty_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(access, "_robots_cache", {})
    monkeypatch.setattr(access, "_robots_problems", {})
    monkeypatch.setattr(config, "ROBOTS_CACHE_PATH", tmp_path / "robots_cache.json")

    def no_request(base_url):
        raise AssertionError("the default reader was used")
    monkeypatch.setattr(access, "read_with_requests", no_request)


def reader(*answers):
    """A reader giving these answers in turn (an exception is raised); .calls counts the requests."""
    def read(base_url):
        assert base_url == BASE
        read.calls += 1
        answer = answers[min(read.calls, len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer
    read.calls = 0
    return read


def test_a_200_plain_text_answer_is_read_and_its_rules_apply():
    read = reader(RobotsAnswer(200, "text/plain;charset=ISO-8859-1", RULES, strict=True))
    assert access.robots_status(f"{BASE}/Careers", read) == access.ALLOWED            # no rule: allowed
    assert access.robots_status(f"{BASE}/Careers/jobs", read) == access.ALLOWED
    assert access.robots_status(f"{BASE}/private/x", read) == access.DISALLOWED
    assert access.robots_status(f"{BASE}/refreshFacet/a", read) == access.DISALLOWED
    assert read.calls == 1 and access.robots_problem(BASE) == ""
    assert access.can_fetch(f"{BASE}/Careers")                                       # the cache: no request


def test_a_404_means_no_robots_txt_everything_allowed():
    read = reader(RobotsAnswer(404, "text/html", "<html>Not found</html>", strict=True))
    assert access.robots_status(f"{BASE}/private/x", read) == access.ALLOWED


@pytest.mark.parametrize("answer, problem", [
    (RobotsAnswer(429, "text/html", "<!DOCTYPE html><title>Just a moment...</title>", challenge=True, strict=True),
     "HTTP 429, bot protection?"),
    (RobotsAnswer(200, "text/html", "<html><body>Challenge</body></html>", challenge=True, strict=True),
     "HTTP 200, bot protection?"),
    (RobotsAnswer(200, "text/html; charset=UTF-8", "<!doctype html><p>Home</p>", strict=True),
     "an HTML page instead of robots.txt"),
    (RobotsAnswer(200, "", "\n <!DOCTYPE html><html>...", strict=True), "an HTML page instead of robots.txt"),
    (RobotsAnswer(403, "text/plain", "Forbidden", strict=True), "HTTP 403, bot protection?"),
    (RobotsAnswer(503, "text/plain", "", strict=True), "HTTP 503"),
    (RobotsAnswer(204, "text/plain", "", strict=True), "HTTP 204"),
    (RobotsUnreachable("no answer within 30 s"), "no answer within 30 s"),
])
def test_a_challenge_an_html_page_an_error_or_no_answer_is_unreadable_and_never_kept(answer, problem):
    read = reader(answer, RobotsAnswer(200, "text/plain", RULES, strict=True))
    assert access.robots_status(f"{BASE}/Careers", read) == access.ERROR
    assert access.robots_problem(f"{BASE}/Careers") == problem
    assert not config.ROBOTS_CACHE_PATH.exists()                                     # failures are not kept
    assert access.robots_status(f"{BASE}/Careers", read) == access.ALLOWED and read.calls == 2   # read again
    assert access.robots_problem(BASE) == ""


def test_a_robots_txt_read_is_kept_on_disk_24_h_for_every_reader_then_read_again(monkeypatch):
    now = access._now()
    read = reader(RobotsAnswer(200, "text/plain", RULES, strict=True),
                  RobotsAnswer(200, "text/plain", "User-agent: *\nDisallow: /\n", strict=True))
    assert access.robots_status(f"{BASE}/Careers", read) == access.ALLOWED
    kept = json.loads(config.ROBOTS_CACHE_PATH.read_text())
    assert kept["version"] == 1 and kept["sites"][BASE]["rules"] == RULES
    monkeypatch.setattr(access, "_robots_cache", {})                                # a new run: from the disk
    monkeypatch.setattr(access, "_now", lambda: now + timedelta(hours=23))
    assert access.can_fetch(f"{BASE}/Careers") and not access.can_fetch(f"{BASE}/private/x")   # default reader unused
    assert read.calls == 1
    monkeypatch.setattr(access, "_now", lambda: now + timedelta(hours=25))           # expired: memory and disk
    assert access.robots_status(f"{BASE}/Careers", read) == access.DISALLOWED and read.calls == 2
    assert json.loads(config.ROBOTS_CACHE_PATH.read_text())["sites"][BASE]["rules"].endswith("Disallow: /\n")


def test_an_unreadable_cache_file_is_read_again_and_a_blocked_domain_needs_no_robots_txt(monkeypatch):
    config.ROBOTS_CACHE_PATH.write_text("{broken", encoding="utf-8")
    read = reader(RobotsAnswer(200, "text/plain", RULES, strict=True))
    assert access.robots_status(f"{BASE}/Careers", read) == access.ALLOWED and read.calls == 1
    monkeypatch.setattr(config, "BLOCKED_DOMAINS", ["jobs.example"])
    monkeypatch.setattr(access, "_robots_cache", {})
    assert access.blocked_domain(f"{BASE}/Careers") and access.robots_status(f"{BASE}/Careers", read) == access.DISALLOWED
    assert read.calls == 1


def test_the_default_reader_keeps_its_lenient_rules():
    """The reader of the other users (link checks, add a company): a 200 is read as before, a challenge is not."""
    assert access.rules_of(RobotsAnswer(200, "text/html", "<html>home</html>")) == ("<html>home</html>", "")
    assert access.rules_of(RobotsAnswer(429, "text/html", "<html>", challenge=True)) == (None, "HTTP 429, bot protection?")
    assert access.rules_of(RobotsAnswer(500, "text/plain", "")) == (None, "HTTP 500")
