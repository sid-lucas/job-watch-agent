"""The Home tab: the numbers of the databases (offers, matched, statuses, last collection and link
check) and the best match. Read again each time the tab is shown."""
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from job_watch import checks, config
from job_watch.tui.data import HomeNumbers, home_numbers
from job_watch.tui.format import when
from job_watch.tui.table import match_tone, tone
from job_watch.tui.tabs import TabScreen


def home_text(app: App, numbers: HomeNumbers) -> Text:
    """The numbers of the home screen, plain text (titles from the web are never read as markup)."""
    muted, text = tone(app, "foreground-muted", "dim"), Text()
    lines = [("Offers in the database", f"{numbers.total}"),
             ("Kept (scored, not rejected)", f"{numbers.kept}"),
             (f"Shown (score >= {config.MIN_SCORE})", f"{numbers.shown}"),
             ("Matched against the profile", f"{numbers.matched} of {numbers.shown}"),
             ("Rejected by the criteria", f"{numbers.rejected}"),
             ("Shown offers by status", " · ".join(f"{numbers.statuses.get(s, 0)} {s}"
                                                   for s in ("new", "seen", "dismissed", "closed"))),
             ("Links last fully checked", when(numbers.links_checked) if numbers.links_checked else "never"),
             ("Last collection", when(numbers.last_fetched))]
    for label, value in lines:
        text.append(f"{label:<32}", style=muted)
        text.append(f"{value}\n", style="bold")
    text.append(f"{'Best match':<32}", style=muted)
    if numbers.best:
        best, name = numbers.best, match_tone(numbers.best.match, numbers.best.blocking)
        text.append(f"{best.match:.0f}%", style=f"bold {tone(app, name)}" if name else "bold")
        text.append(f"  {best.title} @ {best.company}")
    else:
        text.append("-", style="bold")
    text.append(f"\n{'Setup':<32}", style=muted)
    setup = getattr(app, "setup", None)
    failed = checks.missing(setup or {})
    needed = [check for check in failed if not check.optional]
    if setup is None:
        text.append("checking…", style=muted)
    elif not needed:
        text.append("ready", style=f"bold {tone(app, 'success')}")
    else:
        text.append("something is missing: fix it, then restart job-watch", style=f"bold {tone(app, 'warning')}")
    for check in failed:                        # one line each, with what to do
        text.append(f"\n  {check.name}: {check.detail}", style="" if not check.optional else muted)
        text.append(f" → {check.fix}", style=muted if check.optional else f"bold {tone(app, 'accent')}")
    return text


class HomeScreen(TabScreen):
    TAB = "home"

    def body(self) -> ComposeResult:
        with VerticalScroll(id="home-body"):          # scrolls by itself in a very small terminal
            yield Static(id="numbers")

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw())

    def on_screen_resume(self) -> None:
        """Read the numbers again each time the screen is shown."""
        self.draw()

    def task_changed(self) -> None:
        super().task_changed()
        self.draw()                             # the setup line, once the checks are done

    def draw(self) -> None:
        self.query_one("#numbers", Static).update(home_text(self.app, home_numbers()))
