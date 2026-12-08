"""robots.txt and blocked domains: whether a URL may be fetched.

A robots.txt is read by a reader: by default one GET with requests and the honest user agent; the list agent
session passes its own, which reads it through its browser context, the client that then reads the pages
(web/session.py). Both use the same honest user agent, never wait for, click or solve a challenge.
The browser reader is strict: only a 200 answer whose body is plain text counts as read, a 404 means no
robots.txt (everything allowed); an HTML page (a challenge, an error page), another status or no answer is
an error. An error means not allowed.

A robots.txt read (rules, or a 404) is kept in memory and on disk (config.ROBOTS_CACHE_PATH, public data) for
config.ROBOTS_CACHE_HOURS, shared by every user of this module; failures are never kept, so they are
retried.
"""
import contextlib
import json
import os
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from job_watch import config

ALLOWED, DISALLOWED, ERROR = "allowed", "disallowed", "error"
UNREADABLE = "robots.txt unreadable"            # start of the message of a session refused for that
CHALLENGE = "Cloudflare challenge"              # in the message of a robots.txt or a start page behind a challenge
MAX_ROBOTS_CHARS = 500_000                      # rules kept per site (the usual limit of the crawlers)


class RobotsAnswer(NamedTuple):
    """The answer of a site to the request of its robots.txt."""
    status: int
    content_type: str
    text: str
    challenge: bool = False                     # the answer says it is a bot challenge (cf-mitigated header)
    strict: bool = False                        # only a 200 plain-text body counts (the browser reader)
    final_url: str = ""                         # the URL answered, after the redirects ("" when not known)


class RobotsUnreachable(Exception):
    """No answer to the request of a robots.txt; the message says why, in plain words."""


Reader = Callable[[str], RobotsAnswer]          # base URL ("https://host") -> its answer

# robots.txt read per site: (parsed rules, when read); failures are not kept, so they are retried
_robots_cache: dict[str, tuple[RobotFileParser, datetime]] = {}
# why the robots.txt of a site could not be read, the last time (shown to the user)
_robots_problems: dict[str, str] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def request_problem(error: requests.RequestException, timeout: float) -> str:
    """A failed request in plain words (the robots.txt download)."""
    text = str(error)
    if isinstance(error, requests.Timeout):
        return f"no answer within {timeout:.0f} s"
    if "Name or service not known" in text or "nodename nor servname" in text or "getaddrinfo failed" in text:
        return "unknown domain"
    if "Network is unreachable" in text or "No route to host" in text:
        return "site unreachable, network unreachable"
    if "Connection refused" in text:
        return "site unreachable, connection refused"
    if isinstance(error, requests.exceptions.SSLError):
        return "secure connection failed"
    return f"connection failed ({type(error).__name__})"


