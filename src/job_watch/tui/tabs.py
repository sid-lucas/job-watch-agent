"""The tabs of the terminal app, always shown at the top, and the screen at the root of each tab."""
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.events import Click
from textual.screen import Screen
from rich.text import Text
from textual.widgets import Footer, Header, Static

from job_watch import config, quota
from job_watch.tui.format import key_label
from job_watch.tui.table import SPINNER, SPINNER_SECONDS, tone

# The long tasks of the app, one at a time (app.task): (what the task bar says, its name, the tab where it
# runs, whether it can be stopped there)
TASKS = {"collect": ("Collecting", "collect", "Collect", True), "match": ("Matching", "match", "Match", True),
         "score-offer": ("Scoring", "score", "Offers", False), "match-offer": ("Matching", "match", "Offers", False),
         "generate": ("Generating", "generation", "Offers", False),
         "queue": ("Generating", "generation", "Generate", True),
         "links": ("Checking", "link check", "Collect", True),
         "check-offer": ("Checking", "link check", "Offers", False),
         "check-links": ("Checking", "link check", "Offers", True),
         "fetch-ad": ("Fetching", "ad text", "Offers", False)}

# The tabs, always shown at the top: (mode, label); the key of each one is its number
TABS = (("home", "Home"), ("offers", "Offers"), ("collect", "Collect"), ("match", "Match"), ("generate", "Generate"))


class TabLabel(Static):
    """One tab of the bar; a click is the same as its number key."""

    def __init__(self, text: str, mode: str, active: bool):
        super().__init__(text, id=f"tab-{mode}", classes="tab -active" if active else "tab", markup=False)
        self.mode = mode

    def on_click(self, event: Click) -> None:
        event.stop()
        if self.mode != self.app.current_mode:
            self.app.switch_mode(self.mode)


class TabBar(Horizontal):
    """The tabs of the app. Each tab screen has its own bar, its tab marked active when it is built (a
    CSS class, no animation): the marked tab is always the screen shown. Never takes the focus."""

    def __init__(self, active: str):
        super().__init__()
        self.active = active

    def compose(self) -> ComposeResult:
        for number, (mode, label) in enumerate(TABS, 1):
            yield TabLabel(f"{key_label(str(number))} {label}", mode, mode == self.active)
        yield Static(classes="tab-spacer")
        yield KieBadge(id="kie-badge")
        yield GeminiBadge(id="gemini-badge")


def quota_tone(count: int, limit: int | None) -> str | None:
    """Theme variable of a quota: error once reached, warning from 80 %."""
    if not limit:
        return None
    return "error" if count >= limit else "warning" if count >= 0.8 * limit else None


class GeminiBadge(Static):
    """At the right of the tab bar, on every tab: the Gemini model used now (during a task), or the
    first of the tab's chain that still has quota, with its requests of today ("Gemini 3.5-lite
    14/500"). "Local, no Gemini" in the warning color while the local model answers instead, or when the
    check of the key failed (Home says why). Read again every second; hidden without a Gemini model in
    the chain."""

    def on_mount(self) -> None:
        self.draw()
        self.set_interval(1, self.draw)

    def draw(self) -> None:
        chain = getattr(config, getattr(self.screen, "GEMINI_CHAIN", "PUBLIC_CHAIN"))
        found = quota.active_model(chain)
        self.display = found is not None
        if found is None:
            return
        checked = (getattr(self.app, "setup", None) or {}).get("gemini")
        if quota.local_now() or (checked is not None and not checked.ok):
            self.update(Text("Local, no Gemini", style=tone(self.app, "warning")))
            return
        model, count, limit = found
        text = Text("Gemini ", style=tone(self.app, "foreground-muted", "dim"))
        name = quota_tone(count, limit)
        text.append(f"{quota.short_name(model)} {count}/{limit if limit else '?'}",
                    style=tone(self.app, name) if name else "")
        self.update(text)


class KieBadge(Static):
    """Left of the Gemini badge, when Kie (the paid relay) is configured: what it cost today against its daily
    budget ("Kie 0.42/1.00 $"), in the warning color from 80 %, the error color once reached. Read again every
    second; hidden when Kie is off."""

    def on_mount(self) -> None:
        self.draw()
        self.set_interval(1, self.draw)

    def draw(self) -> None:
        from job_watch.llm import kie_configured
        self.display = kie_configured()
        if not self.display:
            return
        spent, budget = quota.kie_today()["usd"], config.KIE_DAILY_BUDGET_USD
        name = quota_tone(spent, budget)
        text = Text("Kie ", style=tone(self.app, "foreground-muted", "dim"))
        text.append(f"{spent:.2f}/{budget:.2f} $", style=tone(self.app, name) if name else "")
        self.update(text)


def blocked_reason(task: str | None, own: str = "") -> str:
    """Why a long task cannot start now: another one runs (own: the task of the asking tab)."""
    if not task or task == own:
        return ""
    _verb, name, tab, stoppable = TASKS[task]
    return f"A {name} is running — wait for it" + (f" or stop it in {tab}" if stoppable else f" ({tab})")


class TaskBar(Static):
    """The long task running, at the bottom of every tab: the loading indicator, what it does, how far
    ("⠋ Collecting… 4/18"), and why it is slow when the local model answers in place of Gemini; nothing
    while no task runs. Reads the app state at each frame."""

    def on_mount(self) -> None:
        self.tick = 0
        self.draw()
        self.set_interval(SPINNER_SECONDS, self.draw)

    def draw(self) -> None:
        task = getattr(self.app, "task", None)
        if not task:
            self.update("")
            return
        self.tick += 1
        done, total = getattr(self.app, "task_done", 0), getattr(self.app, "task_total", 0)
        text = Text(SPINNER[self.tick % len(SPINNER)], style=tone(self.app, "accent"))
        text.append(f" {TASKS[task][0]}… {done}/{total}" if total else f" {TASKS[task][0]}…")
        if local := quota.local_now():
            text.append(f"  local model ({local[1]}), slow", style=tone(self.app, "warning"))
        self.update(text)


class TabScreen(Screen):
    """A screen at the root of a tab: header, tab bar, its body, task bar, footer."""
    TAB = ""
    GEMINI_CHAIN = "PUBLIC_CHAIN"                # the config chain whose Gemini quota the badge shows

    def compose(self) -> ComposeResult:
        yield Header()
        yield TabBar(self.TAB)
        yield from self.body()
        yield TaskBar(id="task-bar")
        yield Footer(compact=True)                   # compact on every screen: the Offers keys fit 120 columns

    def task_changed(self) -> None:
        """A long task started or ended (here or in another tab): keys, messages and task bar of this tab.
        The footer is drawn again even when the app has no focus: Textual skips that redraw then, and the
        user looking at the terminal while the keyboard is in another window saw the keys of the task
        that had ended."""
        self.refresh_bindings()
        footer = self.query_one(Footer)
        footer.call_later(footer.recompose)          # in the footer's own context (its compose binds data)
        self.query_one(TaskBar).draw()
        self.query_one(GeminiBadge).draw()
        self.query_one(KieBadge).draw()

    def body(self) -> ComposeResult:
        yield from ()
