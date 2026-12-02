"""The tabs that run long tasks, Collect and Match: one task at a time in the whole app, in a worker
thread, with a progress bar, the last 3 lines of the run and a table (the same table as the Offers tab):
the item in progress first, with the loading indicator, then one row per finished item.

- Collect: the collection of scripts/collect.py (RSS feeds, career sites), the sources and the companies
  ticked here (in memory only); one row per feed, company and step; stopped after the current company on request, what was collected is
  still saved. Written to the run journal (public run information), which is closed at its end.
- Generate: the CV, the letter or both of every offer ticked in Offers (Space), one after the other;
  an offer not matched is skipped ("Match first"), an offer whose documents asked are all written is
  skipped ("Already generated"); stopped after the current offer on request. The row of the offer
  being written turns in the Offers table too (app.working).
- Match: the offers waiting to be matched (score of at least MIN_SCORE, not matched yet), best score
  first, compared with the profile (local models only); stopped after the current offer on request. Its lines and results hold personal data: shown here only, never written to the
  run journal.

The reporter lines go to the screen while a task runs (report.echo_to), never to the terminal.
"""
import threading
import time
from collections import deque

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.events import Key
from textual.containers import Horizontal
from textual.widgets import Checkbox, ProgressBar, Static

from job_watch import config, report
from job_watch.matching.run import OfferRun, match_with_profile, waiting_offers
from job_watch.offers.career_sites import registry_companies
from job_watch.offers.graph import build_graph, planned_steps
from job_watch.registry.store import load_registry
from job_watch.tui.add_company import AddCompanyScreen
from job_watch.tui.companies import CompaniesScreen
from job_watch.tui.data import (QueueItem, check_all_links, docs_mark, generate_documents, links_to_check,
                               queue_items, to_make)
from job_watch.tui.table import SPINNER_SECONDS, Column, OfferTable, match_cell, spinner_cell, tone
from job_watch.tui.tabs import TabScreen, blocked_reason

TIME_WIDTH = 5                  # "12m05": the widest time
COLUMNS = [Column("Match"), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
           Column("Time", width=TIME_WIDTH), Column("Note", config.TUI_NOTE_WIDTH)]
GENERATE_COLUMNS = [Column("State"), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
                    Column("Time", width=TIME_WIDTH), Column("Note", config.TUI_SOURCE_NOTE_WIDTH)]       # a long note, as in Collect
WHAT_WORDS = {"cv": "CV", "letter": "Letter", "both": "CV and letter"}
COLLECT_COLUMNS = [Column("State"), Column("Source", config.TUI_COMPANY_WIDTH), Column("Time", width=TIME_WIDTH),
                   Column("Note", config.TUI_SOURCE_NOTE_WIDTH)]
# Steps of a collection after the sources: no row in the table, said on the progress line
AFTER_SOURCES = {"triage": "Triaging new RSS offers…", "score": "Scoring new offers…", "save": "Saving…",
                 "links": "Checking offer links…", "ads": "Fetching missing ad texts…"}
REASONS = {"no_text": "no ad text stored", "no_requirement": "no requirement found in the ad",
           "requirements_only": "requirements only"}


def offer_label(offer: dict) -> str:
    return f"#{offer['id']} {offer['title']} @ {offer['company']}"


def duration(seconds: float) -> Text:
    """"13s", "2m54", "12m05", "1h02": at most TIME_WIDTH characters, right aligned (the column Time is
    at least that wide, so it never cuts a time while it counts)."""
    seconds = round(seconds)
    if seconds < 60:
        text = f"{seconds}s"
    elif seconds < 3600:
        text = f"{seconds // 60}m{seconds % 60:02d}"
    else:
        text = f"{seconds // 3600}h{seconds % 3600 // 60:02d}"
    return Text(f"{text:>{TIME_WIDTH}}", justify="right")


def note(run: OfferRun) -> str:
    """Stored results, blocking gaps (with "!"), or why the offer was not matched."""
    if run.status == "matched":
        parts = ["stored"] if run.matching.reused else []
        if run.matching.score.blocking:
            parts.append("! " + "; ".join(run.matching.score.blocking))
        return "; ".join(parts)
    if run.status == "requirements_failed":
        return f"requirements failed ({run.extraction.failure})"
    if run.status == "comparison_failed":
        return f"comparison failed ({run.matching.failure})"
    return REASONS[run.status]


def result_cells(app, run: OfferRun) -> tuple:
    """One finished offer: the match percent in the colors of the theme, "N req. only" with too few
    must requirements (as the Offers tab)."""
    score = run.matching.score if run.status == "matched" else None
    musts = sum(r.kind == "must" for r in run.extraction.requirements) if score and run.extraction else None
    return (match_cell(app, score.percent if score else None, score.blocking if score else [], musts),
            run.offer["company"], run.offer["title"], duration(run.requirements_seconds + run.match_seconds),
            note(run))