def _base(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def robots_problem(url: str) -> str:
    """Why the robots.txt of this URL's site could not be read (empty when it could)."""
    return _robots_problems.get(_base(url), "")


def blocked_domain(url: str) -> bool:
    """The URL is on a domain of config.BLOCKED_DOMAINS (or one of its subdomains)."""
    domain = urlsplit(url).netloc.lower()
    return any(domain == d or domain.endswith("." + d) for d in config.BLOCKED_DOMAINS)


def read_with_requests(base_url: str) -> RobotsAnswer:
    """The default reader: one GET, redirects followed (requests does by default)."""
    try:
        response = requests.get(f"{base_url}/robots.txt", headers={"User-Agent": config.USER_AGENT},
                                timeout=config.ROBOTS_TIMEOUT)
    except requests.RequestException as error:
        raise RobotsUnreachable(request_problem(error, config.ROBOTS_TIMEOUT)) from error
    return RobotsAnswer(response.status_code, response.headers.get("content-type", ""), response.text,
                        challenge="cf-mitigated" in response.headers, final_url=response.url)


def looks_like_html(answer: RobotsAnswer) -> bool:
    start = answer.text.lstrip()[:1000].lower()
    return "html" in answer.content_type.lower() or start.startswith(("<!doctype", "<html")) or "<html" in start


def redirected_away(answer: RobotsAnswer) -> bool:
    """The request of /robots.txt ended on another path (the home page of the site...): no robots.txt there."""
    return bool(answer.final_url) and urlsplit(answer.final_url).path != "/robots.txt"


def _seen(answer: RobotsAnswer) -> str:
    """What was answered, for the messages: "HTTP 200, text/html, https://host/robots.txt"."""
    return ", ".join(part for part in (f"HTTP {answer.status}", answer.content_type or "no content type",
                                       answer.final_url) if part)


def rules_of(answer: RobotsAnswer) -> tuple[str | None, str]:
    """(the rules, "" for none; None when not read, why). A 404, or a redirect to another path (RFC 9309):
    no robots.txt, everything allowed. A challenge is never read as rules."""
    protection = ", bot protection?" if answer.status in (401, 403, 429) or answer.challenge else ""
    if answer.challenge:
        return None, f"{CHALLENGE}, HTTP {answer.status}"
    if answer.status == 404:
        return "", ""
    if answer.strict:
        if redirected_away(answer) and answer.status < 400:
            return "", ""
        if answer.status != 200:
            return None, f"{_seen(answer)}{protection}"
        if looks_like_html(answer):
            return None, f"an HTML page instead of robots.txt: {_seen(answer)}"
        return answer.text, ""
    if answer.status < 400:
        return answer.text, ""
    return None, f"HTTP {answer.status}{protection}"


def _parsed(rules: str) -> RobotFileParser:
    robots = RobotFileParser()
    robots.parse(rules.splitlines())
    return robots


def _fresh(read_at: datetime) -> bool:
    return _now() - read_at < timedelta(hours=config.ROBOTS_CACHE_HOURS)


def _disk_cache() -> dict:
    """{base URL: {"read_at": ISO time, "rules": text}}; empty when missing or unreadable."""
    try:
        found = json.loads(config.ROBOTS_CACHE_PATH.read_text(encoding="utf-8"))
        sites = found.get("sites") if isinstance(found, dict) else None
    except (OSError, ValueError):
        return {}
    return sites if isinstance(sites, dict) else {}


def _from_disk(base_url: str) -> tuple[RobotFileParser, datetime] | None:
    entry = _disk_cache().get(base_url)
    try:
        read_at = datetime.fromisoformat(entry["read_at"])
        rules = entry["rules"]
    except (TypeError, KeyError, ValueError):
        return None
    if not isinstance(rules, str) or read_at.tzinfo is None or not _fresh(read_at):
        return None
    return _parsed(rules), read_at


def _keep(base_url: str, rules: str, read_at: datetime) -> None:
    """Write the rules of a site to the disk cache (the expired entries dropped), replaced at once."""
    sites = {base: entry for base, entry in _disk_cache().items() if isinstance(entry, dict)
             and isinstance(entry.get("read_at"), str) and _fresh_text(entry["read_at"])}
    sites[base_url] = {"read_at": read_at.isoformat(), "rules": rules}
    path = config.ROBOTS_CACHE_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump({"version": 1, "sites": sites}, file, ensure_ascii=False)
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
    except OSError:
        pass                                    # the memory cache still holds it for this run


def _fresh_text(read_at: str) -> bool:
    try:
        moment = datetime.fromisoformat(read_at)
    except ValueError:
        return False
    return moment.tzinfo is not None and _fresh(moment)


def _load_robots(base_url: str, read: Reader | None = None) -> RobotFileParser | None:
    """The parsed robots.txt of a site (memory, disk, else read), or None if it could not be read."""
    if base_url in _robots_cache and _fresh(_robots_cache[base_url][1]):
        return _robots_cache[base_url][0]
    if (kept := _from_disk(base_url)) is not None:
        _robots_cache[base_url] = kept
        return kept[0]
    try:
        answer = (read or read_with_requests)(base_url)
    except RobotsUnreachable as error:
        _robots_problems[base_url] = str(error)
        return None                              # unreachable: unknown, maybe temporary
    rules, problem = rules_of(answer)
    if rules is None:
        _robots_problems[base_url] = problem
        return None                              # unknown, maybe temporary
    rules, read_at = rules[:MAX_ROBOTS_CHARS], _now()
    _robots_problems.pop(base_url, None)
    _robots_cache[base_url] = (_parsed(rules), read_at)
    _keep(base_url, rules, read_at)
    return _robots_cache[base_url][0]


def robots_status(url: str, read: Reader | None = None) -> str:
    """Return ALLOWED, DISALLOWED (blocked domain or robots.txt rule) or ERROR (robots.txt unreadable).
    read: how to read a robots.txt not cached (default: requests)."""
    if blocked_domain(url):
        return DISALLOWED
    robots = _load_robots(_base(url), read)
    if robots is None:
        return ERROR
    return ALLOWED if robots.can_fetch(config.USER_AGENT, url) else DISALLOWED


def can_fetch(url: str) -> bool:
    """Return True only when the URL is explicitly allowed. Errors are treated as not allowed."""
    return robots_status(url) == ALLOWED
