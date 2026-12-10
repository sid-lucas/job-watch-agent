"""Add a company, opened on top of the Collect tab: a Name (needed) and a Context (optional).

Enter checks the registry first (registry/add_company.py, step 1). Found with a context given: "Is it
the same company?" (only n searches the web). Not found: the web search starts at once (asking to add a company is the agreement to spend its
Serper requests; every other use of Serper asks first). Then, in worker threads, without any question
in between: the company is identified (registry/identify.py; with several proposals the user picks
1-3 first), then its job list is found and verified (registry/careers.py). One final question shows
everything: the name understood, the company kept, the name it will be added under (its group when the
group publishes its offers), the careers page with its link. Only y writes the registry; then
"Collect its offers now?" (Enter = y) starts a collection of that company alone in the Collect tab.
Each question waits on its own line ("▶ Add Nestlé to your list?   [y] Yes   [n] No"), the fields
disabled meanwhile: the answer is a key, never typed in a field.
"""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Static

from job_watch import llm, report
from job_watch.registry.add_company import AddRequest, CheckResult, check
from job_watch.registry.careers import CareersPage, Plan, find_careers_page, plan, write
from job_watch.registry.identify import Identified, Proposal, identify
from job_watch.registry.store import load_registry
from job_watch.tui.format import key_label
from job_watch.tui.table import SPINNER, SPINNER_SECONDS, tone

NOT_IDENTIFIED = "Could not identify this company from the search results. Add context and try again."
LOCAL_MODEL = "Gemini unavailable: using the local model, results may be less accurate."
NOTHING_WRITTEN = "Nothing written. Add context and press [ENTER] to try again."
QUESTIONS = ("same", "choose", "final", "alias", "collect")     # the states that wait for a key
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
            f"Add context and press [ENTER].")


def site_words(proposal: Proposal) -> tuple[str, str | None]:
    """"nespresso.com · website confirmed" and its theme color."""
    words, color = WEBSITE[proposal.website_status]
    return " · ".join(part for part in (proposal.website, words) if part), color


