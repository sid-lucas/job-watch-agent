"""The Watch tab: runs that read the web or the models. Match: the N best offers compared with the
profile (local models only), in a worker thread, with a progress bar, the last 3 lines of the run and
one result line per offer; stopped after the current offer on request.

The lines and results of the matching hold personal data: shown here only, never written to the run
journal (the reporter lines go to this screen while it runs, report.echo_to).
"""
import threading
from collections import deque

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Log, ProgressBar, Static

from job_watch import config, report
from job_watch.matching.run import OfferRun, match_with_profile, top_offers
from job_watch.tui.tabs import TabScreen

MAX_TOP = 100


def offer_label(offer: dict) -> str:
    return f"#{offer['id']} {offer['title']} @ {offer['company']}"


def result_line(run: OfferRun) -> str:
    """One plain line per offer of the run (titles from the web are never read as markup)."""
    label = offer_label(run.offer)
    if run.status == "matched":
        score = run.matching.score
        blocking = f"  ! {'; '.join(score.blocking)}" if score.blocking else ""
        reused = " (stored)" if run.matching.reused else f" ({run.match_seconds:.0f}s)"
        return f"{score.percent:4.0f}%  {label}{reused}{blocking}"
    reason = {"no_text": "no ad text stored",
              "no_requirement": "no requirement found in the ad",
              "requirements_failed": f"requirements failed ({run.extraction.failure if run.extraction else ''})",
              "comparison_failed": f"comparison failed ({run.matching.failure if run.matching else ''})",
              "requirements_only": "requirements only"}[run.status]
    return f"   -   {label}: {reason}"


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

    def body(self) -> ComposeResult:
        with VerticalScroll(id="watch-body"):           # scrolls by itself in a very small terminal
            yield Static(id="match-what", classes="watch-head")
            yield ProgressBar(id="match-progress", show_eta=False)
            yield Static(id="match-now", classes="watch-line")
            yield Static(id="match-lines")
            yield Log(id="match-results")

    def on_mount(self) -> None:
        self.show_what()
        self.query_one("#match-progress", ProgressBar).update(total=None)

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
        self.query_one("#match-results", Log).clear()
        self.query_one("#match-progress", ProgressBar).update(total=len(offers), progress=0)
        self.query_one("#match-now", Static).update(Text(f"Matching {len(offers)} offers..."))
        self.refresh_bindings()
        self.run_worker(lambda: self.match_worker(offers), thread=True, exclusive=True, group="match")

    # ----- the run, in a worker thread: the screen is updated through call_from_thread -----

    def match_worker(self, offers: list[dict]) -> None:
        call = self.app.call_from_thread
        try:
            with report.echo_to(lambda line: call(self.add_line, line)):
                runs = match_with_profile(
                    offers, log=lambda line: call(self.add_line, line),
                    on_start=lambda index, offer: call(self.offer_started, index, len(offers), offer),
                    on_done=lambda index, run: call(self.offer_done, run),
                    stop=self.stop_requested.is_set)
            call(self.finished, runs, len(offers), "")
        except (Exception, SystemExit) as error:     # SystemExit: a cloud model in MATCH_CHAIN, no profile
            call(self.finished, [], len(offers), f"{type(error).__name__}: {error}")

    def add_line(self, line: str) -> None:
        self.lines.append(line.strip())
        self.query_one("#match-lines", Static).update(Text("\n".join(self.lines), no_wrap=True, overflow="ellipsis"))

    def offer_started(self, index: int, total: int, offer: dict) -> None:
        if not self.stop_requested.is_set():
            self.query_one("#match-now", Static).update(
                Text(f"[{index + 1}/{total}] {offer_label(offer)}", no_wrap=True, overflow="ellipsis"))

    def offer_done(self, run: OfferRun) -> None:
        self.query_one("#match-progress", ProgressBar).advance(1)
        self.query_one("#match-results", Log).write_line(result_line(run))

    def finished(self, runs: list[OfferRun], total: int, error: str) -> None:
        self.running = False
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
