"""The terminal app (Textual), keyboard only. Lot 1: the home screen and the offers table, read only.

    python -m job_watch.tui
"""
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from job_watch import config
from job_watch.tui.data import HomeNumbers, home_numbers, offer_rows


def home_text(numbers: HomeNumbers) -> Text:
    """The numbers of the home screen, plain text (titles from the web are never read as markup)."""
    text = Text()
    lines = [("Offers in the database", f"{numbers.total}"),
             ("Kept (scored, not rejected)", f"{numbers.kept}"),
             (f"Shown (score >= {config.MIN_SCORE})", f"{numbers.shown}"),
             ("Matched against the profile", f"{numbers.matched} of {numbers.shown}"),
             ("Rejected by the criteria", f"{numbers.rejected}"),
             ("Last collection", numbers.last_fetched or "-")]
    for label, value in lines:
        text.append(f"  {label:<32}", style="dim")
        text.append(f"{value}\n", style="bold")
    text.append(f"  {'Best match':<32}", style="dim")
    if numbers.best:
        best = numbers.best
        text.append(f"{best.match:.0f}%", style="bold green")
        text.append(f"  {best.title} @ {best.company}\n")
    else:
        text.append("-\n", style="bold")
    return text


class HomeScreen(Screen):
    BINDINGS = [Binding("o", "app.push_screen('offers')", "Offers"), Binding("q", "app.quit", "Quit")]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="numbers")
        yield Footer()

    def on_screen_resume(self) -> None:
        """Read the numbers again each time the screen is shown."""
        self.query_one("#numbers", Static).update(home_text(home_numbers()))


def match_cell(match: float | None, blocking: list[str]) -> Text:
    if match is None:
        return Text("-", style="dim")
    style = "red" if blocking else "green" if match >= 70 else "yellow" if match >= 50 else ""
    return Text(f"{match:.0f}%" + (" !" if blocking else ""), style=style, justify="right")


class OffersScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back"), Binding("q", "app.quit", "Quit")]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="count")
        yield DataTable(id="offers", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        rows = offer_rows()
        table = self.query_one("#offers", DataTable)
        table.add_columns("Match", "Score", "Title", "Company", "Source", "Seen")
        for row in rows:
            table.add_row(match_cell(row.match, row.blocking), Text(str(row.score), justify="right"),
                          Text(row.title), Text(row.company), Text(row.source), Text(row.fetched), key=str(row.id))
        matched = sum(r.match is not None for r in rows)
        self.query_one("#count", Static).update(
            Text(f" {len(rows)} kept offers with score >= {config.MIN_SCORE}, {matched} matched; best match first "
                 f"(! = blocking gap)", style="dim"))
        table.focus()


class JobWatchApp(App):
    TITLE = "job-watch"
    SCREENS = {"home": HomeScreen, "offers": OffersScreen}

    def on_mount(self) -> None:
        self.push_screen("home")


def main() -> None:
    JobWatchApp().run()
