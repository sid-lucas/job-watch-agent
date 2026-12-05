"""Headless browser access: render a page (JavaScript included), get its text and links."""
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from job_watch import config, stopping
from job_watch.web import access as web

LOAD_WAIT_MS = 15000        # max wait for the "load" event; heavy pages that never fire it are used as they are
RENDER_WAIT_MS = 3000       # extra time for JavaScript to build the page after load
PAGE_TIMEOUT_MS = 30000

LINKS_JS = "els => els.map(e => ({text: (e.innerText || '').trim(), url: e.href}))"
FRAMES_JS = "els => els.map(e => ({text: 'iframe', url: e.src}))"


# Browser errors in plain words: a connection closed at once is the usual answer of a bot protection to
# a headless browser (it is accepted as it is, never worked around)
BROWSER_ERRORS = (
    (("ERR_HTTP2_PROTOCOL_ERROR", "ERR_CONNECTION_RESET", "ERR_EMPTY_RESPONSE", "ERR_CONNECTION_CLOSED"),
     "connection closed by the site (bot protection?)"),
    (("ERR_NAME_NOT_RESOLVED",), "unknown domain"),
    (("ERR_ADDRESS_UNREACHABLE", "ERR_INTERNET_DISCONNECTED", "ERR_NETWORK_ACCESS_DENIED"), "site unreachable"),
    (("ERR_CONNECTION_REFUSED",), "site unreachable, connection refused"),
    (("ERR_CONNECTION_TIMED_OUT", "ERR_TIMED_OUT"), "no answer"),
    (("ERR_CERT_", "ERR_SSL_"), "secure connection failed"),
    (("ERR_TOO_MANY_REDIRECTS",), "too many redirects"),
)


def browser_problem(error: Exception) -> str:
    text = str(error)
    if isinstance(error, PlaywrightTimeoutError):
        return f"no answer within {PAGE_TIMEOUT_MS // 1000} s"
    for codes, words in BROWSER_ERRORS:
        if any(code in text for code in codes):
            return words
    first = text.splitlines()[0] if text else type(error).__name__
    return f"browser error ({first[:80]})"


def http_problem(status: int) -> str:
    protection = " (bot protection?)" if status in (401, 403, 429) else ""
    return f"HTTP {status}{protection}"


def render_page(url: str, max_chars: int = config.MAX_PAGE_CHARS) -> dict | None:
    """Render a page and return {url, text, links}, or None if forbidden or failed.

    url is the final URL after redirects; links are {text, url} with absolute URLs.
    """
    return render_page_with_reason(url, max_chars)[0]


def render_page_with_reason(url: str, max_chars: int = config.MAX_PAGE_CHARS) -> tuple[dict | None, str]:
    """render_page, and why it failed ("" when it worked): forbidden by robots.txt (or its cause when it
    could not be read), an HTTP error status, or the browser error in plain words."""
    with PageRenderer() as renderer:
        return renderer.render(url, max_chars)


class PageRenderer:
    """One headless browser kept open for a batch of pages, used as a context manager: launched at the
    first page that needs it (never when none does), closed at the end of the block, also when it stops
    early or fails. Each page gets its own new context (no state shared between pages), closed after it.
    Used from one thread only (Playwright's sync API)."""

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self.launches = 0                       # browsers launched (1 at most per block)

    def __enter__(self) -> "PageRenderer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._browser is not None:
            try:
                self._browser.close()
            except PlaywrightError:
                pass
        if self._playwright is not None:
            self._playwright.stop()
        self._browser = self._playwright = None

    def render(self, url: str, max_chars: int = config.MAX_PAGE_CHARS) -> tuple[dict | None, str]:
        """One page rendered: ({url, text, links}, "") or (None, why): forbidden by robots.txt (checked
        before the browser is launched), an HTTP error status, or the browser error in plain words."""
        stopping.check()                            # stop now: no new page
        status = web.robots_status(url)
        if status == web.DISALLOWED:
            return None, "forbidden by robots.txt or blocked domain"
        if status == web.ERROR:
            return None, f"robots.txt unreadable ({web.robots_problem(url) or 'unknown cause'}): not opened, by caution"
        page = None
        try:
            if self._browser is None:
                self._playwright = sync_playwright().start()
                self._browser = self._playwright.chromium.launch(headless=True)
                self.launches += 1
            page = self._browser.new_page(user_agent=config.USER_AGENT)
            # "load" waits for every resource and can time out on heavy pages that are already usable
            response = page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            if response is not None and response.status >= 400:
                return None, http_problem(response.status)
            try:
                page.wait_for_load_state("load", timeout=LOAD_WAIT_MS)
            except PlaywrightTimeoutError:
                pass    # page already usable (e.g. Oracle EU cloud never fires "load")
            page.wait_for_timeout(RENDER_WAIT_MS)
            final_url = page.url
            text = page.inner_text("body")
            links = page.eval_on_selector_all("a[href]", LINKS_JS)
            frames = page.eval_on_selector_all("iframe[src]", FRAMES_JS)
        except PlaywrightError as error:
            return None, browser_problem(error)
        finally:
            if page is not None:
                try:
                    page.close()
                except PlaywrightError:
                    pass

        # Keep web links only, without duplicates, in page order
        seen, unique_links = set(), []
        for link in links + frames:
            if link["url"].startswith(("http://", "https://")) and link["url"] not in seen:
                seen.add(link["url"])
                unique_links.append({"text": link["text"][:100], "url": link["url"]})
        return {"url": final_url, "text": text[:max_chars], "links": unique_links}, ""


def page_links(url: str) -> list[str]:
    """Return the absolute URLs of the links and iframes of a rendered page."""
    page = render_page(url)
    return [link["url"] for link in page["links"]] if page else []