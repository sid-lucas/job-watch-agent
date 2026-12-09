"""The Match tab: the offers waiting to be matched (score of at least MIN_SCORE, not matched yet), best
score first, compared with the profile (local models only); with R, once confirmed, the matches to redo
instead (↻ in the Offers tab: their requirements or the profile changed since). Enter on a row: the detail
of that offer (as in the Offers tab). Stopped after the current offer on request, or at once (the match in
progress not written; its requirements are kept once read).
Its lines and results hold personal data: shown here only, never written to the run journal, which gets
only the lines built by matching/run.py (label, percent, models, time, errors).
"""
import time

from rich.text import Text
from textual.binding import Binding
from textual.widgets import DataTable, Static

from job_watch import checks, config, report
from job_watch.matching.run import (OfferRun, journal_end, journal_offer, journal_start, match_with_profile,
                                    offers_to_redo, waiting_offers)
from job_watch.tui.confirm import ConfirmScreen
from job_watch.tui.detail import DetailScreen
from job_watch.tui.run_base import TIME_WIDTH, RunScreen, duration
from job_watch.tui.table import MATCH_CELL_WIDTH, Column, OfferTable, OpenTable, match_cell, spinner_cell


MATCH_COLUMNS = [Column("Match", width=MATCH_CELL_WIDTH), Column("Company", config.TUI_COMPANY_WIDTH), Column("Title", config.TUI_TITLE_WIDTH),
                 Column("Time", width=TIME_WIDTH), Column("Note", config.TUI_NOTE_WIDTH)]
REASONS = {"no_text": "no ad text stored", "no_requirement": "no requirement found in the ad",
           "requirements_only": "requirements only"}


def note(run: OfferRun) -> str:
    """Stored results, blocking gaps (with "!"), or why the offer was not matched."""
    if run.status == "matched":
        parts = ["stored"] if run.matching.reused else []
        if run.matching.score.excluded:
            parts.append("✗ " + "; ".join(run.matching.score.excluded))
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
    return (match_cell(app, score.percent if score else None, score.blocking if score else [], musts,
                       score.excluded if score else [], score.parts.capped if score else []),
            run.offer["company"], run.offer["title"], duration(run.requirements_seconds + run.match_seconds),
            note(run))


class MatchScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "match", "match", MATCH_COLUMNS, "offer"
    TABLE = OpenTable                           # Enter: the detail of the offer of the row
    GEMINI_CHAIN = "REQUIREMENTS_CHAIN"         # the requirements of the ads (the comparison is local)
    START_ACTIONS = ("match", "match_redo")
    BINDINGS = [Binding("r", "match", "Run"), Binding("R", "match_redo", "Run, redo"),
                Binding("x", "stop", "Stop after this offer"), Binding("x", "stop_now", "Stop now")]

    def __init__(self):
        super().__init__()
        self.waiting: list[dict] = []           # offers waiting to be matched, best score first
        self.redo: list[dict] = []              # matched offers to match again (↻), best score first
        self.without_text = 0                   # kept offers not matched that have no ad text
        self.runs: list[OfferRun] = []          # finished offers, in the order they finished
        self.stage = ""
        self.started = 0.0

    def reset(self) -> None:
        self.runs, self.current = [], None
        self.query_one("#run-results", OfferTable).full_widths = True     # rows added one by one

    def setup_reason(self) -> str:
        return checks.reason("match", self.app.setup)       # Ollama and the models of MATCH_CHAIN

    def nothing_to_do(self) -> str:
        return "" if self.waiting or self.redo else f"All offers with score >= {config.MIN_SCORE} are matched."

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """r greyed without an offer waiting, R without a match to redo (each its own reason)."""
        found = super().check_action(action, parameters)
        if found and ((action == "match" and not self.waiting) or (action == "match_redo" and not self.redo)):
            return None
        return found

    def key_reason(self, key: str) -> str:
        if self.app.task or self.reason():
            return super().key_reason(key)
        if key == "r" and not self.waiting:
            return f"No offer waiting to be matched; [R] matches again the {len(self.redo)} to redo."
        if key == "R" and not self.redo:
            return "No match to redo: the requirements and the profile are those they were matched on."
        return ""

    def on_screen_resume(self) -> None:
        self.show_what()                        # a collect may have added offers
        super().on_screen_resume()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter on a row: the detail of that offer, the same screen as in the Offers tab (Esc comes back)."""
        event.stop()
        key = event.row_key.value
        offer = self.current if key == "current" else None
        offer_id = offer["id"] if offer is not None else (int(key) if key and key.isdigit() else None)
        if offer_id is not None:
            self.app.push_screen(DetailScreen(offer_id, tab=self.TAB))

    def action_match(self) -> None:
        if self.app.task:
            return
        self.show_what()
        if not self.waiting:
            return
        offers = list(self.waiting)
        self.start(len(offers), f"Matching {len(offers)} offers...", lambda: self.worker(offers))

    def action_match_redo(self) -> None:
        """R: the matches to redo done again, once confirmed (their requirements may be read again with Gemini)."""
        if self.app.task:
            return
        self.show_what()
        if not self.redo:
            return
        offers = list(self.redo)

        def start(yes: bool) -> None:
            if yes and not self.app.task:
                self.start(len(offers), f"Matching {len(offers)} offers again...",
                           lambda: self.worker(offers, redo=True))
        self.app.push_screen(ConfirmScreen(
            f"Match {len(offers)} {'offer' if len(offers) == 1 else 'offers'} again?",
            "Their requirements or your profile changed since they were matched. Each one is compared again on "
            "the local model (slow); requirements whose instructions changed are read again, which spends "
            "Gemini quota."), start)

    def worker(self, offers: list[dict], redo: bool = False) -> None:
        call = self.app.call_from_thread
        before = journal_start(f"terminal app, match{' again' if redo else ''}", len(offers))
        runs: list[OfferRun] = []

        def done(index: int, run: OfferRun) -> None:
            runs.append(run)
            journal_offer(run)
            call(self.offer_done, run)
        try:
            with report.echo_to(lambda line: call(self.add_line, line)), report.unjournaled():
                match_with_profile(
                    offers, log=lambda line: call(self.add_line, line),
                    on_start=lambda index, offer: call(self.offer_started, index, len(offers), offer),
                    on_requirements=lambda index, run: call(self.requirements_done, run),
                    on_done=done, stop=self.stop_requested.is_set)
            journal_end(runs, len(offers), before, stopped=self.stop_words(len(runs), len(offers)))
            call(self.finished, runs, len(offers), "")
        except (Exception, SystemExit) as error:     # SystemExit: a cloud model in MATCH_CHAIN, no profile
            journal_end(runs, len(offers), before, error=error)
            call(self.finished, [], len(offers), f"{type(error).__name__}: {error}")
        finally:
            report.close_log()

    def stop_words(self, done: int, total: int) -> str:
        """Why the run ended before its last offer, for the journal ("" when it did not)."""
        if done >= total:
            return ""
        return "stopped now (x)" if self.stopped_now() else "stopped after the current offer (x)"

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
        """A finished offer: its row under the one in progress, the latest first (as the Collect tab)."""
        self.advance()
        self.runs.append(run)
        self.current = None
        self.draw_results()

    def finished(self, runs: list[OfferRun], total: int, error: str) -> None:
        matched = sum(run.status == "matched" for run in runs)
        if error:
            self.end(f"Stopped: {error}")
        elif len(runs) < total and self.stopped_now():
            self.end(f"Stopped now after {len(runs)} of {total} offers: {matched} matched. The offer in progress "
                     "is matched again on the next run (its requirements are kept once read).")
        elif len(runs) < total:
            self.end(f"Stopped after {len(runs)} of {total} offers: {matched} matched.")
        else:
            self.end(f"Done: {matched} of {total} offers matched.")
        self.show_what()
        self.task_changed()

    def current_start(self) -> float:
        return self.started

    def draw_results(self) -> None:
        """The offer being matched first (indicator, time so far, step), then the finished ones, the latest
        first: each new row pushes the others down."""
        rows = [result_cells(self.app, run) for run in self.runs[::-1]]
        keys = [str(run.offer["id"]) for run in self.runs[::-1]]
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
        self.redo = offers_to_redo()
        count = len(self.waiting)
        line = f"{count} {'offer' if count == 1 else 'offers'} waiting to be matched (score >= {config.MIN_SCORE})"
        if self.without_text:
            line += f"; {self.without_text} without ad text cannot be matched"
        line += "\n[r] Match them, best score first, against your profile (local models only)"
        if self.redo:
            redo = len(self.redo)
            line += (f"\n{redo} {'match' if redo == 1 else 'matches'} to redo (↻): requirements or profile changed "
                     "since\n[R] Match them again")
        self.query_one("#run-what", Static).update(Text(line))
