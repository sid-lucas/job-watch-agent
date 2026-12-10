"""Helpers shared by the tests of the terminal app (fake runs, Pilot helpers, footers)."""
import asyncio
import json
import re

from job_watch import config
from job_watch.offers import storage
from job_watch.tui import data as tui_data
from job_watch.tui import tabs as tui_tabs
from job_watch.tui import generate as tui_generate
from job_watch.tui.app import JobWatchApp
from job_watch.tui.table import tone


def _offer(key, company, score, fetched, status="new", source="career_site"):
    return {"company": company, "key": key, "link": "https://x.ch/1", "title": f"Job [{key}]", "location": "Geneva",
            "source": source, "fetched": fetched, "score": score, "status": status, "reasons": []}


def _all_themes() -> list[str]:
    async def names():
        app = JobWatchApp()
        async with app.run_test():
            return sorted(app.available_themes)
    return asyncio.run(names())


def active_tab(app) -> str:
    """The mode of the tab marked active in the bar of the screen shown; exactly one is marked, in the
    accent color and underlined, the others not."""
    labels = list(app.screen.query_one(tui_tabs.TabBar).query(tui_tabs.TabLabel))
    assert [str(label.render()) for label in labels] == ["[1] Home", "[2] Offers", "[3] Collect", "[4] Match", "[5] Generate"]
    marked = [label for label in labels if label.has_class("-active")]
    assert len(marked) == 1
    for label in labels:
        assert bool(label.styles.text_style.underline) is (label in marked)
    return marked[0].mode


def _fake_match(gate=None):
    """Stands for match_with_profile: 5 log lines and a reporter line per offer, a match for the first
    offer (with a blocking gap), no ad text for the others; gate(index) may hold an offer."""
    from job_watch import report
    from job_watch.matching.compare import Matching, Score
    from job_watch.matching.run import OfferRun

    def run(offers, log, on_start, on_done, stop, on_requirements):
        runs = []
        for index, offer in enumerate(offers):
            if stop():
                break
            on_start(index, offer)
            for number in range(5):
                log(f"line {index}.{number}")
            report.say("          LLM error (all models), attempt 1/2: overloaded")
            if gate:
                gate(index)
            on_requirements(index, OfferRun(offer=offer, status="requirements_only"))
            done = OfferRun(offer=offer, status="no_text") if index else OfferRun(
                offer=offer, status="matched", match_seconds=3,
                matching=Matching(results=[], score=Score(percent=72, blocking=["German B2: missing"]), model="m"))
            runs.append(done)
            on_done(index, done)
        return runs
    return run


async def _match(app, pilot):
    await pilot.press("4")
    await pilot.pause()
    return app.screen


async def _collect(app, pilot):
    await pilot.press("3")
    await pilot.pause()
    return app.screen


def _fake_graph(gate=None):
    """Stands for build_graph(): an RSS feed, two companies (the second fails), the criteria and the
    save, with reporter lines; the companies left are skipped when stop() says so, the rest still runs."""
    from types import SimpleNamespace
    from job_watch import report
    seen = {}

    def invoke(state):
        seen.update(state)
        on_step = state["on_step"]
        if "rss" in state["sources"]:
            on_step("rss:jobs", "RSS jobs", "running", "reading the feed...")
            on_step("rss:jobs", "RSS jobs", "done", "10 offers",
                    {"listed": 10, "known": 10, "filtered": {}, "deferred": 0, "to_store": 0})
        for company, fails in (("Bank", False), ("Watch", True)):
            if "career_sites" not in state["sources"] or state["stop"]():
                break
            on_step(f"site:{company}", company, "running", "reading the job list...")
            report.say(f"  [1/2] {company}: https://x.ch")
            if gate:
                gate(company)
            if fails:
                on_step(f"site:{company}", company, "failed", "RuntimeError: no job list")
            else:
                on_step(f"site:{company}", company, "done", "13 listed, 13 new, 2 kept, 2 detailed",
                        {"listed": 13, "known": 0, "filtered": {"domain": 11, "criteria": 0}, "deferred": 0,
                         "to_store": 2})
        for key, label in (("score", "Criteria"), ("save", "Save")):
            on_step(key, label, "running", "")
            on_step(key, label, "done", "")
        known = [{"company": "Old", "key": f"k{i}", "source": "jobs", "status": "new"} for i in range(10)]
        return {"new_offers": [("Bank", "a"), ("Bank", "b")],
                "offers": [{"company": "Bank", "key": "a", "source": "career_site", "status": "new"},
                           {"company": "Bank", "key": "b", "source": "career_site", "status": "rejected"}, *known]}
    return SimpleNamespace(invoke=invoke), seen


def has_color(app, widget, name: str) -> bool:
    """Whether a part of the widget's text has this theme color (written as hex or rgb)."""
    from textual.color import Color
    wanted = Color.parse(tone(app, name))
    for span in widget.render().spans:
        for word in str(span.style).replace("rgb(", " rgb(").split(" "):
            try:
                if word and Color.parse(word) == wanted:
                    return True
            except Exception:
                continue
    return False


