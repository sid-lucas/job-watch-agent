"""The filter of the Offers tab ([f], on top of it): the labels, the statuses (Hidden is the status "dismissed"),
the matches to redo only, the score and the match from a value, one company, and how recently first seen.
Gives the new filter when applied (Enter), None when cancelled (Esc).

Keys: Tab / Shift+Tab move between the boxes and the lists, Space ticks a box or opens a list (Enter
chooses in an open list), Enter applies, r resets to the default filter, Esc cancels.
"""
from rich.text import Text
from textual.actions import SkipAction
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Checkbox, Footer, Select, Static
from textual.widgets._select import SelectOverlay

from job_watch import config
from job_watch.tui.offer_view import (DAYS_CHOICES, LABEL_CHOICES, MATCH_CHOICES, STATUS_WORDS, OfferFilter,
                                      score_choices)

ANY = -1                                        # the value "any" of a list (a Select value cannot be None)


class FilterScreen(ModalScreen[OfferFilter | None]):
    BINDINGS = [Binding("enter", "apply", "Apply", priority=True), Binding("r", "reset", "Reset"),
                Binding("escape", "cancel", "Cancel")]

    def __init__(self, current: OfferFilter, companies: list[str]):
        super().__init__()
        self.current = current
        self.companies = sorted(set(companies) | ({current.company} if current.company else set()), key=str.casefold)

    def compose(self) -> ComposeResult:
        with Vertical(id="filter-box"):
            yield Static(Text("Filter the offers", style="bold"))
            with Horizontal(classes="filter-line"):
                yield Static("Label", classes="filter-name")
                for index, name in enumerate(LABEL_CHOICES):
                    yield Checkbox(Text(name), id=f"label-{index}", compact=True)
            with Horizontal(classes="filter-line"):
                yield Static("Status", classes="filter-name")
                for status, word in STATUS_WORDS.items():
                    yield Checkbox(Text(word), id=f"status-{status}", compact=True)
            with Horizontal(classes="filter-line"):
                yield Static("Match", classes="filter-name")
                yield Checkbox(Text("Only matches to redo (↻)"), id="redo-only", compact=True)
            with Horizontal(classes="filter-line"):
                yield Static("Score >=", classes="filter-name")
                yield Select([(f"any ({config.MIN_SCORE})", ANY), *((str(v), v) for v in score_choices(self.current.min_score))],
                             allow_blank=False, compact=True, id="min-score")
                yield Static("Match >=", classes="filter-name filter-next")
                yield Select([("any", ANY), *((f"{v}%", v) for v in sorted({*MATCH_CHOICES} | (
                              {self.current.min_match} if self.current.min_match is not None else set())))],
                             allow_blank=False, compact=True, id="min-match")
            with Horizontal(classes="filter-line"):
                yield Static("Company", classes="filter-name")
                yield Select([("all", ""), *((name, name) for name in self.companies)], allow_blank=False,
                             compact=True, id="company")
            with Horizontal(classes="filter-line"):
                yield Static("First seen", classes="filter-name")
                yield Select([("any time", ANY), *((f"within {w}" if d else w, d) for d, w in sorted({
                              **DAYS_CHOICES, **({self.current.days: f"{self.current.days} days"}
                                                 if self.current.days not in (None, *DAYS_CHOICES) else {})}.items()))],
                             allow_blank=False, compact=True, id="days")
            yield Static(Text("[TAB] next · [SPACE] tick, or open a list · [ENTER] apply · [r] reset · [ESC] cancel"),
                         id="filter-help")
        yield Footer()

    def on_mount(self) -> None:
        self.show(self.current)
        self.query_one("#label-0", Checkbox).focus()

    def show(self, found: OfferFilter) -> None:
        """The boxes and lists set to a filter."""
        for index, name in enumerate(LABEL_CHOICES):
            self.query_one(f"#label-{index}", Checkbox).value = name in found.labels
        for status in STATUS_WORDS:
            self.query_one(f"#status-{status}", Checkbox).value = status in found.statuses
        self.query_one("#redo-only", Checkbox).value = found.redo_only
        self.query_one("#min-score", Select).value = ANY if found.min_score is None else found.min_score
        self.query_one("#min-match", Select).value = ANY if found.min_match is None else found.min_match
        self.query_one("#company", Select).value = found.company
        self.query_one("#days", Select).value = ANY if found.days is None else found.days

    def chosen(self) -> OfferFilter:
        def value(name: str) -> int | None:
            found = self.query_one(name, Select).value
            return None if found == ANY else found
        return OfferFilter(
            labels=[name for index, name in enumerate(LABEL_CHOICES) if self.query_one(f"#label-{index}", Checkbox).value],
            statuses=[status for status in STATUS_WORDS if self.query_one(f"#status-{status}", Checkbox).value],
            redo_only=self.query_one("#redo-only", Checkbox).value, min_score=value("#min-score"),
            min_match=value("#min-match"), company=self.query_one("#company", Select).value, days=value("#days"))

    def in_a_list(self) -> bool:
        """An open list has the keys (Enter chooses in it, letters search it)."""
        return isinstance(self.focused, SelectOverlay)

    def action_apply(self) -> None:
        if self.in_a_list():
            raise SkipAction()
        self.dismiss(self.chosen())

    def action_reset(self) -> None:
        if self.in_a_list():
            raise SkipAction()
        self.show(OfferFilter())

    def action_cancel(self) -> None:
        self.dismiss(None)
