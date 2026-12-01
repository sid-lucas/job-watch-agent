"""The terminal app (Textual), keyboard only: tabs 1 Home, 2 Watch, 3 Offers, 4 Generate, 5 Settings.

    python -m job_watch.tui

Colors come from the active Textual theme only (CSS variables, or the same variables resolved for the
rich text of the screens, drawn again when the theme changes). The theme is chosen in the command
palette (Ctrl+P) and kept in config.UI_SETTINGS_PATH.
"""
import json

from rich.cells import cell_len
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.color import Color, ColorParseError
from textual.screen import Screen
from textual.containers import Horizontal, VerticalScroll
from textual.events import Click
from textual.widgets import DataTable, Footer, Header, Static

from job_watch import config
from job_watch.tui.data import HomeNumbers, OfferRow, home_numbers, offer_rows
from job_watch.tui.format import when


def saved_theme(available: set[str]) -> str:
    """The theme kept in the UI settings, or the default one when missing, unreadable or unknown."""
    try:
        name = json.loads(config.UI_SETTINGS_PATH.read_text(encoding="utf-8")).get("theme")
    except (OSError, ValueError, AttributeError):
        name = None
    return name if name in available else config.UI_THEME_DEFAULT


def save_theme(name: str) -> None:
    """Keep the theme for the next launch (only display settings in this file, nothing personal)."""
    try:
        settings = json.loads(config.UI_SETTINGS_PATH.read_text(encoding="utf-8"))
        settings = settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        settings = {}
    if settings.get("theme") == name:
        return
    settings["theme"] = name
    config.UI_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.UI_SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def tone(app: App, name: str, fallback: str = "") -> str:
    """A color variable of the active theme ("success", "foreground-muted"...) as an opaque hex
    color for rich text (a transparent color is blended on the theme background). Never fails: a
    value that is not an RGB color (the ansi themes give terminal color names such as "ansi_green"
    or "ansi_default 50%") gives the fallback style, no color by default."""
    try:
        color = Color.parse(app.theme_variables[name])
        if color.a < 1:
            color = Color.parse(app.theme_variables["background"]) + color
    except (KeyError, ColorParseError):
        return fallback
    return fallback if color.ansi is not None else color.hex


def match_tone(match: float, blocking: list[str]) -> str | None:
    """Theme variable of a match percent: error with a blocking gap, success >= 70, warning >= 50."""
    return "error" if blocking else "success" if match >= 70 else "warning" if match >= 50 else None