def _proposal(name, site, listed_as=None, status="likely", parent=""):
    from job_watch.registry.identify import Proposal
    return Proposal(name=name, description=f"{name} makes things in Geneva.", website=site, website_status=status,
                    source=f"https://www.{site or 'example.org'}/about", listed_as=listed_as, parent_group=parent)


def _fake_identify(monkeypatch, *answers):
    """Stands for registry.identify.identify: the given Identified, one per call; the requests asked."""
    from job_watch.tui import add_company
    asked = []

    def identify(request, registry, on_stage=None):
        asked.append(request)
        on_stage("Searching the web…")
        return answers[min(len(asked), len(answers)) - 1]
    monkeypatch.setattr(add_company, "identify", identify)
    return asked


async def _add_form(app, pilot):
    from job_watch.tui.add_company import AddCompanyScreen
    await _collect(app, pilot)
    await pilot.press("n")
    await pilot.pause()
    assert isinstance(app.screen, AddCompanyScreen)
    return app.screen


async def _submit(app, pilot, name, context=""):
    from textual.widgets import Input
    screen = app.screen
    screen.query_one("#add-name", Input).value = name
    screen.query_one("#add-context", Input).value = context
    screen.query_one("#add-name", Input).focus()
    await pilot.press("enter")
    await app.workers.wait_for_complete()
    await pilot.pause()
    return str(screen.query_one("#add-result").render()), str(screen.query_one("#add-usage").render())


def _fake_careers(monkeypatch, *pages):
    """Stands for registry.careers.find_careers_page: the given CareersPage, one per call; the proposals asked."""
    from job_watch.tui import add_company
    asked = []

    def find(proposal, on_stage=None):
        asked.append(proposal)
        on_stage("checking the site…")
        return pages[min(len(asked), len(pages)) - 1]
    monkeypatch.setattr(add_company, "find_careers_page", find)
    return asked


def _page(url, owner="company", serper=0, pages=2, reason="a job list"):
    from job_watch.registry.careers import CareersPage
    return CareersPage(url=url, owner=owner, reason=reason, serper_requests=serper, pages=pages,
                       trail=[{"url": url, "page_type": "job_list", "owner": "yes", "reason": reason}])


async def _settled(app, pilot):
    """Wait for the worker threads of the form (identification, then careers page)."""
    screen = app.screen
    for _ in range(200):
        await app.workers.wait_for_complete()
        await pilot.pause()
        if getattr(screen, "state", "") != "busy":
            break
    return str(screen.query_one("#add-result").render()), str(screen.query_one("#add-usage").render())


async def _ask(app, pilot, name, context=""):
    from textual.widgets import Input
    screen = app.screen
    screen.query_one("#add-name", Input).value = name
    screen.query_one("#add-context", Input).value = context
    screen.query_one("#add-name", Input).focus()
    await pilot.press("enter")
    return await _settled(app, pilot)


def _question(screen) -> str:
    line = screen.query_one("#add-question")
    return str(line.render()) if line.display else ""


def _registry():
    return json.loads(config.REGISTRY_PATH.read_text())


def _waits_for_a_key(screen) -> bool:
    """A question waits: the fields are disabled and have no focus (the answer is never typed)."""
    from textual.widgets import Input
    return screen.focused is None and all(field.disabled for field in screen.query(Input))


LONG_LINK = "https://bank.example/careers/jobs/" + "senior-python-engineer-security-platform-" * 3 + "geneva?ref=1234567890"


def _matched(monkeypatch, tmp_path):
    """Two offers, the first matched by the real path with fake models (requirements and proofs stored)."""
    from job_watch import llm
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers
    from tests.test_matching_compare import Clients
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)        # 1 must requirement: a percent shown
    storage.save_offers([_offer("a", "Bank", 90, "2026-11-30") | {"domain": "Technology/IT",   # kept: not scored yet
        "description": "About you. Strong Python skills. German is a plus.", "link": LONG_LINK,
        "reasons": ["SOC (+25): 'security platform'", "Is the main workplace in Geneva? (+15): 'Geneva'"]},
        _offer("b", "Watch", 50, "2026-11-29")])
    match_offers(storage.kept_offers()[:1], read_profile())


def _actions(screen) -> str:
    return str(screen.query_one("#detail-actions").render())


def _queue(monkeypatch, gate=None):
    """Four offers ticked: ready, already written, the CV only written, not matched; a fake writing."""
    import threading
    from job_watch.application.document import Generated
    from job_watch.application.run import Generation
    ids = {r.title: r.id for r in tui_data.offer_rows()}                       # Job [b], [c], [a]
    items = [tui_data.QueueItem(id=ids["Job [b]"], company="Bank", title="Job [b]", matched=True),
             tui_data.QueueItem(id=ids["Job [c]"], company="Watch", title="Job [c]", matched=True,
                                generated=Generated(folder="f", cv=True, letter=True)),
             tui_data.QueueItem(id=ids["Job [a]"], company="Bank", title="Job [a]", matched=True,
                                generated=Generated(folder="f", cv=True)),
             tui_data.QueueItem(id=99, company="Lab", title="Job [z]", matched=False)]
    monkeypatch.setattr(tui_generate, "queue_items", lambda selection: [i for i in items if i.id in selection or i.id == 99])
    written = []

    def generate(offer_id, what, log=None, on_stage=None):
        written.append((offer_id, what))
        log(f"writing {what}")
        if gate:
            gate(offer_id)
        return Generation(folder="f", holes=1 if what == "letter" else 0)
    monkeypatch.setattr(tui_generate, "generate_documents", generate)
    return ids, written


