"""The list of the career sites that a collection may read: one checkbox per company of the registry
that can be collected (status "ok", with a job list), opened on top of the Collect tab, with a search
on the names and aliases. The choice is kept in memory only (lost when the app quits).

Keys: letters always go to the search (the list follows as you type, without case or accents); down or
Enter moves to the list, where space ticks or unticks the highlighted company; up on its first line, or
a letter, goes back to the search. Ctrl+A / Ctrl+N tick / untick the companies shown (the filtered
ones). Esc clears the search, a second Esc closes the list.
"""
import unicodedata

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.events import Key
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, SelectionList, Static
from textual.widgets.selection_list import Selection


def folded(text: str) -> str:
    """Text for the search: no case, no accents ("Société" -> "societe")."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def matches(query: str, name: str, aliases: list[str]) -> bool:
    """A part of the name or of an alias, without case or accents; an empty search matches all."""
    wanted = folded(query.strip())
    return not wanted or any(wanted in folded(text) for text in (name, *aliases))


class CompanyList(SelectionList[str]):
    """The filtered list: up on its first line, or a letter, goes back to the search."""

    def on_key(self, event: Key) -> None:
        search = self.screen.query_one("#company-search", Input)
        if event.key == "up" and (self.highlighted or 0) == 0:
            event.stop()
            event.prevent_default()
            search.focus()
        elif event.is_printable and event.character and event.character != " ":
            event.stop()
            event.prevent_default()
            search.value += event.character
            search.cursor_position = len(search.value)
            search.focus()


class CompaniesScreen(ModalScreen[set[str]]):
    """Gives, when closed, the companies left unticked."""
    BINDINGS = [Binding("escape", "back", "Clear search / close"),
                Binding("ctrl+a", "all", "Tick shown", priority=True),
                Binding("ctrl+n", "none", "Untick shown", priority=True)]

    def __init__(self, companies: list[tuple[str, list[str]]], unticked: set[str]):
        """companies: (name, aliases) in registry order."""
        super().__init__()
        self.companies = companies
        self.ticked = {name for name, _aliases in companies if name not in unticked}
        self.shown: list[str] = [name for name, _aliases in companies]

    def compose(self) -> ComposeResult:
        with Vertical(id="companies-box"):
            yield Static(id="companies-selected")
            yield Input(placeholder="Search a name or an alias", id="company-search")
            yield Static(Text("Type to search; down: the list, space ticks or unticks; "
                              "ctrl+a / ctrl+n: tick / untick the companies shown; Esc: clear, then close."),
                         id="companies-help")
            yield CompanyList(id="companies")
        yield Footer()

    def on_mount(self) -> None:
        self.fill()
        self.query_one("#company-search", Input).focus()

    def fill(self) -> None:
        """The companies that match the search, with their ticks, and the counter."""
        query = self.query_one("#company-search", Input).value
        self.shown = [name for name, aliases in self.companies if matches(query, name, aliases)]
        companies = self.query_one("#companies", CompanyList)
        companies.clear_options()
        companies.add_options([Selection(Text(name), name, name in self.ticked) for name in self.shown])
        self.count()

    def count(self) -> None:
        total, selected = len(self.companies), len(self.ticked)
        shown = f"{len(self.shown)} shown, " if len(self.shown) < total else ""
        self.query_one("#companies-selected", Static).update(Text(f"{shown}{selected} of {total} selected"))

    def on_input_changed(self, event: Input.Changed) -> None:
        self.fill()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.to_the_list()

    def on_key(self, event: Key) -> None:
        if event.key == "down" and isinstance(self.focused, Input):
            event.stop()
            self.to_the_list()

    def to_the_list(self) -> None:
        companies = self.query_one("#companies", CompanyList)
        if self.shown:
            companies.focus()
            companies.highlighted = companies.highlighted or 0

    def on_selection_list_selection_toggled(self, event: SelectionList.SelectionToggled) -> None:
        """Space on a company: its tick is kept (self.ticked is the choice, the list only shows it)."""
        name = event.selection.value
        if name in event.selection_list.selected:
            self.ticked.add(name)
        else:
            self.ticked.discard(name)
        self.count()

    def action_all(self) -> None:
        """Tick the companies shown only."""
        self.ticked |= set(self.shown)
        self.query_one("#companies", CompanyList).select_all()
        self.count()

    def action_none(self) -> None:
        """Untick the companies shown only."""
        self.ticked -= set(self.shown)
        self.query_one("#companies", CompanyList).deselect_all()
        self.count()

    def action_back(self) -> None:
        """Esc: clear the search first; with an empty search, close the list."""
        search = self.query_one("#company-search", Input)
        if search.value:
            search.value = ""
            search.focus()
        else:
            self.dismiss({name for name, _aliases in self.companies if name not in self.ticked})