def home_text(app: App, numbers: HomeNumbers) -> Text:
    """The numbers of the home screen, plain text (titles from the web are never read as markup)."""
    muted, text = tone(app, "foreground-muted", "dim"), Text()
    lines = [("Offers in the database", f"{numbers.total}"),
             ("Kept (scored, not rejected)", f"{numbers.kept}"),
             (f"Shown (score >= {config.MIN_SCORE})", f"{numbers.shown}"),
             ("Matched against the profile", f"{numbers.matched} of {numbers.shown}"),
             ("Rejected by the criteria", f"{numbers.rejected}"),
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
    return text


def match_cell(app: App, match: float | None, blocking: list[str]) -> Text:
    if match is None:
        return Text("-", style=tone(app, "foreground-muted", "dim"), justify="right")
    name = match_tone(match, blocking)
    return Text(f"{match:.0f}%" + (" !" if blocking else ""), style=tone(app, name) if name else "",
                justify="right")


# The tabs, always shown at the top: (mode, label); the key of each one is its number
TABS = (("home", "Home"), ("watch", "Watch"), ("offers", "Offers"), ("generate", "Generate"), ("settings", "Settings"))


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
            yield TabLabel(f"{number} {label}", mode, mode == self.active)


class TabScreen(Screen):
    """A screen at the root of a tab: header, tab bar, its body, footer."""
    TAB = ""

    def compose(self) -> ComposeResult:
        yield Header()
        yield TabBar(self.TAB)
        yield from self.body()
        yield Footer()

    def body(self) -> ComposeResult:
        yield from ()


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

    def draw(self) -> None:
        self.query_one("#numbers", Static).update(home_text(self.app, home_numbers()))


def text_widths(available: int, fixed: list[int], company: int, title: int, padding: int = 2) -> tuple[int, int]:
    """Widths of the Company and Title columns: at most their wanted widths (longest text, capped by the
    config), narrower when the other columns (fixed widths, always shown in full) would not fit in the
    available width; padding: cells added around each column. At least 1 character each ("…"): in a
    very narrow terminal the fixed columns alone no longer fit, and the table scrolls sideways."""
    free = available - sum(width + padding for width in fixed) - 2 * padding
    if free >= company + title:
        return company, title
    company_width = max(1, min(company, free * company // max(1, company + title)))
    return company_width, max(1, min(title, free - company_width))


def cut(text: str, width: int) -> Text:
    """Plain text cut to width cells, with "…" when longer (the full text is for the detail screen)."""
    cell = Text(text, no_wrap=True)
    cell.truncate(width, overflow="ellipsis")
    return cell


class OffersScreen(TabScreen):
    TAB = "offers"

    def body(self) -> ComposeResult:
        yield Static(id="count")
        yield DataTable(id="offers", cursor_type="row")

    def on_mount(self) -> None:
        self.draw()
        self.query_one("#offers", DataTable).focus()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw())

    def on_resize(self) -> None:
        self.draw()

    def on_screen_resume(self) -> None:
        """Read the offers again each time the tab is shown (a run may have changed them)."""
        self.draw()

    def table_width(self) -> int:
        """Width inside the table for the columns (border and vertical scrollbar left out); 0 before layout."""
        table = self.query_one("#offers", DataTable)
        return max(0, table.region.width - table.styles.gutter.width - table.styles.scrollbar_size_vertical)

    def draw(self) -> None:
        """Fill the table (again after a theme change: the match colors come from the theme; and after a
        resize: Company and Title get narrower so that the other columns always stay visible)."""
        rows, table = offer_rows(), self.query_one("#offers", DataTable)
        cursor = table.cursor_row
        table.clear(columns=True)
        labels = ("Match", "Score", "Company", "Title", "Source", "First seen")
        wanted_company = min(config.TUI_COMPANY_WIDTH, max([len(labels[2]), *(cell_len(r.company) for r in rows)]))
        wanted_title = min(config.TUI_TITLE_WIDTH, max([len(labels[3]), *(cell_len(r.title) for r in rows)]))
        # Full dates first; relative dates only when Company and Title would get too little room
        for relative_only in (False, True):
            cells = [(match_cell(self.app, row.match, row.blocking), Text(str(row.score), justify="right"),
                      row.company, row.title, Text(row.source), Text(when(row.fetched, relative_only=relative_only)))
                     for row in rows]
            fixed = [max([len(labels[i]), *(c[i].cell_len for c in cells)]) for i in (0, 1, 4, 5)]
            company, title = wanted_company, wanted_title
            if self.table_width():
                company, title = text_widths(self.table_width(), fixed, company, title, 2 * table.cell_padding)
            if company + title >= min(config.TUI_TEXT_MIN_WIDTH, wanted_company + wanted_title):
                break
        for label, width in zip(labels, (fixed[0], fixed[1], company, title, fixed[2], fixed[3])):
            table.add_column(label, width=width)
        for (match, score, company_name, title_text, source, seen), row in zip(cells, rows):
            table.add_row(match, score, cut(company_name, company), cut(title_text, title), source, seen,
                          key=str(row.id))
        if rows:
            table.move_cursor(row=min(cursor, len(rows) - 1))
        matched = sum(r.match is not None for r in rows)
        self.query_one("#count", Static).update(Text(               # one line, cut in a narrow terminal
            f"{len(rows)} kept offers with score >= {config.MIN_SCORE}, {matched} matched; best match first "
            f"(! = blocking gap)", no_wrap=True, overflow="ellipsis"))


class PlannedScreen(TabScreen):
    """A tab not built yet: says what it will hold."""
    PLANNED = ""

    def body(self) -> ComposeResult:
        yield Static(self.PLANNED, classes="planned")


class WatchScreen(PlannedScreen):
    TAB, PLANNED = "watch", "Collect, match the best offers, search new companies (coming next)."


class GenerateScreen(PlannedScreen):
    TAB, PLANNED = "generate", "CV and cover letter for the selected offers (coming later)."


class SettingsScreen(PlannedScreen):
    TAB, PLANNED = "settings", "Your settings and documents, opened in your editor (coming later)."


class JobWatchApp(App):
    TITLE = "job-watch"
    # One mode per tab, each with its own stack of screens: a screen opened on top (offer detail,
    # confirmation) stays in its tab, and Esc only closes such a screen
    MODES = {"home": HomeScreen, "watch": WatchScreen, "offers": OffersScreen, "generate": GenerateScreen,
             "settings": SettingsScreen}
    DEFAULT_MODE = "home"
    BINDINGS = [*(Binding(str(number), f"app.switch_mode('{mode}')", label, show=False)
                  for number, (mode, label) in enumerate(TABS, 1)),
                Binding("escape", "close", "Back", show=False),
                Binding("q", "quit", "Quit")]
    # Sober look: neutral background, one accent color (focus), thin rounded borders
    # The screen never scrolls: header, tab bar and footer keep their lines, the body takes the rest
    # of the height (1fr) and scrolls by itself (the offers table, the home numbers)
    CSS = """
    Screen { background: $background; overflow: hidden hidden; }
    TabBar { height: 1; margin: 0 1; }
    TabLabel.tab { width: auto; padding: 0 1; color: $foreground-muted; }
    TabLabel.tab:hover { color: $foreground; }
    TabLabel.tab.-active { color: $accent; text-style: bold underline; }
    #home-body { height: 1fr; }
    #numbers { height: auto; margin: 1 2; padding: 1 2; background: $surface; border: round $accent 40%; }
    #count { height: 1; margin: 1 2 0 2; color: $foreground-muted; }
    #offers { height: 1fr; margin: 0 2 1 2; background: $surface; border: round $accent 40%; }
    #offers:focus { border: round $accent; }
    .planned { height: 1fr; margin: 1 2; color: $foreground-muted; }
    """

    theme_loaded = False

    def on_mount(self) -> None:
        self.theme = saved_theme(set(self.available_themes))
        if not self.theme_renders():
            self.theme = config.UI_THEME_DEFAULT
        self.theme_loaded = True

    def action_close(self) -> None:
        """Esc: close a screen opened on top of a tab, never the tab itself."""
        if len(self.screen_stack) > 1:
            self.pop_screen()

    def theme_renders(self) -> bool:
        """Whether the rich text of the screens can be drawn with the active theme (a saved theme that
        cannot is replaced by the default one at launch, instead of failing at every launch)."""
        try:
            sample = HomeNumbers(total=1, kept=1, shown=1, rejected=0, matched=1,
                                 best=OfferRow(id=1, title="t", company="c", source="s", score=1, fetched="",
                                               match=80.0, blocking=["b"]))
            for text in (home_text(self, sample), match_cell(self, 80.0, []), match_cell(self, 55.0, []),
                         match_cell(self, 60.0, ["b"]), match_cell(self, None, [])):
                for style in (text.style, *(span.style for span in text.spans)):
                    if isinstance(style, str) and style:
                        self.console.get_style(style)       # strict: rich would replace it silently
        except Exception:                       # any rendering error: the default theme is used
            return False
        return True

    def watch_theme(self, name: str) -> None:
        """Keep a theme chosen in the app; never the startup default before the saved one is loaded."""
        if self.theme_loaded:
            save_theme(name)


def main() -> None:
    JobWatchApp().run()
