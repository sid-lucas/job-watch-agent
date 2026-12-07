"""The Home tab: what to do next (new Apply offers, matches to redo, offers waiting for a match, offers
ticked for Generate, each with the tab that does it), then where things stand: the last collection and the
company lists, the Gemini quota of today, the offers, the best match, the links and the setup. Read
locally each time the tab is shown (no call)."""
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from job_watch import checks, config, quota
from job_watch.tui.data import HomeNumbers, home_numbers
from job_watch.tui.format import when
from job_watch.tui.table import match_tone, tone
from job_watch.tui.tabs import TabScreen, quota_tone

LABEL_WIDTH = 18                # the names of the lines
TODO_WIDTH = 58                 # a line of To do, before the tab that does it


def plural(count: int, word: str, words: str = "") -> str:
    return f"{count} {word if count == 1 else words or word + 's'}"


def todo_lines(numbers: HomeNumbers, ticked: int) -> list[tuple[str, str, str]]:
    """(mark, what, where), the lines of To do that are not zero, the most urgent first."""
    lines = [("●", f"{plural(numbers.new_apply, 'new Apply offer')}, not opened yet", "[2] Offers"),
             ("↻", f"{plural(numbers.redo, 'match', 'matches')} to redo: requirements or profile changed",
              "[4] Match, [R]"),
             ("…", f"{plural(numbers.waiting, 'offer')} waiting to be matched", "[4] Match, [r]"),
             ("✓", f"{plural(ticked, 'offer')} ticked for Generate", "[5] Generate")]
    return [line for line, count in zip(lines, (numbers.new_apply, numbers.redo, numbers.waiting, ticked)) if count]


def gemini_today(app: App) -> Text:
    """The requests of today of each Gemini model used, against its daily limit (colors as the badge)."""
    counts, text = quota.today(), Text()
    for index, (model, count) in enumerate(counts.items()):
        limit = config.GEMINI_DAILY_LIMITS.get(model)
        name = quota_tone(count, limit)
        text.append(" · " if index else "")
        text.append(f"{quota.short_name(model)} {count}/{limit if limit else '?'}", style=tone(app, name) if name else "")
    text.append(("" if counts else "no request yet") + f" · resets in {quota.hours_to_reset()} h",
                style=tone(app, "foreground-muted", "dim"))
    return text


def home_text(app: App, numbers: HomeNumbers) -> Text:
    """The home screen, plain text (titles from the web are never read as markup)."""
    muted, accent, text = tone(app, "foreground-muted", "dim"), tone(app, "accent"), Text()
    text.append("To do\n", style="bold")
    todo = todo_lines(numbers, len(getattr(app, "selection", ())))
    for mark, what, where in todo:
        text.append(f"  {mark} ", style=accent)
        text.append(f"{what:<{TODO_WIDTH}}")
        text.append(f" {where}\n", style=muted)
    if not todo:
        text.append("  Nothing to do: every offer shown is matched and looked at.\n", style=muted)
    text.append("\n")

    def line(label: str, value: str | Text, hint: str = "") -> None:
        text.append(f"{label:<{LABEL_WIDTH}}", style=muted)
        text.append_text(value if isinstance(value, Text) else Text(value, style="bold"))
        text.append(f"   {hint}\n" if hint else "\n", style=muted)
    lists = numbers.lists
    line("Last collection", when(numbers.last_fetched))
    if config.COLLECT_SKIP_HOURS:
        line("Company lists", f"{lists.recent} of {lists.lists} read completely less than {config.COLLECT_SKIP_HOURS:g} h "
             f"ago · {lists.lists - lists.recent} left", "[3] Collect, [r]")
    else:
        line("Company lists", f"{plural(lists.lists, 'list')}, every one read at each collection", "[3] Collect, [r]")
    line("", f"{lists.incomplete} not read completely at their last reading · {lists.blocked} blocked")
    line("Gemini today", gemini_today(app))
    line("Offers", f"{numbers.total} stored · {numbers.kept} kept · {numbers.shown} with score >= {config.MIN_SCORE}"
         f" · {numbers.rejected} rejected by the criteria")
    line("Matched", f"{numbers.matched} of {numbers.shown}")
    line("By status", " · ".join(f"{numbers.statuses.get(status, 0)} {word}" for status, word in (
        ("new", "new"), ("seen", "seen"), ("dismissed", "hidden"), ("closed", "closed"))))
    best = Text("-", style="bold")
    if numbers.best:
        found, name = numbers.best, match_tone(numbers.best.label)
        best = Text(f"{found.label} {found.match:.0f}%", style=f"bold {tone(app, name)}" if name else "bold")
        best.append(f"  {found.title} @ {found.company}")
    line("Best match", best)
    line("Links checked", when(numbers.links_checked) if numbers.links_checked else "never", "[3] Collect, [c]")
    text.append(f"{'Setup':<{LABEL_WIDTH}}", style=muted)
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
