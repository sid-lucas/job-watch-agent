"""The Generate tab: the CV, the letter or both of every offer ticked in Offers (Space), one after the
other; an offer not matched is skipped ("Match first"), an offer whose documents asked are all written
is skipped ("Already generated"); stopped after the current offer on request. The row of the offer
being written turns in the Offers table too (app.working).
"""
import time

from rich.text import Text
from textual.binding import Binding
from textual.widgets import Static

from job_watch import checks, config, report, stopping
from job_watch.tui.data import QueueItem, docs_mark, generate_documents, queue_items, to_make
from job_watch.tui.run_base import TIME_WIDTH, RunScreen, duration
from job_watch.tui.table import Column, OfferTable, spinner_cell, tone


GENERATE_COLUMNS = [Column("State"), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
                    Column("Time", width=TIME_WIDTH), Column("Note", config.TUI_SOURCE_NOTE_WIDTH)]       # a long note, as in Collect
WHAT_WORDS = {"cv": "CV", "letter": "Letter", "both": "CV and letter"}
# v, t and b in the footer: one entry, "[v][t][b] CV, letter, both" (as in the detail of an offer)
DOCS = Binding.Group("CV, letter, both")


def stopped_note(make: str, stages: list[str]) -> str:
    """The note of the offer stopped now: the document in progress not written, the CV kept when its
    letter was in progress."""
    if make == "both" and stages[-1:] == ["letter"]:
        return "Stopped now: CV kept, letter not written"
    return f"Stopped now: {stages[-1] if stages else WHAT_WORDS[make]} not written"


class GenerateScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "generate", "queue", GENERATE_COLUMNS, "offer"
    GEMINI_CHAIN = "LETTER_PUBLIC_CHAIN"        # the public texts of the letter (the rest is local)
    START_ACTIONS = ("cv", "letter", "both")
    BINDINGS = [Binding("v", "cv", "CV only", group=DOCS), Binding("t", "letter", "Letter only", group=DOCS),
                Binding("b", "both", "CV and letter", group=DOCS), Binding("x", "stop", "Stop after this offer"),
                Binding("x", "stop_now", "Stop now")]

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

    def setup_reason(self) -> str:
        """What every key needs (the CV: Ollama, the models of MATCH_CHAIN, Typst)."""
        return checks.reason("generate", self.app.setup, what="cv")

    def what_reason(self, action: str) -> str:
        """The letter needs the models of LETTER_LOCAL_CHAIN too: t and b may be greyed alone."""
        return "" if self.app.task else checks.reason("generate", self.app.setup, what=action)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action in ("letter", "both") and self.what_reason(action):
            return None
        return super().check_action(action, parameters)

    def key_reason(self, key: str) -> str:
        action = {"t": "letter", "b": "both"}.get(key)
        return super().key_reason(key) or (self.what_reason(action) if action else "")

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
                stages = []                     # the documents of this offer started, in order
                call(self.offer_started, index, len(to_run), item)
                start = time.monotonic()
                try:
                    done = generate_documents(item.id, make, log=lambda line: call(self.add_line, line),
                                              on_stage=lambda name: (stages.append(name),
                                                                     call(self.stage_changed, item, name)))
                    failures = [f for f in (done.failure, f"CV: {done.cv_failure}" if done.cv_failure else "",
                                            f"letter: {done.letter_failure}" if done.letter_failure else "") if f]
                    holes = f" · {done.holes} text(s) to write by hand" if done.holes else ""
                    result = ("✗", "; ".join(failures)) if failures else ("✓", f"{WHAT_WORDS[make]} written{holes}")
                except stopping.Cancelled:      # the document in progress not written, its folder unchanged
                    call(self.offer_done, item, ("–", stopped_note(make, stages)), time.monotonic() - start)
                    break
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
        if self.stopped_now():
            self.end(f"Stopped now: {summary}; {len(self.waiting)} waiting not written "
                     "(a document stopped is never half written).")
        elif self.stop_requested.is_set() and self.waiting:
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
