"""Add a company, opened on top of the Collect tab: a Name (needed) and a Context (optional), checked
against the registry (registry/add_company.py, step 1). The next steps (identify the company on the
web, find its careers page) come later: for now the form says so and adds nothing."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Static

from job_watch.registry.add_company import AddRequest, CheckResult, check
from job_watch.tui.table import tone

NEXT_STEP = "Not in your list yet. Searching the web comes in the next step."


def result_text(result: CheckResult) -> str:
    """What the check says to the user (names from the registry and the typed text, plain text)."""
    if result.next_step == "identify":
        return NEXT_STEP
    found = result.found
    how = {"name": "", "alias": f" (matched its alias “{found.matched}”)",
           "close": f" (closest name: “{found.matched}”)"}[found.how]
    status = "" if found.status == "ok" else f" Its registry status is “{found.status}”: it is not collected."
    return (f"Already in your list as “{found.name}”{how}.{status} Another company with this name? Add some "
            f"context (city, field...) and press Enter again.")


class AddCompanyScreen(ModalScreen):
    """Enter checks the company (from either field); Esc closes."""
    BINDINGS = [Binding("escape", "app.pop_screen", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(id="add-box"):
            yield Static(Text("Add a company", style="bold"))
            yield Input(placeholder="Name (needed)", id="add-name")
            yield Input(placeholder="Context (optional): city, field, website... to tell it from another one",
                        id="add-context")
            yield Static(Text("Enter: check · Esc: close"), id="add-help")
            yield Static(id="add-result")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#add-name", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        name = self.query_one("#add-name", Input).value.strip()
        result = self.query_one("#add-result", Static)
        if not name:
            result.update(Text("A name is needed.", style=tone(self.app, "warning")))
            self.query_one("#add-name", Input).focus()
            return
        checked = check(AddRequest(name=name, context=self.query_one("#add-context", Input).value.strip()))
        color = "warning" if checked.next_step == "already_listed" else "foreground-muted"
        result.update(Text(result_text(checked), style=tone(self.app, color)))
