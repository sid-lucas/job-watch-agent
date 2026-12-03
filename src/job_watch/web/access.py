from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from job_watch import config

ALLOWED, DISALLOWED, ERROR = "allowed", "disallowed", "error"

# robots.txt parsed per site during a run; failed downloads are not cached, so they are retried
_robots_cache: dict[str, RobotFileParser] = {}
# why the robots.txt of a site could not be read, the last time (shown to the user)
_robots_problems: dict[str, str] = {}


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


def robots_problem(url: str) -> str:
    """Why the robots.txt of this URL's site could not be read (empty when it could)."""
    parts = urlsplit(url)
    return _robots_problems.get(f"{parts.scheme}://{parts.netloc}", "")


def _load_robots(base_url: str) -> RobotFileParser | None:
    """Return the parsed robots.txt of a site, or None if it could not be read."""
    if base_url in _robots_cache:
        return _robots_cache[base_url]
    try:                                         # redirects are followed (requests does by default)
        response = requests.get(f"{base_url}/robots.txt", headers={"User-Agent": config.USER_AGENT},
                                timeout=config.ROBOTS_TIMEOUT)
    except requests.RequestException as error:
        _robots_problems[base_url] = request_problem(error, config.ROBOTS_TIMEOUT)
        return None                              # unreachable: unknown, maybe temporary

    robots = RobotFileParser()
    if response.status_code == 404:
        robots.parse([])                         # no robots.txt: everything is allowed
    elif response.ok:
        robots.parse(response.text.splitlines())
    else:
        protection = " (bot protection?)" if response.status_code in (401, 403, 429) else ""
        _robots_problems[base_url] = f"HTTP {response.status_code}{protection}"
        return None                              # other errors: unknown, maybe temporary
    _robots_cache[base_url] = robots
    return robots


def robots_status(url: str) -> str:
    """Return ALLOWED, DISALLOWED (blocked domain or robots.txt rule) or ERROR (robots.txt unreadable)."""
    parts = urlsplit(url)
    domain = parts.netloc.lower()
    if any(domain == d or domain.endswith("." + d) for d in config.BLOCKED_DOMAINS):
        return DISALLOWED

    robots = _load_robots(f"{parts.scheme}://{parts.netloc}")
    if robots is None:
        return ERROR
    return ALLOWED if robots.can_fetch(config.USER_AGENT, url) else DISALLOWED


def can_fetch(url: str) -> bool:
    """Return True only when the URL is explicitly allowed. Errors are treated as not allowed."""
    return robots_status(url) == ALLOWED