class AddCompanyScreen(ModalScreen[str | None]):
    """Gives, when it closes after "Collect its offers now? y", the registry name to collect."""
    BINDINGS = [Binding("escape", "app.pop_screen", "Back"), Binding("y", "yes", "Yes"),
                Binding("n", "no", "No"), Binding("enter", "enter", "Yes", show=False),
                Binding("1", "choose(1)", "1", show=False), Binding("2", "choose(2)", "2", show=False),
                Binding("3", "choose(3)", "3", show=False)]

    def __init__(self):
        super().__init__()
        # idle, busy, same (listed: the same company?), choose (proposals), final (the write question),
        # alias (aliases of a listed company), collect (collect the company added now?)
        self.state = "idle"
        self.request: AddRequest | None = None
        self.identified: Identified | None = None
        self.proposal: Proposal | None = None
        self.planned: Plan | None = None
        self.page: CareersPage | None = None
        self.serper, self.pages, self.local = 0, 0, False
        self.stage, self.tick = "", 0
        self.listed = ""                                  # the registry name of the "same company?" question

    def compose(self) -> ComposeResult:
        with Vertical(id="add-box"):
            yield Static(Text("Add a company", style="bold"))
            yield Input(placeholder="Name (needed)", id="add-name")
            yield Input(placeholder="Context (optional, public information only): city, field, website...",
                        id="add-context")
            yield Static(Text("[ENTER] Check · [ESC] Back"), id="add-help")
            yield Static(id="add-result")
            yield Static(id="add-question")
            yield Static(id="add-usage")
        yield Footer(compact=True)

    def on_mount(self) -> None:
        self.query_one("#add-name", Input).focus()
        self.set_interval(SPINNER_SECONDS, self.spin)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """The keys of the state shown: 1-3 for the proposals, y / n for a question, Enter = y after the
        write; else greyed (and Enter goes to the fields)."""
        if action == "choose":
            return True if self.state == "choose" and parameters[0] <= len(self.identified.proposals) else None
        if action in ("yes", "no"):
            return True if self.state in ("same", "final", "alias", "collect") or \
                (action == "no" and self.state == "choose") else None
        if action == "enter":
            return True if self.state == "collect" else None
        return True

    def set_state(self, state: str) -> None:
        self.state = state
        if state not in QUESTIONS:
            self.query_one("#add-question", Static).update("")
            self.query_one("#add-question", Static).display = False
        self.refresh_bindings()

    def ask(self, question: str, options: list[tuple[str, str]], state: str) -> None:
        """A question on its own line, its keys in the accent color, the fields disabled meanwhile (the
        answer is a key): "▶ Add Nestlé to your list?   [y] Yes   [n] No"."""
        accent = f"bold {tone(self.app, 'accent')}"
        text = Text("▶ ", style=accent) + Text(question, style="bold")
        for key, label in options:
            text.append("   ")
            text.append(key_label(key), style=accent)
            text.append(f" {label}")
        line = self.query_one("#add-question", Static)
        line.update(text)
        line.display = True
        for field in self.query(Input):
            field.disabled = True
        self.set_focus(None)
        self.set_state(state)

    def show(self, text: Text | str) -> None:
        self.query_one("#add-result", Static).update(text)

    def color(self, name: str | None) -> str:
        return tone(self.app, name) if name else ""

    def show_usage(self) -> None:
        muted = tone(self.app, "foreground-muted", "dim")
        requests = f"{self.serper} Serper request{'' if self.serper == 1 else 's'} used"
        usage = Text(requests + (f" · {self.pages} page{'' if self.pages == 1 else 's'} opened" if self.pages else ""),
                     style=muted)
        if self.local:
            usage.append("\n" + LOCAL_MODEL, style=tone(self.app, "warning"))
        self.query_one("#add-usage", Static).update(usage)

    def busy(self, stage: str) -> None:
        self.stage = stage
        for field in self.query(Input):
            field.disabled = True
        self.set_state("busy")

    def ready(self) -> None:
        for field in self.query(Input):
            field.disabled = False

    def spin(self) -> None:
        if self.state == "busy":
            self.tick += 1
            self.show(Text(SPINNER[self.tick % len(SPINNER)], style=tone(self.app, "accent")) + Text(f" {self.stage}"))

    def back_to_context(self, text: str | Text, color: str | None = "warning") -> None:
        self.ready()
        self.show(text if isinstance(text, Text) else Text(text, style=self.color(color)))
        self.set_state("idle")
        self.query_one("#add-context", Input).focus()

    # ----- step 1 and 2: the registry, then the identification -----

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.state == "busy":
            return
        name = self.query_one("#add-name", Input).value.strip()
        self.query_one("#add-usage", Static).update("")
        self.serper, self.pages, self.local = 0, 0, False
        if not name:
            self.show(Text("A name is needed.", style=tone(self.app, "warning")))
            self.query_one("#add-name", Input).focus()
            return
        self.request = AddRequest(name=name, context=self.query_one("#add-context", Input).value.strip())
        registry = load_registry()
        checked = check(self.request, registry)
        if checked.next_step == "already_listed":
            self.show(Text(listed_text(checked), style=tone(self.app, "warning")))
            return
        if checked.found is not None:                   # listed, but a context says it may be another one
            self.listed = checked.found.name
            self.show(Text(f"{checked.found.name} is already in your list."))
            self.ask("Is it the same company?", [("y", "Yes, nothing to add"), ("n", "No, search the web")], "same")
            return
        self.search_web(registry)

    def search_web(self, registry: dict | None = None) -> None:
        registry = load_registry() if registry is None else registry
        if not self.app.task:
            llm.new_task()                      # the Gemini models skipped in the last task are tried again
        self.busy("Interpreting the name…")
        request = self.request
        self.run_worker(lambda: self.identify_worker(request, registry), thread=True, exclusive=True)

    def identify_worker(self, request: AddRequest, registry: dict) -> None:
        call = self.app.call_from_thread
        with report.echo_to(lambda line: None):          # no line of the run on the terminal under the app
            found = identify(request, registry, on_stage=lambda text: call(setattr, self, "stage", text))
        call(self.identified_done, found)

    def identified_done(self, found: Identified) -> None:
        self.serper += found.serper_requests
        self.local = self.local or found.local
        self.show_usage()
        if found.failure or not found.proposals:
            reason = f" ({found.failure})" if found.failure else ""
            self.back_to_context(NOT_IDENTIFIED + reason)
            return
        self.identified = found
        if len(found.proposals) == 1:
            self.chosen(found.proposals[0])
            return
        self.ready()
        muted = tone(self.app, "foreground-muted", "dim")
        text = Text()
        for number, proposal in enumerate(found.proposals, 1):
            text.append(f"{number}. {proposal.name}", style="bold")
            site, color = site_words(proposal)
            text.append(f" — {proposal.description}")
            text.append(f" ({site})\n", style=self.color(color))
            if proposal.parent_group:
                text.append(f"   part of {proposal.parent_group}\n", style=muted)
            text.append(f"   source: {proposal.source}\n", style=muted)
            if proposal.listed_as:
                text.append(f"   This is “{proposal.listed_as}”, already in your list.\n", style=tone(self.app, "warning"))
        text.rstrip()
        self.show(text)
        options = [(str(number), proposal.name) for number, proposal in enumerate(found.proposals, 1)]
        self.ask("Which company?", options + [("n", "None, add context")], "choose")

    def action_choose(self, number: int) -> None:
        if self.state == "choose" and number <= len(self.identified.proposals):
            self.chosen(self.identified.proposals[number - 1])

    def chosen(self, proposal: Proposal) -> None:
        """The company kept: already listed, or its careers page searched at once (no question)."""
        self.proposal = proposal
        if proposal.listed_as:
            self.back_to_context(f"{proposal.name} is “{proposal.listed_as}”, already in your list: nothing to add.")
            return
        self.busy(f"Looking for {proposal.name}'s careers page…")
        self.run_worker(lambda: self.careers_worker(proposal), thread=True, exclusive=True)

    # ----- step 3: the careers page, then the final question -----

    def careers_worker(self, proposal: Proposal) -> None:
        call = self.app.call_from_thread
        looking = f"Looking for {proposal.name}'s careers page…"
        with report.echo_to(lambda line: None):
            page = find_careers_page(proposal, on_stage=lambda text: call(setattr, self, "stage", f"{looking} ({text})"))
        call(self.careers_done, page)

    def careers_done(self, page: CareersPage) -> None:
        self.page = page
        self.serper += page.serper_requests
        self.pages += page.pages
        self.show_usage()
        proposal = self.proposal
        if not page.url:
            lines = page.failures or [page.reason or "nothing on its site"]
            self.back_to_context("\n".join([f"No careers page found for {proposal.name}:"]
                                           + [f"  {line}" for line in lines] + ["Nothing written."]))
            return
        self.ready()
        self.planned = plan(self.request.name, self.request.context, proposal, page, load_registry())
        site, color = site_words(proposal)
        text = Text(f"“{self.request.name}” → {proposal.name} (")
        text.append(site, style=self.color(color))
        text.append(")" + (f", part of {proposal.parent_group}." if proposal.parent_group else ".") + "\n")
        if proposal.website_status in ("unconfirmed", "unknown"):
            text.append(f"Its website is {'not confirmed' if proposal.website_status == 'unconfirmed' else 'unknown'}: "
                        f"check the careers page before saying yes.\n", style=tone(self.app, "warning"))
        key = self.planned.key
        if self.planned.existing:
            text.append(f"{key} is already in your list: its job list covers {proposal.name}.")
            self.show(text)
            if not self.planned.aliases:
                self.set_state("idle")
                return
            names = " and ".join(f"“{alias}”" for alias in self.planned.aliases)
            self.ask(f"Add {names} as {'an alias' if len(self.planned.aliases) == 1 else 'aliases'} of {key}?",
                     [("y", "Yes"), ("n", "No")], "alias")
            return
        if page.owner == "group":
            text.append(f"Its job offers are published by {key}: it will be added as “{key}” (careers page: {page.url}).")
        else:
            text.append(f"It will be added as “{key}” (careers page: {page.url}).")
        self.show(text)
        self.ask(f"Add {key} to your list?", [("y", "Yes"), ("n", "No")], "final")

    # ----- the answers -----

    def action_yes(self) -> None:
        if self.state == "same":
            self.back_to_context(f"Nothing to add: {self.listed} is already in your list.", "foreground-muted")
            return
        if self.state in ("final", "alias"):
            problem = write(self.planned)
            if problem:
                self.back_to_context(problem)
                return
            key = self.planned.key
            if self.state == "alias":
                names = " and ".join(f"“{alias}”" for alias in self.planned.aliases)
                self.back_to_context(f"✓ {names} added to {key} in your company list.", "success")
                return
            self.show(Text(f"✓ {key} added to your company list (careers page: {self.page.url}).",
                           style=tone(self.app, "success")))
            self.ask("Collect its offers now?", [("y", "Yes ([ENTER])"), ("n", "No")], "collect")
        elif self.state == "collect":
            self.dismiss(self.planned.key)

    def action_enter(self) -> None:
        if self.state == "collect":
            self.action_yes()

    def action_no(self) -> None:
        if self.state == "collect":
            self.back_to_context(f"✓ {self.planned.key} is in your company list. It will be collected with the others.",
                                 "success")
        elif self.state == "same":
            self.set_state("idle")
            self.search_web()
        elif self.state in ("final", "alias", "choose"):
            self.back_to_context(NOTHING_WRITTEN, "foreground-muted")