def where_offers_go(counts: dict, stored: tuple[int, int] | None = None) -> str:
    """Where the offers of a source (or of the whole collection) went, in the same words everywhere:
    "13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)".
    filtered out: set aside at the listing, never stored; stored: (scored, rejected), the new offers
    stored with their verdict (scored: kept with a score), None before the save ("new to score")."""
    parts = [f"{counts['listed']} listed"]
    filtered = {reason: n for reason, n in counts["filtered"].items() if n}
    if filtered:
        why = next(iter(filtered)) if len(filtered) == 1 else ", ".join(f"{n} {r}" for r, n in filtered.items())
        parts.append(f"{sum(filtered.values())} filtered out ({why})")
    if counts["deferred"]:
        parts.append(f"{counts['deferred']} deferred to the next run")
    if stored is None:
        parts.append(f"{counts['to_store']} new to score")
    else:
        parts.append(f"{sum(stored)} new stored: {stored[0]} scored, {stored[1]} rejected")
    return ", ".join(parts) + f" ({counts['known']} already known)"


def stored_from(key: str, result: dict) -> tuple[int, int]:
    """(scored, rejected) of the new offers stored from one source ("rss:<feed>", "site:<company>")."""
    new_keys = set(map(tuple, result.get("new_offers", [])))
    kind, _, name = key.partition(":")
    mine = [o for o in result.get("offers", []) if (o["company"], o["key"]) in new_keys
            and (o.get("source") == name if kind == "rss" else
                 o.get("source") == "career_site" and o["company"] == name)]
    scored = sum(o.get("status") == "new" for o in mine)
    return scored, len(mine) - scored


def after_save(counts: dict, stored: tuple[int, int]) -> dict:
    """The counts of a source once saved: what was to store and is not (criteria deferred, or a
    duplicate of another source) counts as deferred."""
    return counts | {"deferred": counts["deferred"] + max(0, counts["to_store"] - sum(stored))}


def total_counts(all_counts: list[dict]) -> dict:
    total = {"listed": 0, "known": 0, "filtered": {}, "deferred": 0, "to_store": 0}
    for counts in all_counts:
        for name in ("listed", "known", "deferred", "to_store"):
            total[name] += counts[name]
        for reason, n in counts["filtered"].items():
            total["filtered"][reason] = total["filtered"].get(reason, 0) + n
    return total


