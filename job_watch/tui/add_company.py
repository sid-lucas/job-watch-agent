"""Add a company, opened on top of the Collect tab: a Name (needed) and a Context (optional).

Enter checks the registry first (registry/add_company.py, step 1). Not found, or a context given for
another company: the web search starts at once (asking to add a company is the agreement to spend one
Serper request; every other use of Serper asks first), then the LLM identifies it (registry/identify.py,
step 2), in a worker thread. The proposals are shown with their source link: y (or 1 to 3) chooses,
n goes back to the context. The careers page (step 3) comes later: nothing is written here.
"""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Static

from job_watch import report
from job_watch.registry.add_company import AddRequest, CheckResult, check
from job_watch.registry.identify import Identified, identify
from job_watch.registry.store import load_registry
from job_watch.tui.table import SPINNER, SPINNER_SECONDS, tone

NOT_IDENTIFIED = "Could not identify this company from the search results. Add context and try again."
LOCAL_MODEL = "Gemini unavailable: using the local model, results may be less accurate."
NEXT_STEP = "Finding its careers page comes in the next step."
CHECK_WEBSITE = "Its website is not confirmed: the next step will ask you to confirm it first."
# How each website status is shown after the domain: (words, theme color or None)
WEBSITE = {"confirmed": ("website confirmed", "success"), "likely": ("", None),
           "unconfirmed": ("website not confirmed", "warning"), "unknown": ("website unknown", "warning")}


def listed_text(result: CheckResult) -> str:
    """Step 1 found the company in the registry (names from the registry and the typed text, plain text)."""
    found = result.found
    how = {"name": "", "alias": f" (matched its alias “{found.matched}”)",
           "close": f" (closest name: “{found.matched}”)"}[found.how]
    status = "" if found.status == "ok" else f" Its registry status is “{found.status}”: it is not collected."
    return (f"Already in your list as “{found.name}”{how}.{status} Another company with this name? "
            f"Add context and press Enter.")


class AddCompanyScreen(ModalScreen):
    """Enter checks the company (from either field); y / 1-3 choose a proposal, n adds context; Esc closes."""
    BINDINGS = [Binding("escape", "app.pop_screen", "Close"), Binding("y", "choose(1)", "Yes"),
                Binding("1", "choose(1)", "1", show=False), Binding("2", "choose(2)", "2", show=False),
                Binding("3", "choose(3)", "3", show=False), Binding("n", "no", "No, add context")]

    def __init__(self):
        super().__init__()
        self.identified: Identified | None = None       # the proposals waiting for a choice
        self.busy = False
        self.stage = ""
        self.tick = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="add-box"):
            yield Static(Text("Add a company", style="bold"))
            yield Input(placeholder="Name (needed)", id="add-name")
            yield Input(placeholder="Context (optional, public information only): city, field, website...",
                        id="add-context")
            yield Static(Text("Enter: check · Esc: close"), id="add-help")
            yield Static(id="add-result")
            yield Static(id="add-usage")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#add-name", Input).focus()
        self.set_interval(SPINNER_SECONDS, self.spin)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """y, 1-3 and n only while proposals wait for a choice (and as many numbers as proposals)."""
        if action == "choose":
            return True if self.identified and parameters[0] <= len(self.identified.proposals) else None
        if action == "no":
            return True if self.identified else None
        return True

    def show(self, text: Text | str) -> None:
        self.query_one("#add-result", Static).update(text)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.busy:
            return
        name = self.query_one("#add-name", Input).value.strip()
        self.identified = None
        self.query_one("#add-usage", Static).update("")
        if not name:
            self.show(Text("A name is needed.", style=tone(self.app, "warning")))
            self.query_one("#add-name", Input).focus()
            return
        request = AddRequest(name=name, context=self.query_one("#add-context", Input).value.strip())
        registry = load_registry()
        checked = check(request, registry)
        if checked.next_step == "already_listed":
            self.show(Text(listed_text(checked), style=tone(self.app, "warning")))
            return
        self.busy, self.stage = True, "Searching the web…"
        for field in self.query(Input):
            field.disabled = True
        self.run_worker(lambda: self.identify_worker(request, registry), thread=True, exclusive=True)

    def identify_worker(self, request: AddRequest, registry: dict) -> None:
        call = self.app.call_from_thread
        with report.echo_to(lambda line: None):          # no line of the run on the terminal under the app
            found = identify(request, registry, on_stage=lambda text: call(setattr, self, "stage", text))
        call(self.identified_done, found)

    def spin(self) -> None:
        if self.busy:
            self.tick += 1
            text = Text(SPINNER[self.tick % len(SPINNER)], style=tone(self.app, "accent"))
            self.show(text + Text(f" {self.stage}"))

    def identified_done(self, found: Identified) -> None:
        self.busy = False
        for field in self.query(Input):
            field.disabled = False
        muted = tone(self.app, "foreground-muted", "dim")
        usage = Text(f"{found.serper_requests} Serper request used", style=muted)
        if found.local:
            usage.append("\n" + LOCAL_MODEL, style=tone(self.app, "warning"))
        self.query_one("#add-usage", Static).update(usage)
        if found.failure or not found.proposals:
            reason = f" ({found.failure})" if found.failure else ""
            self.show(Text(NOT_IDENTIFIED + reason, style=tone(self.app, "warning")))
            self.query_one("#add-context", Input).focus()
            return
        self.identified = found
        text = Text()
        several = len(found.proposals) > 1
        for number, proposal in enumerate(found.proposals, 1):
            text.append(f"{number}. " if several else "", style="bold")
            text.append(proposal.name, style="bold")
            text.append(f" — {proposal.description}")
            words, color = WEBSITE[proposal.website_status]
            site = " · ".join(part for part in (proposal.website, words) if part)
            text.append(f" ({site})\n", style=tone(self.app, color) if color else "")
            if proposal.parent_group:
                text.append(f"   part of {proposal.parent_group}\n", style=muted)
            text.append(f"   source: {proposal.source}\n", style=muted)
            if proposal.listed_as:
                text.append(f"   This is “{proposal.listed_as}”, already in your list.\n",
                            style=tone(self.app, "warning"))
        text.append("1-3: choose · n: no, add context" if several else "Is this the company? y: yes · n: no, add context")
        self.show(text)
        self.set_focus(None)                             # y, n, 1-3 go to the form, not to a field
        self.refresh_bindings()

    def action_choose(self, number: int) -> None:
        if not self.identified or number > len(self.identified.proposals):
            return
        proposal = self.identified.proposals[number - 1]
        self.identified = None
        if proposal.listed_as:
            self.show(Text(f"“{proposal.listed_as}” is already in your list: nothing to add.",
                           style=tone(self.app, "warning")))
        elif proposal.website_status in ("unconfirmed", "unknown"):
            self.show(Text(f"{proposal.name}. {NEXT_STEP} {CHECK_WEBSITE}", style=tone(self.app, "warning")))
        else:
            self.show(Text(f"{proposal.name} ({proposal.website}). {NEXT_STEP}"))
        self.refresh_bindings()

    def action_no(self) -> None:
        self.identified = None
        self.show(Text("Add context to tell it apart, then press Enter.", style=tone(self.app, "foreground-muted", "dim")))
        self.query_one("#add-context", Input).focus()
        self.refresh_bindings()
