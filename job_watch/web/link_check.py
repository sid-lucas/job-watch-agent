"""Is the page of an offer still there? General rules, never a rule of one site or platform; robots.txt
first, the honest user agent, no protection worked around.

1. One HTTP request (no browser):
   - closed: 404 or 410; a redirection to a generic page (the home page of the site, or the job list of
     the company); a clear text that the offer or the page is gone (EXPIRED: "no longer available",
     "the page you are looking for doesn't exist", "plus disponible", "nicht mehr verfügbar"... in EN,
     FR, DE, IT; scripts and styles left out);
   - unknown, nothing changes: forbidden by robots.txt, 401 / 403 / 429 (often a bot protection),
     another error, no answer, the site unreachable;
   - ok: the page holds a schema.org JobPosting (structured data of a live offer), or enough text.
2. An ambiguous answer: 200, no JobPosting, less than MIN_TEXT_CHARS of visible text (a page built by
   JavaScript: the raw answer is the same skeleton for a live offer and a removed one). The page is
   opened in the headless browser of the app (web/browser.PageRenderer: robots.txt checked again, no
   click) and the same rules apply to the text shown and the final URL; a page still nearly empty, or
   a browser failure, is unknown.
A batch of checks shares one browser (check_link(..., renderer=)), launched only when a link needs it.
"""
import re
import unicodedata
from typing import Literal
from urllib.parse import urlsplit

import requests
from pydantic import BaseModel

from job_watch import config
from job_watch.web import access as web
from job_watch.web.browser import PageRenderer

LINK_TIMEOUT = 15           # seconds
MIN_TEXT_CHARS = 200        # less visible text in a raw answer without JobPosting: rendered in the browser
# Words of a page saying the offer or the page is gone (folded: no case, no accents; ' or ’)
EXPIRED = re.compile(
    r"no longer (?:available|accepting applications|open|active)|this (?:job|position|vacancy|offer) "
    r"(?:has expired|is closed|has been filled|is no longer)|job (?:has )?expired|position (?:has been )?filled|"
    r"page (?:you are|you're|you’re) looking for (?:doesn['’]t|does not|no longer) exists?|page not found|"
    r"(?:offre|annonce|poste) (?:a )?expire|(?:offre|annonce|poste)[^.]{0,30}n['’]est plus (?:disponible|active)|"
    r"plus disponible|page (?:n['’]existe (?:pas|plus)|introuvable)|"
    r"nicht mehr (?:verfugbar|aktiv|ausgeschrieben|online)|bereits besetzt|"
    r"seite (?:existiert nicht|existiert nicht mehr|wurde nicht gefunden|nicht gefunden)|"
    r"non e piu disponibile|annuncio scaduto|pagina non (?:esiste|trovata)")
JOB_POSTING = re.compile(r"""["']@type["']\s*:\s*\[?\s*["']JobPosting["']|itemtype=["']https?://schema\.org/JobPosting""")


class LinkCheck(BaseModel):
    result: Literal["ok", "closed", "unknown"]
    note: str = ""


def _folded(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _path(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}"


def _generic(url: str, final: str, list_url: str) -> bool:
    """Sent from url to the home page of the site or to the job list of the company."""
    if _path(final) == _path(url):
        return False
    return _path(final) == urlsplit(final).netloc.lower().removeprefix("www.") or bool(list_url and _path(final) == _path(list_url))


def visible_text(html: str) -> str:
    """The text of a raw page, scripts and styles left out, spaces collapsed."""
    text = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>|<[^>]+>", " ", html or "",
                  flags=re.S | re.I)
    return " ".join(text.split())


def expired_words(html: str) -> str:
    """The words of a raw page saying the offer is closed, or ""."""
    return gone_words(visible_text(html))


def gone_words(text: str) -> str:
    """The words of a text saying the offer or the page is gone, or ""."""
    found = EXPIRED.search(_folded(" ".join(text.split())))
    return found.group(0) if found else ""


def check_link(url: str, list_url: str = "", renderer: PageRenderer | None = None) -> LinkCheck:
    """The page of an offer checked once (see the module docstring); list_url: the job list of its
    company, a redirection to it means the offer is gone; renderer: the browser of a batch (else one
    is opened for this link if it needs it, and closed after)."""
    if not url.startswith(("http://", "https://")):
        return LinkCheck(result="unknown", note="no link to check")
    status = web.robots_status(url)
    if status == web.DISALLOWED:
        return LinkCheck(result="unknown", note="forbidden by robots.txt or blocked domain")
    if status == web.ERROR:
        return LinkCheck(result="unknown", note=f"robots.txt unreadable ({web.robots_problem(url) or 'unknown cause'})")
    try:
        response = requests.get(url, headers={"User-Agent": config.USER_AGENT}, timeout=LINK_TIMEOUT)
    except requests.RequestException as error:
        return LinkCheck(result="unknown", note=web.request_problem(error, LINK_TIMEOUT))
    if response.status_code in (404, 410):
        return LinkCheck(result="closed", note=f"HTTP {response.status_code}")
    if response.status_code in (401, 403, 429):
        return LinkCheck(result="unknown", note=f"HTTP {response.status_code} (bot protection?)")
    if response.status_code >= 400:
        return LinkCheck(result="unknown", note=f"HTTP {response.status_code}")
    if response.history and _generic(url, response.url, list_url):
        return LinkCheck(result="closed", note=f"redirected to a generic page ({response.url[:80]})")
    found = expired_words(response.text)
    if found:
        return LinkCheck(result="closed", note=f"the page says: {found!r}")
    if JOB_POSTING.search(response.text or ""):
        return LinkCheck(result="ok", note=f"HTTP {response.status_code}, job posting data")
    if len(visible_text(response.text)) >= MIN_TEXT_CHARS:
        return LinkCheck(result="ok", note=f"HTTP {response.status_code}")
    if renderer is not None:
        return _rendered(url, list_url, renderer)
    with PageRenderer() as own:
        return _rendered(url, list_url, own)


def _rendered(url: str, list_url: str, renderer: PageRenderer) -> LinkCheck:
    """An ambiguous raw answer: the page as the browser shows it, the same rules."""
    page, why = renderer.render(url)
    if page is None:
        return LinkCheck(result="unknown", note=f"empty page, browser: {why}")
    if _generic(url, page["url"], list_url):
        return LinkCheck(result="closed", note=f"redirected to a generic page in the browser ({page['url'][:80]})")
    found = gone_words(page["text"])
    if found:
        return LinkCheck(result="closed", note=f"the page shows: {found!r}")
    if len(" ".join(page["text"].split())) < MIN_TEXT_CHARS:
        return LinkCheck(result="unknown", note="page still nearly empty in the browser")
    return LinkCheck(result="ok", note="HTTP 200, shown in the browser")