class RunScreen(TabScreen):
    """A tab that runs one long task (KIND) in a worker thread. The app runs one long task at a time
    (app.task): while one runs, the actions of every run tab are greyed; s stops the task of this tab."""
    KIND = ""
    COLUMNS: list[Column] = []
    STOP_AFTER = ""                             # "offer", "company": what s lets finish

    def __init__(self):
        super().__init__()
        self.running = False
        self.stop_requested = threading.Event()
        self.lines: deque[str] = deque(maxlen=3)
        self.tick = 0
        self.spinner = None
        self.current = None                     # the item in progress, shown first

    def body(self) -> ComposeResult:
        with VerticalScroll(classes="run-body"):         # scrolls by itself in a very small terminal
            yield Static(id="run-what", classes="run-head")
            yield from self.settings()
            yield Static(id="run-blocked", classes="run-blocked")
            yield ProgressBar(id="run-progress", show_eta=False)
            yield Static(id="run-now", classes="run-line")
            yield Static(id="run-lines")
            yield OfferTable(self.COLUMNS, id="run-results")
            yield Static(id="run-summary", classes="run-summary")

    def on_mount(self) -> None:
        self.show_what()
        self.query_one("#run-progress", ProgressBar).update(total=None)
        self.draw_results()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw_results())

    def on_unmount(self) -> None:
        self.stop_requested.set()

    def on_screen_resume(self) -> None:
        self.task_changed()                     # a task may have started or ended in another tab

    def task_changed(self) -> None:
        """Keys greyed in the footer, and the reason in clear next to the actions: another tab runs its long
        task (warning color), or there is nothing to do (success color)."""
        super().task_changed()
        blocked, reason = self.query_one("#run-blocked", Static), self.reason()
        color = "warning" if blocked_reason(self.app.task, self.KIND) else "success"
        blocked.update(Text(reason, style=tone(self.app, color)) if reason else "")
        blocked.display = bool(reason)

    def reason(self) -> str:
        """Why the start keys do nothing now ("" when they work, or while this tab runs its own task)."""
        if self.app.task:
            return blocked_reason(self.app.task, self.KIND)
        return self.nothing_to_do()

    def nothing_to_do(self) -> str:
        return ""

    def settings(self) -> ComposeResult:
        """The settings of the task, under its description (none by default)."""
        yield from ()

    def start_keys(self) -> set[str]:
        """The keys of the actions that start a task."""
        return {key for binding in self.BINDINGS if binding.action in self.START_ACTIONS
                for key in binding.key.split(",")}

    def on_key(self, event: Key) -> None:
        """A greyed key pressed anyway: a short notification says why, instead of nothing."""
        reason = self.reason()
        if reason and event.key in self.start_keys():
            event.stop()
            self.notify(reason, severity="warning", timeout=4, markup=False)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """Keys shown greyed when they do nothing now: one long task at a time in the app, no change of
        its settings while it runs, no stop without a task of this tab."""
        if action == "stop":
            return True if self.running and not self.stop_requested.is_set() else None
        if action in self.START_ACTIONS:
            return None if self.app.task or self.reason() else True
        if action in self.SETTING_ACTIONS:
            return None if self.app.task else True
        return True

    START_ACTIONS: tuple[str, ...] = ()         # start the task: greyed during a task, or with nothing to do
    SETTING_ACTIONS: tuple[str, ...] = ()       # change its settings: greyed during a task only

    def action_stop(self) -> None:
        if self.running:
            self.stop_requested.set()
            self.query_one("#run-now", Static).update(Text(f"Stopping after the current {self.STOP_AFTER}..."))
            self.refresh_bindings()

    def start(self, total: int, message: str, worker, kind: str = "") -> None:
        """Common start of a task: the app lock, the zone cleared, the progress bar, the indicator."""
        self.running = True
        self.app.set_task(kind or self.KIND, total)
        self.stop_requested.clear()
        self.lines.clear()
        self.query_one("#run-lines", Static).update("")
        self.reset()
        self.draw_results()
        self.query_one("#run-progress", ProgressBar).update(total=total, progress=0)
        self.query_one("#run-now", Static).update(Text(message))
        self.refresh_bindings()
        self.tick = 0
        self.spinner = self.set_interval(SPINNER_SECONDS, self.spin)
        self.run_worker(worker, thread=True, exclusive=True, group="run")

    def advance(self) -> None:
        """One more item done: the progress bar here and the task bar of every tab."""
        self.query_one("#run-progress", ProgressBar).advance(1)
        self.app.task_done += 1

    def end(self, summary: str) -> None:
        """Common end of a task: the indicator stops, the summary replaces the progress line, the app
        lock is released."""
        self.running = False
        self.app.set_task(None)
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner = None
        self.current = None
        self.draw_results()
        self.query_one("#run-now", Static).update(Text(summary))
        self.refresh_bindings()

    def add_line(self, line: str) -> None:
        if line.strip():
            self.lines.append(line.strip())
        self.query_one("#run-lines", Static).update(Text("\n".join(self.lines), no_wrap=True, overflow="ellipsis"))

    def spin(self) -> None:
        """Next frame of the loading indicator in front of the item in progress, and its time."""
        self.tick += 1
        if self.current is not None:
            table = self.query_one("#run-results", OfferTable)
            table.set_cell("current", self.COLUMNS[0].label, spinner_cell(self.app, self.tick))
            table.set_cell("current", "Time", duration(time.monotonic() - self.current_start()))

    # each run tab: its own items

    def reset(self) -> None: ...

    def current_start(self) -> float: ...

    def draw_results(self) -> None: ...

    def show_what(self) -> None: ...


class CollectScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "collect", "collect", COLLECT_COLUMNS, "company"
    START_ACTIONS = ("collect",)
    SETTING_ACTIONS = ("rss", "sites", "companies", "add", "links")
    BINDINGS = [Binding("c", "collect", "Collect"), Binding("r", "rss", "RSS"),
                Binding("w", "sites", "Career sites"), Binding("o", "companies", "Companies"),
                Binding("a", "add", "Add a company"), Binding("k", "links", "Check all links"),
                Binding("s", "stop", "Stop after this one")]

    def __init__(self):
        super().__init__()
        self.unticked: set[str] = set()         # companies left out of the next collection (in memory)
        self.steps: dict[str, dict] = {}        # each step by key: label, status, note, start, seconds
        self.finished_steps: list[str] = []     # finished keys, in order

    def reset(self) -> None:
        self.current, self.steps, self.finished_steps = None, {}, []
        self.query_one("#run-summary", Static).update("")
        if self.app.task != "links":
            self.query_one("#run-results", OfferTable).full_widths = False

    def settings(self) -> ComposeResult:
        """One compact line: "Sources: [x] RSS [r]  [x] Career sites [w]: 1 of 39 companies [o]" (labels as
        Text: "[r]" would be read as markup)."""
        with Horizontal(id="sources"):
            yield Static("Sources:", classes="sources-label")
            yield Checkbox(Text("RSS [r]"), True, id="source-rss", compact=True)
            yield Checkbox(Text("Career sites [w]:"), True, id="source-sites", compact=True)
            yield Static(id="companies-count")

    def all_companies(self) -> list[str]:
        """The companies of the registry that can be collected, in registry order."""
        return [company for company, _url in registry_companies(load_registry())]

    def ticked_companies(self) -> list[str]:
        return [company for company in self.all_companies() if company not in self.unticked]

    def ticked_sources(self) -> list[str]:
        """The sources of the next collection: career sites only with at least one company ticked."""
        sources = ["rss"] if self.query_one("#source-rss", Checkbox).value else []
        if self.query_one("#source-sites", Checkbox).value and self.ticked_companies():
            sources.append("career_sites")
        return sources

    def nothing_to_do(self) -> str:
        rss, sites = (self.query_one(f"#source-{name}", Checkbox).value for name in ("rss", "sites"))
        if not rss and not sites:
            return "Nothing to collect: tick RSS or Career sites."
        if not rss and not self.ticked_companies():
            return "Nothing to collect: no company ticked (o to choose them)."
        return ""

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.show_what()
        self.task_changed()

    def action_rss(self) -> None:
        checkbox = self.query_one("#source-rss", Checkbox)
        checkbox.value = not checkbox.value

    def action_sites(self) -> None:
        checkbox = self.query_one("#source-sites", Checkbox)
        checkbox.value = not checkbox.value

    def action_companies(self) -> None:
        registry = load_registry()
        companies = [(name, registry[name].get("aliases") or []) for name in self.all_companies()]
        self.app.push_screen(CompaniesScreen(companies, set(self.unticked)), self.companies_chosen)

    def action_add(self) -> None:
        self.app.push_screen(AddCompanyScreen(), self.company_added)

    def company_added(self, company: str | None) -> None:
        """The form closed after "Collect its offers now? y": that company alone, career sites only (the
        ticks of the tab are not changed); the new company is ticked like the others."""
        self.show_what()
        if company and not self.app.task:
            self.start(planned_steps(["career_sites"], [company]), f"Collecting from {company}...",
                       lambda: self.worker(["career_sites"], [company]))

    def companies_chosen(self, unticked: set[str] | None) -> None:
        if unticked is not None:
            self.unticked = unticked
        self.show_what()
        self.task_changed()

    def task_changed(self) -> None:
        super().task_changed()
        for checkbox in self.query(Checkbox):                # no change of the sources during a task
            checkbox.disabled = bool(self.app.task)

    def action_collect(self) -> None:
        if self.app.task or self.reason():
            return
        sources, ticked = self.ticked_sources(), self.ticked_companies()
        companies = ticked if len(ticked) < len(self.all_companies()) else None    # None: every company
        label = " and ".join({"rss": "RSS", "career_sites": f"{len(ticked)} career sites"}[s] for s in sources)
        self.start(planned_steps(sources, companies), f"Collecting from {label}...",
                   lambda: self.worker(sources, companies))

    def action_links(self) -> None:
        """k: check the link of every active offer (closed when its page is gone), the longest ago first."""
        if self.app.task:
            return
        offers = links_to_check()
        if not offers:
            self.notify("No active offer with a link to check.", timeout=4)
            return
        self.STOP_AFTER = "link"
        self.query_one("#run-results", OfferTable).full_widths = True     # rows added one by one
        self.start(len(offers), f"Checking {len(offers)} offer links...", self.links_worker, kind="links")

    def links_worker(self) -> None:
        call = self.app.call_from_thread
        try:
            checked, every = check_all_links(
                on_start=lambda index, offer: call(self.link_started, offer),
                on_done=lambda offer, check: call(self.link_done, offer, check),
                stop=self.stop_requested.is_set)
            call(self.links_finished, checked, every, "")
        except (Exception, SystemExit) as error:
            call(self.links_finished, 0, False, f"{type(error).__name__}: {error}")

    def link_started(self, offer: dict) -> None:
        """The link being checked in the first row, fixed at the top (its cells changed in place)."""
        key = str(offer["id"])
        self.steps[key] = {"label": offer["company"], "start": time.monotonic(), "seconds": 0.0,
                           "status": "running", "note": f"{offer['title'][:50]}: checking..."}
        self.current = key
        table = self.query_one("#run-results", OfferTable)
        if "current" in table.keys:
            table.update_row("current", self.step_cells(key))
        else:
            self.draw_results()                 # the first link: the table starts with its row

    def link_done(self, offer: dict, check) -> None:
        """A link checked: one row added at the end, in the order the checks end; the others never move."""
        key = str(offer["id"])
        step = self.steps[key]
        step.update(status=check.result, note=f"{offer['title'][:50]}: {check.note}",
                    seconds=time.monotonic() - step["start"])
        self.finished_steps.append(key)
        self.current = None
        self.advance()
        self.query_one("#run-results", OfferTable).append_row(key, self.step_cells(key))

    def links_finished(self, checked: int, every: bool, error: str) -> None:
        results = [self.steps[key]["status"] for key in self.finished_steps]
        counts = f"{checked} checked, {results.count('closed')} closed, {results.count('unknown')} unknown"
        self.STOP_AFTER = "company"
        if error:
            self.end(f"Stopped: {error}")
        elif not every:
            self.end("Stopped after the current link.")
        else:
            self.end("Done.")
        ended = "Done" if every and not error else "Stopped"
        self.query_one("#run-summary", Static).update(Text(f"{ended}: {counts}"))

    def worker(self, sources: list[str], companies: list[str] | None) -> None:
        call = self.app.call_from_thread
        report.open_log()
        report.note(f"run: terminal app, collect --sources {','.join(sources)}"
                    + (f" --companies {','.join(companies)}" if companies is not None else ""))
        state = {"offers": [], "sources": sources, "stop": self.stop_requested.is_set,
                 "on_step": lambda *event: call(self.step_event, *event)}
        if companies is not None:
            state["companies"] = companies
        try:
            with report.echo_to(lambda line: call(self.add_line, line)):
                result = build_graph().invoke(state)
            call(self.finished, result, "")
        except (Exception, SystemExit) as error:
            call(self.finished, None, f"{type(error).__name__}: {error}")
        finally:
            report.close_log()                  # never open while a match runs: its lines are personal

    def step_event(self, key: str, label: str, status: str, note: str, counts: dict | None = None) -> None:
        """A source (RSS feed, company) gets a row; the steps after the sources (triage, criteria, save)
        are said on the progress line only."""
        if key in AFTER_SOURCES:
            if status == "running":
                self.query_one("#run-now", Static).update(Text(AFTER_SOURCES[key]))
            elif key != "triage":                            # the planned steps (graph.planned_steps)
                self.advance()
            return
        step = self.steps.setdefault(key, {"label": label, "start": time.monotonic(), "seconds": 0.0})
        step.update(status=status, note=where_offers_go(counts) if counts else note, counts=counts)
        if status == "running":
            self.current = key
        else:
            step["seconds"] = time.monotonic() - step["start"]
            self.finished_steps.append(key)
            self.current = None
            self.advance()
        self.draw_results()

    def finished(self, result: dict | None, error: str) -> None:
        """Each source row says where its offers went once saved, the summary under the table adds them
        up; the progress line says how the run ended."""
        summary = ""
        if result is not None:
            saved = []
            for key, step in self.steps.items():
                if step.get("counts"):
                    stored = stored_from(key, result)
                    step["counts"] = after_save(step["counts"], stored)
                    step["note"] = where_offers_go(step["counts"], stored)
                    saved.append((step["counts"], stored))
            new_keys = set(map(tuple, result.get("new_offers", [])))
            new = [o for o in result.get("offers", []) if (o["company"], o["key"]) in new_keys]
            scored = sum(o.get("status") == "new" for o in new)
            summary = where_offers_go(total_counts([counts for counts, _ in saved]), (scored, len(new) - scored))
        if error:
            self.end(f"Stopped: {error}")
        elif self.stop_requested.is_set():
            self.end("Stopped after the current company: the companies left wait for the next run.")
        else:
            self.end("Done.")
        ended = "Done" if not error and not self.stop_requested.is_set() else "Stopped"
        self.query_one("#run-summary", Static).update(Text(f"{ended}: {summary}") if summary else "")

    def current_start(self) -> float:
        return self.steps[self.current]["start"]

    def step_cells(self, key: str) -> tuple:
        step = self.steps[key]
        if step["status"] == "running":
            state = spinner_cell(self.app, self.tick)
            seconds = time.monotonic() - step["start"]
        else:                                   # a source done / failed; a link working / closed / unknown
            mark, color = {"done": ("✓", "success"), "ok": ("✓", "success"), "failed": ("✗", "error"),
                           "closed": ("✗", "error")}.get(step["status"], ("?", "warning"))
            state = Text(mark, style=tone(self.app, color), justify="right")
            seconds = step["seconds"]
        return state, step["label"], duration(seconds), step["note"]

    def draw_results(self) -> None:
        """The step in progress first (indicator, time so far, note), then the finished ones in order."""
        rows = [self.step_cells(key) for key in self.finished_steps]
        keys = list(self.finished_steps)
        if self.current is not None:
            rows.insert(0, self.step_cells(self.current))
            keys.insert(0, "current")
        table = self.query_one("#run-results", OfferTable)
        table.fixed_rows = 1 if self.current is not None else 0    # the step in progress stays in sight
        table.show(rows, keys)

    def show_what(self) -> None:
        total, ticked = len(self.all_companies()), len(self.ticked_companies())
        self.query_one("#run-what", Static).update(Text("[c] Collect new offers from the ticked sources   "
                                                        "[k] Check all links"))
        self.query_one("#companies-count", Static).update(Text(f"{ticked} of {total} companies [o]"))


class MatchScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "match", "match", COLUMNS, "offer"
    GEMINI_CHAIN = "REQUIREMENTS_CHAIN"         # the requirements of the ads (the comparison is local)
    START_ACTIONS = ("match",)
    BINDINGS = [Binding("m", "match", "Match"), Binding("s", "stop", "Stop after this offer")]

    def __init__(self):
        super().__init__()
        self.waiting: list[dict] = []           # offers waiting to be matched, best score first
        self.without_text = 0                   # kept offers not matched that have no ad text
        self.runs: list[OfferRun] = []          # finished offers, in the order they finished
        self.stage = ""
        self.started = 0.0

    def reset(self) -> None:
        self.runs, self.current = [], None
        self.query_one("#run-results", OfferTable).full_widths = True     # rows added one by one

    def nothing_to_do(self) -> str:
        return "" if self.waiting else f"All offers with score >= {config.MIN_SCORE} are matched."

    def on_screen_resume(self) -> None:
        self.show_what()                        # a collect may have added offers
        super().on_screen_resume()

    def action_match(self) -> None:
        if self.app.task:
            return
        self.show_what()
        if not self.waiting:
            return
        offers = list(self.waiting)
        self.start(len(offers), f"Matching {len(offers)} offers...", lambda: self.worker(offers))

    def worker(self, offers: list[dict]) -> None:
        call = self.app.call_from_thread
        try:
            with report.echo_to(lambda line: call(self.add_line, line)):
                runs = match_with_profile(
                    offers, log=lambda line: call(self.add_line, line),
                    on_start=lambda index, offer: call(self.offer_started, index, len(offers), offer),
                    on_requirements=lambda index, run: call(self.requirements_done, run),
                    on_done=lambda index, run: call(self.offer_done, run),
                    stop=self.stop_requested.is_set)
            call(self.finished, runs, len(offers), "")
        except (Exception, SystemExit) as error:     # SystemExit: a cloud model in MATCH_CHAIN, no profile
            call(self.finished, [], len(offers), f"{type(error).__name__}: {error}")

    def offer_started(self, index: int, total: int, offer: dict) -> None:
        self.current, self.stage, self.started = offer, "reading the requirements...", time.monotonic()
        if not self.stop_requested.is_set():
            self.query_one("#run-now", Static).update(Text(f"Matching offer {index + 1} of {total}"))
        table = self.query_one("#run-results", OfferTable)
        if "current" in table.keys:                 # the first row, fixed at the top: its cells in place
            table.update_row("current", self.current_cells())
        else:
            self.draw_results()

    def requirements_done(self, run: OfferRun) -> None:
        if run.status == "requirements_only":                # requirements found: the comparison follows
            self.stage = "comparing with the profile..."
            self.query_one("#run-results", OfferTable).set_cell("current", "Note", self.stage)

    def offer_done(self, run: OfferRun) -> None:
        """One row added at the end, in the order the offers end; the others never move."""
        self.advance()
        self.runs.append(run)
        self.current = None
        self.query_one("#run-results", OfferTable).append_row(str(run.offer["id"]), result_cells(self.app, run))

    def finished(self, runs: list[OfferRun], total: int, error: str) -> None:
        matched = sum(run.status == "matched" for run in runs)
        if error:
            self.end(f"Stopped: {error}")
        elif len(runs) < total:
            self.end(f"Stopped after {len(runs)} of {total} offers: {matched} matched.")
        else:
            self.end(f"Done: {matched} of {total} offers matched.")
        self.show_what()
        self.task_changed()

    def current_start(self) -> float:
        return self.started

    def draw_results(self) -> None:
        """The offer being matched first (indicator, time so far, step), then the finished ones."""
        rows = [result_cells(self.app, run) for run in self.runs]
        keys = [str(run.offer["id"]) for run in self.runs]
        if self.current is not None:
            rows.insert(0, self.current_cells())
            keys.insert(0, "current")
        table = self.query_one("#run-results", OfferTable)
        table.fixed_rows = 1 if self.current is not None else 0    # the offer in progress stays in sight
        table.show(rows, keys)

    def current_cells(self) -> tuple:
        return (spinner_cell(self.app, self.tick), self.current["company"], self.current["title"],
                duration(time.monotonic() - self.started), self.stage)

    def show_what(self) -> None:
        """The offers waiting to be matched, read again (after a run, and each time the tab is shown)."""
        self.waiting, self.without_text = waiting_offers()
        count = len(self.waiting)
        line = f"{count} {'offer' if count == 1 else 'offers'} waiting to be matched (score >= {config.MIN_SCORE})"
        if self.without_text:
            line += f"; {self.without_text} without ad text cannot be matched"
        self.query_one("#run-what", Static).update(Text(
            f"{line}\n[m] Match them, best score first, against your profile (local models only)"))


class GenerateScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "generate", "queue", GENERATE_COLUMNS, "offer"
    GEMINI_CHAIN = "LETTER_PUBLIC_CHAIN"        # the public texts of the letter (the rest is local)
    START_ACTIONS = ("cv", "letter", "both")
    BINDINGS = [Binding("v", "cv", "CV only"), Binding("t", "letter", "Letter only"),
                Binding("b", "both", "CV and letter"), Binding("s", "stop", "Stop after this offer")]

    def __init__(self):
        super().__init__()
        self.items: list[QueueItem] = []        # the offers ticked, as read last
        self.results: dict[int, tuple[str, str, float]] = {}    # finished: offer id -> (state, note, seconds)
        self.waiting: list[int] = []            # the offers still to write in this run, in order
        self.started = 0.0
        self.stage = ""                         # what the offer being written is at ("writing CV...")

    def reset(self) -> None:
        self.current, self.results, self.waiting = None, {}, []
        self.query_one("#run-results", OfferTable).full_widths = True     # rows changed one by one

    def on_screen_resume(self) -> None:
        if not self.running:
            self.show_what()                    # the selection may have changed in Offers
            self.draw_results()
        super().on_screen_resume()

    def nothing_to_do(self) -> str:
        if not self.items:
            return "Nothing selected: tick offers in Offers ([SPACE] Select)."
        if not any(item.matched and not item.rejected for item in self.items):
            if all(item.rejected for item in self.items):
                return "Every offer selected is rejected by the criteria."
            return "No offer selected is matched: Match first."
        return ""

    def action_cv(self) -> None:
        self.run_queue("cv")

    def action_letter(self) -> None:
        self.run_queue("letter")

    def action_both(self) -> None:
        self.run_queue("both")

    def run_queue(self, what: str) -> None:
        """The skips first (not matched, already written), then the others one by one in a worker thread."""
        if self.app.task or self.reason():
            return
        self.show_what()
        plan = [(item, None if item.rejected or not item.matched else to_make(what, item.generated))
                for item in self.items]
        to_run = [(item, make) for item, make in plan if make]
        self.start(len(to_run), f"Writing {WHAT_WORDS[what]} for {len(to_run)} offers...",
                   lambda: self.worker(to_run))
        for item, make in plan:
            if item.rejected:
                self.results[item.id] = ("–", "Rejected by the criteria", 0.0)
            elif not item.matched:
                self.results[item.id] = ("–", "Match first", 0.0)
            elif make is None:
                self.results[item.id] = ("–", f"Already generated ({docs_mark(item.generated)})", 0.0)
        self.waiting = [item.id for item, _ in to_run]
        self.draw_results()

    def worker(self, to_run: list) -> None:
        call = self.app.call_from_thread
        with report.echo_to(lambda line: call(self.add_line, line)):
            for index, (item, make) in enumerate(to_run):
                if self.stop_requested.is_set():
                    break
                call(self.offer_started, index, len(to_run), item)
                start = time.monotonic()
                try:
                    done = generate_documents(item.id, make, log=lambda line: call(self.add_line, line),
                                              on_stage=lambda name: call(self.stage_changed, item, name))
                    failures = [f for f in (done.failure, f"CV: {done.cv_failure}" if done.cv_failure else "",
                                            f"letter: {done.letter_failure}" if done.letter_failure else "") if f]
                    holes = f" · {done.holes} text(s) to write by hand" if done.holes else ""
                    result = ("✗", "; ".join(failures)) if failures else ("✓", f"{WHAT_WORDS[make]} written{holes}")
                except Exception as error:      # one offer must not stop the others
                    result = ("✗", f"{type(error).__name__}: {error}")
                call(self.offer_done, item, result, time.monotonic() - start)
        call(self.finished)

    def offer_started(self, index: int, total: int, item: QueueItem) -> None:
        self.current, self.started, self.stage = item, time.monotonic(), "writing..."
        self.app.working[item.id] = "Docs"          # its row turns in the Offers table too
        if not self.stop_requested.is_set():
            self.query_one("#run-now", Static).update(Text(f"Writing offer {index + 1} of {total}"))
        table = self.query_one("#run-results", OfferTable)     # its own row in the queue, in place
        table.update_row(str(item.id), self.item_cells(item))
        table.follow_row(str(item.id))

    def stage_changed(self, item: QueueItem, name: str) -> None:
        """The CV or the letter starts: the note of its row says so."""
        if self.current is not None and item.id == self.current.id:
            self.stage = f"writing {name}..."
            self.query_one("#run-results", OfferTable).set_cell(str(item.id), "Note", self.stage)

    def spin(self) -> None:
        """The indicator and the time in the row of the offer being written (no row of its own)."""
        self.tick += 1
        if self.current is not None:
            table = self.query_one("#run-results", OfferTable)
            table.set_cell(str(self.current.id), "State", spinner_cell(self.app, self.tick))
            table.set_cell(str(self.current.id), "Time", duration(time.monotonic() - self.started))

    def offer_done(self, item: QueueItem, result: tuple[str, str], seconds: float) -> None:
        self.app.working.pop(item.id, None)
        if hasattr(self.app.screen, "refresh_row"):  # Offers shown: its row read again, alone
            self.app.screen.refresh_row(item.id)
        self.results[item.id] = (*result, seconds)
        self.waiting = [offer_id for offer_id in self.waiting if offer_id != item.id]
        self.current = None
        self.advance()
        table = self.query_one("#run-results", OfferTable)      # its own row, in place: the queue goes in
        table.update_row(str(item.id), self.item_cells(item))   # order, so the rows finished stay in order
        table.follow_row(str(item.id))

    def finished(self) -> None:
        written = sum(state == "✓" for state, _, _ in self.results.values())
        failed = sum(state == "✗" for state, _, _ in self.results.values())
        not_matched = sum(note == "Match first" for _, note, _ in self.results.values())
        rejected = sum(note == "Rejected by the criteria" for _, note, _ in self.results.values())
        already = sum(note.startswith("Already generated") for _, note, _ in self.results.values())
        summary = (f"{written} written, {failed} failed, skipped: {not_matched} not matched, "
                   f"{already} already generated" + (f", {rejected} rejected" if rejected else ""))
        if self.stop_requested.is_set() and self.waiting:
            self.end(f"Stopped after the current offer: {summary}; {len(self.waiting)} not written.")
        else:
            self.end(f"Done: {summary}.")
        self.show_what()

    def current_start(self) -> float:
        return self.started

    def draw_results(self) -> None:
        """One row per offer, in its row from the start to the end: the finished ones (and the skipped ones,
        with why) in the order they ended, then the others: being written (indicator, time so far, its
        stage), waiting, or (before a run) where each stands."""
        by_id = {item.id: item for item in self.items}
        rows, keys = [], []
        for offer_id in self.results:
            if offer_id in by_id:
                rows.append(self.item_cells(by_id[offer_id]))
                keys.append(str(offer_id))
        for item in self.items:
            if item.id not in self.results:
                rows.append(self.item_cells(item))
                keys.append(str(item.id))
        self.query_one("#run-results", OfferTable).show(rows, keys)

    def item_cells(self, item: QueueItem) -> tuple:
        """One offer of the queue: finished (its result), being written, waiting, or (before a run) where
        it stands."""
        muted = tone(self.app, "foreground-muted", "dim")
        if item.id in self.results:
            state, note, seconds = self.results[item.id]
            color = {"✓": "success", "✗": "error"}.get(state)
            return (Text(state, style=tone(self.app, color) if color else muted, justify="right"),
                    item.company, item.title, duration(seconds) if seconds else Text(""), note)
        if self.current is not None and item.id == self.current.id:
            return (spinner_cell(self.app, self.tick), item.company, item.title,
                    duration(time.monotonic() - self.started), self.stage)
        if self.running:
            note = "waiting"
        elif item.rejected:
            note = "Rejected by the criteria"
        elif not item.matched:
            note = "Match first"
        else:
            note = f"{docs_mark(item.generated)} written" if docs_mark(item.generated) else "ready"
        return (Text("·", style=muted, justify="right"), item.company, item.title, Text(""), note)

    def show_what(self) -> None:
        """The offers ticked in Offers, read again (each time the tab is shown)."""
        if not self.running:
            self.items = queue_items(self.app.selection)
        rejected = sum(item.rejected for item in self.items)
        matched = sum(item.matched and not item.rejected for item in self.items)
        count = len(self.items)
        self.query_one("#run-what", Static).update(Text(
            f"{count} {'offer' if count == 1 else 'offers'} selected ([SPACE] Select in Offers): {matched} matched, "
            f"{count - matched - rejected} not matched (Match first)"
            + (f", {rejected} rejected by the criteria" if rejected else "") + "\n"
            f"[v] CV only   [t] Letter only   [b] CV and letter, for every matched offer (the documents already "
            f"written are skipped)"))
