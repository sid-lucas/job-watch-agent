"""The Display panel of the Offers tab ([f], on top of it, a compact window): every display option in groups.
Views (presets: To apply, New, All: one choice applies a whole preset), the offers per company (a list: the
best 1, 2 or 3, or all), the labels shown, then the other filters (statuses, matches to redo, score, match, company, first
seen). Any change of an option makes the view Custom. The sort is not here: a click on a column header (a view
chosen sets its first sort). Logic in tui/offer_view.py (without Textual).
Gives the new view when applied ([f] again or Enter), None when cancelled (Esc).

Keys: Tab / Shift+Tab move between the groups, the arrows within a group, Space ticks a box, chooses an
option or opens a list (Enter chooses in an open list), [f] or Enter applies, r resets to the view To apply,
Esc cancels.
"""
from rich.text import Text
from textual.actions import SkipAction
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Checkbox, Footer, RadioButton, RadioSet, Select, Static
from textual.widgets._select import SelectOverlay

from job_watch import config
from job_watch.tui.offer_view import (CUSTOM, DAYS_CHOICES, LABEL_CHOICES, LABEL_WORDS, MATCH_CHOICES, PER_COMPANY,
                                      PRESETS, STATUS_WORDS, OfferFilter, OffersView, preset, score_choices,
                                      view_name, with_options)

ANY = -1                                        # the value "any" of a list (a Select value cannot be None)
VIEWS = (*PRESETS, CUSTOM)
LABEL_LINES = (LABEL_CHOICES[:3], LABEL_CHOICES[3:])            # two lines: no box cut in a narrow terminal


def _key(text: str) -> str:
    return text.lower().replace(" ", "-")


class Choice(RadioSet):
    """A radio set whose button can also be chosen by the code, with no message: a change made while a message
    of a radio set is handled sends none (Textual prevents them there), so the set would not know its button."""

    def choose(self, button_id: str) -> None:
        with self.prevent(RadioButton.Changed):
            for button in self.query(RadioButton):
                button.value = button.id == button_id
        self._pressed_button = self.query_one(f"#{button_id}", RadioButton)     # no public setter in Textual


