"""The list of the career sites that a collection may read: one checkbox per company of the registry
that can be collected (status "ok", with a job list), opened on top of the Collect tab. The choice is
kept in memory only (lost when the app quits)."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, SelectionList, Static
from textual.widgets.selection_list import Selection


class CompaniesScreen(ModalScreen[set[str]]):
    """Space ticks or unticks the selected company, a ticks all, n unticks all; Esc closes and gives the
    companies left unticked."""
    BINDINGS = [Binding("escape", "done", "Done"), Binding("a", "all", "Tick all"),
                Binding("n", "none", "Untick all")]

    def __init__(self, companies: list[str], unticked: set[str]):
        super().__init__()
        self.companies = companies
        self.unticked = unticked

    def compose(self) -> ComposeResult:
        with Vertical(id="companies-box"):
            yield Static(Text("Career sites to collect: space ticks or unticks the selected company."),
                         id="companies-help")
            yield SelectionList[str](*(Selection(Text(name), name, name not in self.unticked)
                                       for name in self.companies), id="companies")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#companies", SelectionList).focus()

    def action_all(self) -> None:
        self.query_one("#companies", SelectionList).select_all()

    def action_none(self) -> None:
        self.query_one("#companies", SelectionList).deselect_all()

    def action_done(self) -> None:
        ticked = set(self.query_one("#companies", SelectionList).selected)
        self.dismiss({name for name in self.companies if name not in ticked})
