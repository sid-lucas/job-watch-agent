"""The base of the tabs that run a long task (Collect, Match, Generate): one task at a time in the
whole app, in a worker thread, with a progress bar, the last 3 lines of the run and a table (the same
table as the Offers tab): the item in progress first, with the loading indicator, then one row per
finished item.

The reporter lines go to the screen while a task runs (report.echo_to), never to the terminal.

x stops after the current item; pressed again ("Stop now"), the item in progress is dropped at the next
safe point (stopping.py) and nothing of it is written.
"""
import threading
import time
from collections import deque

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.events import Key
from textual.widgets import ProgressBar, Static

from job_watch import stopping
from job_watch.tui.table import SPINNER_SECONDS, Column, OfferTable, spinner_cell, tone
from job_watch.tui.tabs import TabScreen, blocked_reason


TIME_WIDTH = 5                  # "12m05": the widest time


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


class RunScreen(TabScreen):
    """A tab that runs one long task (KIND) in a worker thread. The app runs one long task at a time
    (app.task): while one runs, the actions that start a task are greyed in every run tab, and those that
    change its settings are hidden; x stops the task of this tab after its current item, x again (Stop now)
    at once. Each tab binds both: x "stop" then x "stop_now"."""
    KIND = ""
    COLUMNS: list[Column] = []
    TABLE = OfferTable                          # the table of the results (OpenTable: Enter opens a row)
    STOP_AFTER = ""                             # "offer", "company": what s lets finish

    def __init__(self):
        super().__init__()
        self.running = False
        self.stop_requested = threading.Event()        # after the current item
        self.cancel_requested = threading.Event()      # now: the item in progress dropped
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
            yield self.TABLE(self.COLUMNS, id="run-results")
            yield Static(id="run-summary", classes="run-summary")

    def on_mount(self) -> None:
        self.show_what()
        self.query_one("#run-progress", ProgressBar).update(total=None)
        self.draw_results()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw_results())

    def on_unmount(self) -> None:
        self.stop_requested.set()
        self.cancel_requested.set()

    def on_screen_resume(self) -> None:
        self.task_changed()                     # a task may have started or ended in another tab

    def task_changed(self) -> None:
        """Keys greyed in the footer, and the reason in clear next to the actions: another tab runs its long
        task (warning color), or there is nothing to do (success color)."""
        super().task_changed()
        blocked, reason = self.query_one("#run-blocked", Static), self.reason()
        color = "warning" if blocked_reason(self.app.task, self.KIND) or self.setup_reason() else "success"
        blocked.update(Text(reason, style=tone(self.app, color)) if reason else "")
        blocked.display = bool(reason)

    def reason(self) -> str:
        """Why the start keys do nothing now ("" when they work, or while this tab runs its own task)."""
        if self.app.task:
            return blocked_reason(self.app.task, self.KIND)
        return self.setup_reason() or self.nothing_to_do()

    def setup_reason(self) -> str:
        """What the task needs outside Python and is missing (checks.py), "" when nothing is."""
        return ""

    def key_reason(self, key: str) -> str:
        """Why a key does nothing now ("" when it works): the start keys share the reason of the tab."""
        return self.reason() if key in self.start_keys() else ""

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
        reason = self.key_reason(event.key)
        if reason:
            event.stop()
            self.notify(reason, severity="warning", timeout=4, markup=False)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """Keys shown greyed when they do nothing now (one long task at a time in the app), hidden when they
        make no sense now (no change of its settings while a task runs, no stop without a task of this tab)."""
        if action == "stop":                    # then hidden: the same key stops now
            return None if not self.running else not self.stop_requested.is_set()
        if action == "stop_now":
            return self.running and self.stop_requested.is_set() and not self.cancel_requested.is_set()
        if action in self.START_ACTIONS:
            return None if self.app.task or self.reason() else True
        if action in self.SETTING_ACTIONS:
            return not self.app.task
        return True

    START_ACTIONS: tuple[str, ...] = ()         # start the task: greyed during a task, or with nothing to do
    SETTING_ACTIONS: tuple[str, ...] = ()       # change its settings: hidden during a task

    def action_stop(self) -> None:
        if self.running:
            self.stop_requested.set()
            self.query_one("#run-now", Static).update(Text(f"Stopping after the current {self.STOP_AFTER}..."))
            self.refresh_bindings()

    def action_stop_now(self) -> None:
        if self.running:
            self.cancel_requested.set()
            self.query_one("#run-now", Static).update(
                Text(f"Stopping now: the {self.STOP_AFTER} in progress is dropped, nothing of it written..."))
            self.refresh_bindings()

    def stopped_now(self) -> bool:
        return self.cancel_requested.is_set()

    def start(self, total: int, message: str, worker, kind: str = "") -> None:
        """Common start of a task: the app lock, the zone cleared, the progress bar, the indicator. The
        worker runs with the stop events of this tab (stopping.watch)."""
        self.running = True
        self.app.set_task(kind or self.KIND, total)
        self.stop_requested.clear()
        self.cancel_requested.clear()
        self.lines.clear()
        self.query_one("#run-lines", Static).update("")
        self.reset()
        self.draw_results()
        self.query_one("#run-progress", ProgressBar).update(total=total, progress=0)
        self.query_one("#run-now", Static).update(Text(message))
        self.refresh_bindings()
        self.tick = 0
        self.spinner = self.set_interval(SPINNER_SECONDS, self.spin)
        self.run_worker(lambda: self.watched(worker), thread=True, exclusive=True, group="run")

    def watched(self, worker) -> None:
        """The worker with the stop events of this tab. Each task catches a stop now where it can drop its
        item in progress; one that comes out anyway still ends the task."""
        with stopping.watch(self.cancel_requested, self.stop_requested):
            try:
                worker()
            except stopping.Cancelled:
                self.app.call_from_thread(self.end, "Stopped now.")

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