def _fake_links(monkeypatch, closed_first=1):
    """matching.links.check_link faked: the first closed_first calls find the page gone, the others working."""
    from job_watch.matching import links
    from job_watch.web.link_check import LinkCheck
    calls = []

    def check(url, list_url="", renderer=None):
        calls.append(url)
        return LinkCheck(result="closed", note="HTTP 404") if len(calls) <= closed_first else LinkCheck(result="ok", note="HTTP 200")
    monkeypatch.setattr(links, "check_link", check)
    return calls


def _rows(table):
    return [(str(table.get_row_at(i)[0]).strip(), str(table.get_row_at(i)[2]), str(table.get_row_at(i)[4]))
            for i in range(table.row_count)]


def _count_builds(monkeypatch):
    from job_watch.tui import table as table_module
    builds = []
    real = table_module.OfferTable.show
    monkeypatch.setattr(table_module.OfferTable, "show", lambda self, *a, **k: builds.append(1) or real(self, *a, **k))
    return builds


KEY_FORMAT = re.compile(r"\[([a-zA-Z0-9?/]|[A-Z]+(\+[A-Z0-9]+)*)\]")


def _footer(screen) -> list[tuple[str, bool]]:
    """The keys of a footer as drawn ("[h] Hide/restore"), and whether each one is greyed; the keys of a
    group as one entry ("[v][t][b] CV, letter, both", greyed when all of them are)."""
    from textual.widgets import Footer
    from textual.widgets._footer import FooterKey, FooterLabel, KeyGroup
    shown, group = [], []
    for widget in screen.query_one(Footer).children:
        if isinstance(widget, KeyGroup):
            group = list(widget.query(FooterKey))
        elif isinstance(widget, FooterLabel):
            shown.append(("".join(str(key.render()).strip() for key in group) + f" {widget.render()}".rstrip(),
                          all(key.has_class("-disabled") for key in group)))
        elif isinstance(widget, FooterKey):
            shown.append((str(widget.render()).strip(), widget.has_class("-disabled")))
    return shown


def _check_footer(screen) -> list[tuple[str, bool]]:
    keys = _footer(screen)
    assert keys, f"no footer on {type(screen).__name__}"
    for text, _greyed in keys:
        shown_key, _, action = text.partition(" ")
        assert all(KEY_FORMAT.fullmatch(key) for key in re.findall(r"\[[^\]]*\]", shown_key)), text
        assert "".join(re.findall(r"\[[^\]]*\]", shown_key)) == shown_key and action and action[0].isupper(), text
        assert "^" not in text and "⏎" not in text and "escape" not in text, text
    assert keys[-1] == ("[CTRL+P] Settings", False)                             # the palette, at the right
    return keys


async def _set_filter(pilot, app, **values) -> None:
    """[f] in the Offers tab, the Display panel set to these filters (the others by default; the offers per
    company and the sort kept), applied with Enter."""
    from job_watch.tui.display import DisplayScreen
    from job_watch.tui.offer_view import OfferFilter
    await pilot.press("f")
    await pilot.pause()
    assert isinstance(app.screen, DisplayScreen)
    app.screen.show(app.screen.current.model_copy(update={"filter": OfferFilter(**values)}))
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


def _flat() -> None:
    """The Offers tab saved with every offer shown (All per company), sorted by match: the tests of other
    features keep one row per offer."""
    from job_watch.tui.offer_view import OffersView, save_view
    save_view(OffersView(per_company=None))


EVERY_STATUS = ["new", "seen", "dismissed", "closed"]


# How long a fake worker of a test holds its thread at most: a safety limit only (the test releases it), long
# enough for a slow machine, so that no test depends on the speed of the machine
GATE_SECONDS = 30


async def _wait_until(pilot, condition, seconds: float = GATE_SECONDS) -> bool:
    """Pause until condition() is true, at most seconds; whether it is (assert it: a test never hangs, and
    says what it waited for).
    For a thread that outlives its worker: a worker of a screen closed meanwhile is cancelled and left out of
    app.workers, so wait_for_complete does not wait for its thread."""
    import time
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        await pilot.pause(0.02)
    return bool(condition())


async def _frames(pilot, read, seconds: float = GATE_SECONDS) -> set[str]:
    """The values read (e.g. the frames of a loading indicator) until two differ, at most seconds."""
    seen: set[str] = set()
    await _wait_until(pilot, lambda: seen.add(read()) or len(seen) > 1, seconds)
    return seen