class DisplayScreen(ModalScreen[OffersView | None]):
    BINDINGS = [Binding("f", "apply", "Apply", priority=True), Binding("enter", "apply", "Apply", priority=True),
                Binding("r", "reset", "Reset"), Binding("escape", "cancel", "Cancel")]

    def __init__(self, current: OffersView, companies: list[str]):
        super().__init__()
        self.current = current
        found = current.filter
        self.companies = sorted(set(companies) | ({found.company} if found.company else set()), key=str.casefold)

    def compose(self) -> ComposeResult:
        found = self.current.filter
        with Vertical(id="display-box"):
            yield Static(Text("Display of the offers", style="bold"), classes="display-title")
            with Horizontal(classes="display-line"):
                yield Static("View", classes="display-name")
                yield Choice(*(RadioButton(Text(name), id=f"view-{_key(name)}", compact=True) for name in VIEWS),
                               id="views", compact=True)
            with Horizontal(classes="display-line"):
                yield Static("Offers per company", classes="display-name")
                yield Select([(words, ANY if count is None else count) for count, words in PER_COMPANY.items()],
                             allow_blank=False, compact=True, id="per-company")
            for line, names in enumerate(LABEL_LINES):
                with Horizontal(classes="display-line display-gap" if not line else "display-line"):
                    yield Static("Labels" if not line else "", classes="display-name")
                    for name in names:
                        yield Checkbox(Text(LABEL_WORDS.get(name, name)), id=f"label-{LABEL_CHOICES.index(name)}",
                                       compact=True)
            yield Static(Text("More filters", style="bold"), classes="display-group")
            with Horizontal(classes="display-line"):
                yield Static("Status", classes="display-name")
                for status, word in STATUS_WORDS.items():
                    yield Checkbox(Text(word), id=f"status-{status}", compact=True)
            with Horizontal(classes="display-line"):
                yield Static("", classes="display-name")
                yield Checkbox(Text("Only matches to redo (↻)"), id="redo-only", compact=True)
            with Horizontal(classes="display-line display-gap"):
                yield Static("Score >=", classes="display-name")
                yield Select([(f"any ({config.MIN_SCORE})", ANY), *((str(v), v) for v in score_choices(found.min_score))],
                             allow_blank=False, compact=True, id="min-score")
                yield Static("Match >=", classes="display-next")
                yield Select([("any", ANY), *((f"{v}%", v) for v in sorted({*MATCH_CHOICES} | (
                              {found.min_match} if found.min_match is not None else set())))],
                             allow_blank=False, compact=True, id="min-match")
            with Horizontal(classes="display-line"):
                yield Static("Company", classes="display-name")
                yield Select([("all", ""), *((name, name) for name in self.companies)], allow_blank=False,
                             compact=True, id="company")
                yield Static("First seen", classes="display-next")
                yield Select([("any time", ANY), *((f"within {w}" if d else w, d) for d, w in sorted({
                              **DAYS_CHOICES, **({found.days: f"{found.days} days"}
                                                 if found.days not in (None, *DAYS_CHOICES) else {})}.items()))],
                             allow_blank=False, compact=True, id="days")
            yield Static(Text("[TAB] next · [SPACE] tick or open · [f] [ENTER] apply · [r] reset · [ESC] cancel"),
                         id="display-help")
        yield Footer(compact=True)

    def on_mount(self) -> None:
        self.show(self.current)
        self.query_one("#views", RadioSet).focus()

    def show(self, view: OffersView) -> None:
        """Every option set to a view (the boxes and lists send their messages: the view is named again, the
        same one)."""
        found = view.filter
        self.since_visit = found.since_visit        # set by the view New only (no box of its own)
        self.query_one("#per-company", Select).value = ANY if view.per_company is None else view.per_company
        for index, name in enumerate(LABEL_CHOICES):
            self.query_one(f"#label-{index}", Checkbox).value = name in found.labels
        for status in STATUS_WORDS:
            self.query_one(f"#status-{status}", Checkbox).value = status in found.statuses
        self.query_one("#redo-only", Checkbox).value = found.redo_only
        self.query_one("#min-score", Select).value = ANY if found.min_score is None else found.min_score
        self.query_one("#min-match", Select).value = ANY if found.min_match is None else found.min_match
        self.query_one("#company", Select).value = found.company
        self.query_one("#days", Select).value = ANY if found.days is None else found.days
        self.show_name()

    def show_name(self) -> None:
        """The view these options make, its radio button on (Custom when no preset gives them)."""
        self.query_one("#views", Choice).choose(f"view-{_key(view_name(self.chosen()))}")

    def chosen(self) -> OffersView:
        """The options shown (the sort of the view the panel was opened on: see with_options)."""
        def value(name: str) -> int | None:
            found = self.query_one(name, Select).value
            return None if found == ANY else found

        return OffersView(
            filter=OfferFilter(
                labels=[name for index, name in enumerate(LABEL_CHOICES) if self.query_one(f"#label-{index}", Checkbox).value],
                statuses=[status for status in STATUS_WORDS if self.query_one(f"#status-{status}", Checkbox).value],
                redo_only=self.query_one("#redo-only", Checkbox).value, min_score=value("#min-score"),
                min_match=value("#min-match"), company=self.query_one("#company", Select).value, days=value("#days"),
                since_visit=self.since_visit),
            per_company=value("#per-company"),
            sort=self.current.sort, reverse=self.current.reverse)

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        """A view chosen: its whole preset (Custom: nothing to apply, the view named again); another option:
        the view named again."""
        name = next((name for name in VIEWS if f"view-{_key(name)}" == event.pressed.id), CUSTOM)
        if event.radio_set.id == "views" and name != CUSTOM:
            self.show(preset(name))
        else:
            self.show_name()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.show_name()

    def on_select_changed(self, event: Select.Changed) -> None:
        self.show_name()

    def in_a_list(self) -> bool:
        """An open list has the keys (Enter chooses in it, letters search it)."""
        return isinstance(self.focused, SelectOverlay)

    def action_apply(self) -> None:
        if self.in_a_list():
            raise SkipAction()
        self.dismiss(with_options(self.current, self.chosen()))

    def action_reset(self) -> None:
        if self.in_a_list():
            raise SkipAction()
        self.show(preset(PRESETS[0]))

    def action_cancel(self) -> None:
        self.dismiss(None)
