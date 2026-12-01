"""The Watch tab: runs that read the web or the models. Match: the N best offers compared with the
profile (local models only), in a worker thread, with a progress bar, the last 3 lines of the run and
a table of results (the same table as the Offers tab): the offer being matched first, with the loading
indicator, then one row per finished offer; stopped after the current offer on request.

The lines and results of the matching hold personal data: shown here only, never written to the run
journal (the reporter lines go to this screen while it runs, report.echo_to).
"""
import threading
import time
from collections import deque

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import ProgressBar, Static

from job_watch import config, report
from job_watch.matching.run import OfferRun, match_with_profile, top_offers
from job_watch.tui.table import SPINNER_SECONDS, Column, OfferTable, match_cell, spinner_cell
from job_watch.tui.tabs import TabScreen

MAX_TOP = 100
COLUMNS = [Column("Match"), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
           Column("Time"), Column("Note", config.TUI_NOTE_WIDTH)]
REASONS = {"no_text": "no ad text stored", "no_requirement": "no requirement found in the ad",
           "requirements_only": "requirements only"}


def offer_label(offer: dict) -> str:
    return f"#{offer['id']} {offer['title']} @ {offer['company']}"


def duration(seconds: float) -> Text:
    """"35s", "2m05s": at most 5 characters, right aligned (the column keeps its width while it counts)."""
    seconds = round(seconds)
    text = f"{seconds}s" if seconds < 60 else f"{seconds // 60}m{seconds % 60:02d}s"
    return Text(f"{text:>5}", justify="right")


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
    """One finished offer: the match percent in the colors of the theme (as the Offers tab)."""
    score = run.matching.score if run.status == "matched" else None
    return (match_cell(app, score.percent if score else None, score.blocking if score else []),
            run.offer["company"], run.offer["title"], duration(run.requirements_seconds + run.match_seconds),
            note(run))


class WatchScreen(TabScreen):
    TAB = "watch"
    BINDINGS = [Binding("m", "match", "Match"), Binding("plus,equals_sign", "more", "+1"),
                Binding("minus", "less", "-1"), Binding("s", "stop", "Stop after this offer")]

    def __init__(self):
        super().__init__()
        self.top = config.TUI_MATCH_TOP
        self.running = False
        self.stop_requested = threading.Event()
        self.lines: deque[str] = deque(maxlen=3)
        self.runs: list[OfferRun] = []          # finished offers, in the order they finished
        self.current: dict | None = None        # the offer being matched, shown first
        self.stage = ""
        self.started = 0.0
        self.tick = 0
        self.spinner = None

    def body(self) -> ComposeResult:
        with VerticalScroll(id="watch-body"):           # scrolls by itself in a very small terminal
            yield Static(id="match-what", classes="watch-head")
            yield ProgressBar(id="match-progress", show_eta=False)
            yield Static(id="match-now", classes="watch-line")
            yield Static(id="match-lines")
            yield OfferTable(COLUMNS, id="match-results")

    def on_mount(self) -> None:
        self.show_what()
        self.query_one("#match-progress", ProgressBar).update(total=None)
        self.draw_results()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw_results())

    def on_unmount(self) -> None:
        self.stop_requested.set()

    # ----- keys -----

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """Keys shown greyed when they do nothing now: no new run or change of N while a run goes on,
        no stop without a run."""
        if action in ("match", "more", "less"):
            return None if self.running else True
        if action == "stop":
            return True if self.running and not self.stop_requested.is_set() else None
        return True

    def action_more(self) -> None:
        self.top = min(MAX_TOP, self.top + 1)
        self.show_what()

    def action_less(self) -> None:
        self.top = max(1, self.top - 1)
        self.show_what()

    def action_stop(self) -> None:
        if self.running:
            self.stop_requested.set()
            self.query_one("#match-now", Static).update(Text("Stopping after the current offer..."))
            self.refresh_bindings()

    def action_match(self) -> None:
        if self.running:
            return
        offers = top_offers(self.top)
        self.running = True
        self.stop_requested.clear()
        self.lines.clear()
        self.query_one("#match-lines", Static).update("")
        self.runs, self.current = [], None
        self.draw_results()
        self.query_one("#match-progress", ProgressBar).update(total=len(offers), progress=0)
        self.query_one("#match-now", Static).update(Text(f"Matching {len(offers)} offers..."))
        self.refresh_bindings()
        self.tick = 0
        self.spinner = self.set_interval(SPINNER_SECONDS, self.spin)
        self.run_worker(lambda: self.match_worker(offers), thread=True, exclusive=True, group="match")

    # ----- the run, in a worker thread: the screen is updated through call_from_thread -----

    def match_worker(self, offers: list[dict]) -> None:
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

    def add_line(self, line: str) -> None:
        self.lines.append(line.strip())
        self.query_one("#match-lines", Static).update(Text("\n".join(self.lines), no_wrap=True, overflow="ellipsis"))

    def offer_started(self, index: int, total: int, offer: dict) -> None:
        self.current, self.stage, self.started = offer, "reading the requirements...", time.monotonic()
        if not self.stop_requested.is_set():
            self.query_one("#match-now", Static).update(Text(f"Matching offer {index + 1} of {total}"))
        self.draw_results()

    def requirements_done(self, run: OfferRun) -> None:
        if run.status == "requirements_only":                # requirements found: the comparison follows
            self.stage = "comparing with the profile..."
            self.query_one("#match-results", OfferTable).set_cell("current", "Note", self.stage)

    def offer_done(self, run: OfferRun) -> None:
        self.query_one("#match-progress", ProgressBar).advance(1)
        self.runs.append(run)
        self.current = None
        self.draw_results()

    def spin(self) -> None:
        """Next frame of the loading indicator in front of the offer being matched, and its time."""
        self.tick += 1
        if self.current is not None:
            table = self.query_one("#match-results", OfferTable)
            table.set_cell("current", "Match", spinner_cell(self.app, self.tick))
            table.set_cell("current", "Time", duration(time.monotonic() - self.started))

    def draw_results(self) -> None:
        """The offer being matched first (indicator, time so far, step), then the finished ones."""
        rows = [result_cells(self.app, run) for run in self.runs]
        keys = [str(run.offer["id"]) for run in self.runs]
        if self.current is not None:
            rows.insert(0, (spinner_cell(self.app, self.tick), self.current["company"], self.current["title"],
                            duration(time.monotonic() - self.started), self.stage))
            keys.insert(0, "current")
        self.query_one("#match-results", OfferTable).show(rows, keys)

    def finished(self, runs: list[OfferRun], total: int, error: str) -> None:
        self.running = False
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner = None
        self.current = None
        self.draw_results()
        matched = sum(run.status == "matched" for run in runs)
        if error:
            summary = f"Stopped: {error}"
        elif len(runs) < total:
            summary = f"Stopped after {len(runs)} of {total} offers: {matched} matched."
        else:
            summary = f"Done: {matched} of {total} offers matched."
        self.query_one("#match-now", Static).update(Text(summary))
        self.refresh_bindings()

    def show_what(self) -> None:
        self.query_one("#match-what", Static).update(Text(
            f"Match the {self.top} best offers (score >= {config.MIN_SCORE}) against your profile, "
            f"local models only.  m: start   +/-: change the number"))
