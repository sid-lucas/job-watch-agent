"""The link check of the Offers tab ([c], on top of the tab): a small window that chooses the offers, says how
many and how long, checks their links, and says what it found. The check is the one of the collection and of
the detail (matching/links.check_offers: robots.txt, no protection worked around, a pause between two pages
of one site); an offer whose page is gone becomes Closed with why ("HTTP 404"); one that cannot be read
(blocked, an error) stays as it was and counts as unreachable.

Scopes: Selected (the offers ticked with Space; the default when one is), Displayed (the rows of the table, its
filters and its offers per company), All kept (every kept offer, whatever the display). Only the active
offers (new, seen) with a link are checked; a scope with none is greyed.

Keys: the arrows choose a scope, Enter starts (the window is the confirmation: the number of offers and the
estimated time are on it), Esc cancels. During the check: a progress bar, done / total and the time left; Esc
or x stops (what was checked is kept). At the end: the summary, Enter or Esc closes. The journal gets one line
at the start and one at the end (counts and time only).
"""
import threading
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, ProgressBar, RadioButton, RadioSet, Static

from job_watch import config, report, stopping
from job_watch.tui.data import check_links, links_estimate
from job_watch.tui.run_base import duration

SCOPES = {"selected": "Selected", "displayed": "Displayed", "all": "All kept"}


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def summary(checked: int, results: list[str]) -> str:
    """"12 checked, 1 closed, 2 unreachable (kept as before)"."""
    return (f"{checked} checked, {results.count('closed')} closed, "
            f"{results.count('unknown')} unreachable (kept as before)")


class LinkCheckScreen(ModalScreen[dict | None]):
    """Gives {"scope", "checked", "summary"} once a check ran (stopped or not), None when cancelled before."""
    BINDINGS = [Binding("enter", "go", "Check", priority=True), Binding("escape", "back", "Cancel"),
                Binding("x", "stop", "Stop", show=False)]

    def __init__(self, scopes: dict[str, list[dict]]):
        super().__init__()
        self.scopes = scopes                    # scope -> the offers to check, in their order
        self.scope = next((name for name in ("selected", "displayed", "all") if scopes[name]), "all")
        self.state = "choose"                   # choose, running, done
        self.cancel = threading.Event()
        self.results: list[str] = []            # ok, closed, unknown: one per link checked
        self.start = 0.0
        self.checked, self.line = 0, ""         # at the end: links checked, the summary

    def compose(self) -> ComposeResult:
        with Vertical(id="links-box"):
            yield Static(Text("Check the links of the offers", style="bold"), classes="display-title")
            yield RadioSet(*(RadioButton(Text(f"{words} ({len(self.scopes[name])})"), id=f"scope-{name}",
                                         value=name == self.scope, disabled=not self.scopes[name], compact=True)
                             for name, words in SCOPES.items()), id="scopes", compact=True)
            yield Static(id="links-estimate", classes="links-line")
            yield ProgressBar(id="links-progress", show_eta=False, show_percentage=False)
            yield Static(id="links-left", classes="links-line")
            yield Static(id="links-help", classes="links-help")
        yield Footer(compact=True)

    def on_mount(self) -> None:
        self.query_one("#links-progress").display = False
        self.query_one("#scopes", RadioSet).focus()
        self.show_choice()

    def offers(self) -> list[dict]:
        return self.scopes[self.scope]

    def show_choice(self) -> None:
        offers = self.offers()
        if offers:
            text = (f"{plural(len(offers), 'offer')} to check · about {duration(links_estimate(offers)).plain.strip()} "
                    f"({config.DETAIL_PAUSE_SECONDS:g} s between two pages of one site)")
        else:
            text = "No active offer with a link to check."
        self.query_one("#links-estimate", Static).update(Text(text))
        self.query_one("#links-help", Static).update(Text("[ENTER] Check · [ESC] Cancel"))

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        self.scope = event.pressed.id.removeprefix("scope-")
        self.show_choice()

    def action_go(self) -> None:
        """Enter: start the check of the scope chosen (choose), or close (done)."""
        if self.state == "done":
            self.close()
        elif self.state == "choose":
            if not self.offers():
                self.notify("No active offer with a link to check.", timeout=4)
                return
            self.run_check()

    def action_back(self) -> None:
        """Esc: cancel (choose), stop (running), close (done)."""
        if self.state == "choose":
            self.dismiss(None)
        elif self.state == "running":
            self.action_stop()
        else:
            self.close()

    def action_stop(self) -> None:
        if self.state == "running" and not self.cancel.is_set():
            self.cancel.set()
            self.query_one("#links-help", Static).update(
                Text("Stopping: the link in progress ends first (at most 15 s); the others checked are kept."))

    def run_check(self) -> None:
        offers = self.offers()
        self.state = "running"
        self.start = time.monotonic()
        self.query_one("#scopes").display = False
        self.query_one("#links-progress", ProgressBar).display = True
        self.query_one("#links-progress", ProgressBar).update(total=len(offers), progress=0)
        self.query_one("#links-help", Static).update(Text("[ESC] or [x] Stop (the links checked are kept)"))
        self.app.set_task("check-links", len(offers))
        self.show_progress()
        report.open_log()
        report.note(f"run: terminal app, check links ({SCOPES[self.scope]}): {plural(len(offers), 'offer')}, "
                    f"about {duration(links_estimate(offers)).plain.strip()}")
        self.run_worker(self.worker, thread=True, exclusive=True, group="links")

    def worker(self) -> None:
        call = self.app.call_from_thread
        try:
            with stopping.watch(self.cancel, self.cancel):
                checked, every = check_links(self.offers(), on_done=lambda offer, check: call(self.done, check.result),
                                             stop=self.cancel.is_set)
            call(self.finished, checked, every, "")
        except Exception as error:              # the checks written before stay
            call(self.finished, len(self.results), False, f"{type(error).__name__}: {error}")

    def done(self, result: str) -> None:
        self.results.append(result)
        self.app.task_done = len(self.results)
        self.query_one("#links-progress", ProgressBar).advance(1)
        self.show_progress()

    def show_progress(self) -> None:
        """"4/12 · about 20s left": the estimate of the links left, at the pace measured so far."""
        offers, done = self.offers(), len(self.results)
        left = links_estimate(offers[done:])
        if done:
            pace = (time.monotonic() - self.start) / max(links_estimate(offers[:done]), 0.001)
            left *= pace
        self.query_one("#links-estimate", Static).update(Text(f"Checking {plural(len(offers), 'link')}…"))
        self.query_one("#links-left", Static).update(Text(f"{done}/{len(offers)} · about {duration(left).plain.strip()} left"))

    def finished(self, checked: int, every: bool, error: str) -> None:
        self.state = "done"
        self.app.set_task(None)
        took = duration(time.monotonic() - self.start).plain.strip()
        ended = "Done" if every else f"Stopped ({error})" if error else "Stopped"
        self.line = f"{ended}: {summary(checked, self.results)}"
        report.note(f"check links: {self.line}, {took}")
        report.close_log()
        self.query_one("#links-estimate", Static).update(Text(self.line))
        self.query_one("#links-left", Static).update(Text(f"{checked}/{len(self.offers())} in {took}"))
        self.query_one("#links-help", Static).update(Text("[ENTER] or [ESC] Close"))
        self.checked = checked

    def close(self) -> None:
        self.dismiss({"scope": self.scope, "checked": self.checked, "summary": self.line})
