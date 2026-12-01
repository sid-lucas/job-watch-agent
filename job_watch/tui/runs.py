"""The tabs that run long tasks, Collect and Match: one task at a time in the whole app, in a worker
thread, with a progress bar, the last 3 lines of the run and a table (the same table as the Offers tab):
the item in progress first, with the loading indicator, then one row per finished item.

- Collect: the collection of scripts/collect.py (RSS feeds, career sites), the sources chosen here; one
  row per feed, company and step; stopped after the current company on request, what was collected is
  still saved. Written to the run journal (public run information), which is closed at its end.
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
from textual.widgets import ProgressBar, Static

from job_watch import config, report
from job_watch.matching.run import OfferRun, match_with_profile, waiting_offers
from job_watch.offers.graph import build_graph, planned_steps
from job_watch.tui.table import SPINNER_SECONDS, Column, OfferTable, match_cell, spinner_cell, tone
from job_watch.tui.tabs import TabScreen, blocked_reason

COLUMNS = [Column("Match"), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
           Column("Time"), Column("Note", config.TUI_NOTE_WIDTH)]
COLLECT_COLUMNS = [Column("State"), Column("Source", config.TUI_COMPANY_WIDTH), Column("Time"),
                   Column("Note", config.TUI_NOTE_WIDTH)]
# Sources of a collection, changed with t: (sources of the graph, label)
SOURCES = ((["rss", "career_sites"], "RSS and career sites"), (["rss"], "RSS only"),
           (["career_sites"], "career sites only"))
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
            yield Static(id="run-blocked", classes="run-blocked")
            yield ProgressBar(id="run-progress", show_eta=False)
            yield Static(id="run-now", classes="run-line")
            yield Static(id="run-lines")
            yield OfferTable(self.COLUMNS, id="run-results")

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

    def start_keys(self) -> set[str]:
        """The keys of the actions that start a task or change its settings."""
        return {key for binding in self.BINDINGS if binding.action in self.START_ACTIONS
                for key in binding.key.split(",")}

    def on_key(self, event: Key) -> None:
        """A greyed key pressed anyway: a short notification says why, instead of nothing."""
        reason = self.reason()
        if reason and event.key in self.start_keys():
            event.stop()
            self.notify(reason, severity="warning", timeout=4)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """Keys shown greyed when they do nothing now: one long task at a time in the app, no change of
        its settings while it runs, no stop without a task of this tab."""
        if action == "stop":
            return True if self.running and not self.stop_requested.is_set() else None
        if action in self.START_ACTIONS:
            return None if self.app.task or self.reason() else True
        return True

    START_ACTIONS: tuple[str, ...] = ()

    def action_stop(self) -> None:
        if self.running:
            self.stop_requested.set()
            self.query_one("#run-now", Static).update(Text(f"Stopping after the current {self.STOP_AFTER}..."))
            self.refresh_bindings()

    def start(self, total: int, message: str, worker) -> None:
        """Common start of a task: the app lock, the zone cleared, the progress bar, the indicator."""
        self.running = True
        self.app.set_task(self.KIND, total)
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
    START_ACTIONS = ("collect", "sources")
    BINDINGS = [Binding("c", "collect", "Collect"), Binding("t", "sources", "Sources"),
                Binding("s", "stop", "Stop after this company")]

    def __init__(self):
        super().__init__()
        self.sources = 0                        # index in SOURCES
        self.steps: dict[str, dict] = {}        # each step by key: label, status, note, start, seconds
        self.finished_steps: list[str] = []     # finished keys, in order

    def reset(self) -> None:
        self.current, self.steps, self.finished_steps = None, {}, []

    def action_sources(self) -> None:
        self.sources = (self.sources + 1) % len(SOURCES)
        self.show_what()

    def action_collect(self) -> None:
        if self.app.task:
            return
        sources, label = SOURCES[self.sources]
        self.start(planned_steps(sources), f"Collecting from {label}...", lambda: self.worker(sources))

    def worker(self, sources: list[str]) -> None:
        call = self.app.call_from_thread
        report.open_log()
        report.note(f"run: terminal app, collect --sources {','.join(sources)}")
        try:
            with report.echo_to(lambda line: call(self.add_line, line)):
                result = build_graph().invoke({"offers": [], "sources": sources, "stop": self.stop_requested.is_set,
                                               "on_step": lambda *event: call(self.step_event, *event)})
            call(self.finished, len(result.get("new_offers", [])), "")
        except (Exception, SystemExit) as error:
            call(self.finished, 0, f"{type(error).__name__}: {error}")
        finally:
            report.close_log()                  # never open while a match runs: its lines are personal

    def step_event(self, key: str, label: str, status: str, note: str) -> None:
        step = self.steps.setdefault(key, {"label": label, "start": time.monotonic(), "seconds": 0.0})
        step.update(status=status, note=note)
        if status == "running":
            self.current = key
        else:
            step["seconds"] = time.monotonic() - step["start"]
            self.finished_steps.append(key)
            self.current = None
            if key != "triage":                              # the planned steps (graph.planned_steps)
                self.advance()
        self.draw_results()

    def finished(self, new_offers: int, error: str) -> None:
        if error:
            self.end(f"Stopped: {error}")
        elif self.stop_requested.is_set():
            self.end(f"Stopped after the current company: {new_offers} new offers stored; "
                     f"the companies left wait for the next run.")
        else:
            self.end(f"Done: {new_offers} new offers stored.")

    def current_start(self) -> float:
        return self.steps[self.current]["start"]

    def step_cells(self, key: str) -> tuple:
        step = self.steps[key]
        if step["status"] == "running":
            state = spinner_cell(self.app, self.tick)
            seconds = time.monotonic() - step["start"]
        else:
            ok = step["status"] == "done"
            state = Text("✓" if ok else "✗", style=tone(self.app, "success" if ok else "error"), justify="right")
            seconds = step["seconds"]
        return state, step["label"], duration(seconds), step["note"]

    def draw_results(self) -> None:
        """The step in progress first (indicator, time so far, note), then the finished ones in order."""
        rows = [self.step_cells(key) for key in self.finished_steps]
        keys = list(self.finished_steps)
        if self.current is not None:
            rows.insert(0, self.step_cells(self.current))
            keys.insert(0, "current")
        self.query_one("#run-results", OfferTable).show(rows, keys)

    def show_what(self) -> None:
        self.query_one("#run-what", Static).update(Text(
            f"c  Collect new offers from {SOURCES[self.sources][1]} (t to change the sources)"))


class MatchScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "match", "match", COLUMNS, "offer"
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
        self.draw_results()

    def requirements_done(self, run: OfferRun) -> None:
        if run.status == "requirements_only":                # requirements found: the comparison follows
            self.stage = "comparing with the profile..."
            self.query_one("#run-results", OfferTable).set_cell("current", "Note", self.stage)

    def offer_done(self, run: OfferRun) -> None:
        self.advance()
        self.runs.append(run)
        self.current = None
        self.draw_results()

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
            rows.insert(0, (spinner_cell(self.app, self.tick), self.current["company"], self.current["title"],
                            duration(time.monotonic() - self.started), self.stage))
            keys.insert(0, "current")
        self.query_one("#run-results", OfferTable).show(rows, keys)

    def show_what(self) -> None:
        """The offers waiting to be matched, read again (after a run, and each time the tab is shown)."""
        self.waiting, self.without_text = waiting_offers()
        count = len(self.waiting)
        line = f"{count} {'offer' if count == 1 else 'offers'} waiting to be matched (score >= {config.MIN_SCORE})"
        if self.without_text:
            line += f"; {self.without_text} without ad text cannot be matched"
        self.query_one("#run-what", Static).update(Text(
            f"{line}\nm  Match them, best score first, against your profile (local models only)"))
