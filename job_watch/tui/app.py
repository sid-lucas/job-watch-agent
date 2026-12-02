"""The terminal app (Textual), keyboard only: tabs 1 Home, 2 Offers, 3 Collect, 4 Match, 5 Generate.

    python -m job_watch.tui

Colors come from the active Textual theme only (CSS variables, or the same variables resolved for the
rich text of the screens, drawn again when the theme changes). The theme is chosen in the command
palette (Ctrl+P, "Settings" in the footer) and kept in config.UI_SETTINGS_PATH.
"""
import json
import os
import shlex
import shutil
import subprocess
from functools import partial
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult, SuspendNotSupported, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static

from job_watch import config, quota
from job_watch.tui.data import (VIEWS, HomeNumbers, OfferRow, Preview, home_numbers, in_view, offer_row, offer_rows,
                                preview,
                                docs_words, few_requirements, few_words, files_to_edit, no_ad_words, showing_line,
                                toggle_dismissed)
from job_watch.tui.format import key_label, when
from job_watch.tui.detail import DetailScreen
from job_watch.tui.table import (SPINNER, SPINNER_CELL_SECONDS, SPINNER_SECONDS, Column, OfferTable, link_text, match_cell,  # noqa: F401
                                 match_tone, spinner_cell, text_widths, tone)                        # text_widths: tests
from job_watch.tui.tabs import TABS, TabBar, TabLabel, TabScreen  # noqa: F401  (TabBar, TabLabel: tests)
from job_watch.tui.quotas import QuotasScreen
from job_watch.tui.runs import CollectScreen, GenerateScreen, MatchScreen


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

    def draw(self) -> None:
        self.query_one("#numbers", Static).update(home_text(self.app, home_numbers()))


# How a status is said in the preview and the detail: (words, theme color or None)
STATUS_WORDS = {"new": ("New: not opened yet", "accent"), "seen": ("Seen", None),
                "dismissed": ("Dismissed ([x] Dismiss/restore)", "warning"), "closed": ("Closed: no longer online", "warning")}


def preview_text(app: App, found: Preview | None, selected: bool = False, working: str = "") -> Text:
    """The preview panel: the offer in full (plain text: titles from the web are never markup)."""
    if found is None:
        return Text("No offer selected.", style=tone(app, "foreground-muted", "dim"))
    muted = tone(app, "foreground-muted", "dim")
    text = Text(found.title + "\n", style="bold")
    text.append(" · ".join(part for part in (found.company, found.location, found.source) if part) + "\n", style=muted)
    words, color = STATUS_WORDS.get(found.status, (found.status, None))
    if found.status == "closed" and found.check_note:
        words += f" ({found.check_note.removeprefix('closed: ')})"
    text.append(words, style=tone(app, color) if color else muted)
    if selected:
        text.append(" · ✓ selected for Generate", style=f"bold {tone(app, 'accent')}")
    text.append("\n")
    spinner = Text("…", style=tone(app, "accent"))  # the value being computed (the state line below turns)
    generated = found.generated.cv or found.generated.letter
    if working == "Docs":                       # an action runs on this offer: its value is being computed
        text.append("Docs: ")
        text.append_text(spinner)
        text.append("\n")
    else:
        text.append(docs_words(found.generated) + "\n", style=tone(app, "success") if generated else muted)
    text.append(f"First seen {when(found.fetched)}\n\n", style=muted)
    text.append("Score ")
    if working == "Score":
        text.append_text(spinner)
    else:
        text.append(f"{found.score if found.score is not None else '-'}", style="bold")
    text.append("   Match ")
    text.append_text(spinner if working == "Match" else match_cell(app, found.match, found.blocking, found.musts))
    text.append("\n")
    for gap in found.blocking:
        text.append(f"! {gap}\n", style=tone(app, "error"))
    if found.match is not None and few_requirements(found.musts):
        text.append(few_words(found.musts) + " (detail: [a] Read ad again)\n", style=tone(app, "warning"))
    if found.counts:
        for kind in ("must", "nice"):
            counts = found.counts[kind]
            if sum(counts.values()):
                text.append(f"{kind:<5}", style=muted)
                text.append(f"{counts['covered']} covered, {counts['partial']} partial, {counts['missing']} missing"
                            + (f", {counts['unknown']} unknown" if counts["unknown"] else "") + "\n")
        if found.missing:
            text.append("Missing: " + ", ".join(found.missing[:5]) + ("…" if len(found.missing) > 5 else "") + "\n",
                        style=tone(app, "warning"))
    else:
        text.append(f"Requirements: {found.why_no_details or '-'} (Match tab)\n", style=muted)
    if not found.has_ad:
        text.append(no_ad_words(found) + "\n", style=tone(app, "warning"))
    return text


class OffersTable(OfferTable):
    """The table of the Offers tab: its own Enter (which opens the detail, see on_data_table_row_selected)
    shown in the footer as "[ENTER] Open". The DataTable binds Enter hidden, and the focused table comes
    before the screen in the footer: without this, Enter was never shown."""
    BINDINGS = [Binding("enter", "select_cursor", "Open")]


class OffersScreen(TabScreen):
    TAB = "offers"
    COLUMNS = [Column(" "), Column("Match"), Column("Score"), Column("Company", config.TUI_COMPANY_WIDTH),
               Column("Title", config.TUI_TITLE_WIDTH), Column("Docs"), Column("Source"), Column("First seen")]
    BINDINGS = [Binding("enter", "open_detail", "Open", show=True), Binding("l", "open_link", "Open link"),
                Binding("space", "select", "Select"), Binding("x", "dismiss", "Dismiss/restore"),
                Binding("f", "filter", "Filter"),
                Binding("p", "preview", "Preview")]

    def __init__(self):
        super().__init__()
        self.preview_shown: bool | None = None      # None: by the width; True / False: chosen with p
        self.shown: Preview | None = None           # the offer of the preview
        self.rows: dict[int, OfferRow] = {}         # every row read last (the shown and the filtered out)
        self.turning: set[int] = set()              # the offers an action ran on (their rows read again at its end)
        self.view = "active"                        # the filter: active (new and seen), dismissed, closed, all

    def body(self) -> ComposeResult:
        yield Static(id="count")
        with Horizontal(id="offers-row"):
            yield OffersTable(self.COLUMNS, id="offers")
            with VerticalScroll(id="preview"):
                yield Static(id="preview-text")
                yield Static(id="preview-working")
                yield Static(id="preview-link", classes="link-line")

    def on_mount(self) -> None:
        self.draw()
        self.query_one("#offers", OfferTable).focus()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw())
        self.tick = 0
        self.set_interval(SPINNER_CELL_SECONDS, self.spin_working)

    def spin_working(self) -> None:
        """The offers an action runs on (app.working): the loading indicator in the column of the value
        being computed, in place of its value; the first column (✓ ●) never changes."""
        if not self.app.working:
            return
        self.turning |= set(self.app.working)
        self.tick += 1
        table = self.query_one("#offers", OfferTable)
        for offer_id, column in self.app.working.items():           # one cell each: never the table
            if str(offer_id) in table.keys:
                table.set_cell(str(offer_id), column, spinner_cell(self.app, self.tick))
        self.show_working()

    def show_working(self) -> None:
        """The state line of the preview (its only line drawn at each frame): "Match: ⠋ running…"."""
        line = self.query_one("#preview-working", Static)
        column = self.app.working.get(self.selected(), "") if self.selected() is not None else ""
        line.display = bool(column)
        if column:
            line.update(Text(f"{column}: ") + Text(SPINNER[self.tick % len(SPINNER)], style=tone(self.app, "accent"))
                        + Text(" running…", style=tone(self.app, "foreground-muted", "dim")))

    def task_changed(self) -> None:
        """A task started or ended: the rows whose action ended are read again, one by one (the value
        computed shows); the table is not built again."""
        super().task_changed()
        for offer_id in self.turning - set(self.app.working):
            self.refresh_row(offer_id)
        self.turning = set(self.app.working)

    def on_resize(self) -> None:
        self.place_preview()

    def place_preview(self) -> None:
        """40 % of the width from PREVIEW_MIN_WIDTH columns, hidden below; p shows or hides it."""
        wide = self.size.width >= config.TUI_PREVIEW_MIN_WIDTH
        self.query_one("#preview").display = wide if self.preview_shown is None else self.preview_shown

    def action_preview(self) -> None:
        shown = self.query_one("#preview").display
        self.preview_shown = not shown
        self.place_preview()
        self.show_preview()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.show_preview()

    def selected(self) -> int | None:
        """The id of the offer selected in the table."""
        table = self.query_one("#offers", OfferTable)
        key = table.keys[table.cursor_row] if table.keys and 0 <= table.cursor_row < len(table.keys) else None
        return int(key) if key else None

    def show_preview(self) -> None:
        if not self.query_one("#preview").display:
            return
        found = preview(self.selected()) if self.selected() is not None else None
        self.shown = found                          # kept for the indicator (no read at each frame)
        self.query_one("#preview-text", Static).update(
            preview_text(self.app, found, selected=self.selected() in self.app.selection,
                         working=self.app.working.get(self.selected(), "")))
        self.show_working()
        self.query_one("#preview-link", Static).update(link_text(found.link if found else "", self.app))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter on a row (the table handles Enter itself): the detail of that offer."""
        event.stop()
        self.action_open_detail()

    def action_open_detail(self) -> None:
        if self.selected() is not None:
            self.app.push_screen(DetailScreen(self.selected()))

    def action_select(self) -> None:
        """Space: tick or untick the selected offer for the Generate tab (in memory only), then go to the
        next row."""
        offer_id = self.selected()
        if offer_id is None:
            return
        self.app.selection ^= {offer_id}
        table = self.query_one("#offers", OfferTable)
        row = self.rows.get(offer_id)
        if row is not None:                         # its first cell only: never the table
            table.set_cell(str(offer_id), " ", self.mark(row))
        self.show_count()
        table.move_cursor(row=min(table.cursor_row + 1, table.row_count - 1))

    def action_dismiss(self) -> None:
        """x: dismiss the selected offer, or restore it; the selection stays at the same place."""
        if self.selected() is None:
            return
        offer_id = self.selected()
        status = toggle_dismissed(offer_id)
        self.notify("Dismissed: hidden from the active offers ([f] Filter to see them)." if status == "dismissed"
                    else "Restored.", timeout=3, markup=False)
        self.refresh_row(offer_id)                  # its row only, unless it leaves the view

    def action_filter(self) -> None:
        """f: active (new and seen) -> dismissed -> closed -> all."""
        names = [name for name, _ in VIEWS]
        self.view = names[(names.index(self.view) + 1) % len(names)]
        self.draw()

    def action_open_link(self) -> None:
        """l: the link of the selected offer in the browser (the whole URL)."""
        found = preview(self.selected()) if self.selected() is not None else None
        if found and found.link:
            self.app.open_url(found.link)

    def on_screen_resume(self) -> None:
        """Read the offers again each time the tab is shown (a run may have changed them)."""
        self.draw()

    def mark(self, row: OfferRow) -> Text:
        """The first cell: ✓ ticked for Generate, ● new (never opened)."""
        mark = Text("✓" if row.id in self.app.selection else " ", style=f"bold {tone(self.app, 'accent')}")
        mark.append("●" if row.status == "new" else " ", style=tone(self.app, "accent"))
        return mark

    def cells(self, row: OfferRow, relative_only: bool) -> tuple:
        """The cells of one row; a dismissed or closed offer greyed (shown by the filter)."""
        muted = tone(self.app, "foreground-muted", "dim")
        grey = muted if row.status in ("dismissed", "closed") else ""
        match = (Text("-", style=muted, justify="right") if grey
                 else match_cell(self.app, row.match, row.blocking, row.musts))
        return (self.mark(row), match, Text(str(row.score), style=grey, justify="right"), Text(row.company, style=grey),
                Text(row.title, style=grey), Text(row.docs, style=grey or tone(self.app, "success")),
                Text(row.source, style=grey), Text(when(row.fetched, relative_only=relative_only), style=grey))

    def refresh_row(self, offer_id: int) -> None:
        """One offer read again: its cells changed in place; the whole table only when it enters or leaves
        the view (or is no longer shown)."""
        row = offer_row(offer_id)
        table = self.query_one("#offers", OfferTable)
        if row is None or (row.status in dict(VIEWS)[self.view]) != (str(offer_id) in table.keys):
            self.draw()
            return
        if str(offer_id) not in table.keys:
            return
        self.rows[offer_id] = row
        table.update_row(str(offer_id), self.cells(row, False), self.cells(row, True))
        self.show_count()
        if self.selected() == offer_id:
            self.show_preview()

    def show_count(self) -> None:
        """The line above the table, from the rows read last (no read of the databases)."""
        rows = [row for row in self.rows.values() if row.status in dict(VIEWS)[self.view]]
        matched = sum(row.match is not None for row in rows)
        dismissed = sum(row.status == "dismissed" for row in self.rows.values())
        closed = sum(row.status == "closed" for row in self.rows.values())
        selection = self.app.selection
        selected = f" · {len(selection)} selected" if selection else ""
        self.query_one("#count", Static).update(Text(               # one line, cut in a narrow terminal
            showing_line(len(rows), matched, self.view, dismissed, closed) + selected, no_wrap=True, overflow="ellipsis"))

    def draw(self) -> None:
        """Fill the table, in one rendering (no intermediate position shown): when the list changes (the
        filter, the tab shown again, a row entering or leaving the view, a theme change). In a narrow
        terminal, First seen shows the relative date only."""
        every = offer_rows()
        self.rows = {row.id: row for row in every}
        rows = in_view(every, self.view)
        with self.app.batch_update():
            self.query_one("#offers", OfferTable).show([self.cells(r, False) for r in rows], [str(r.id) for r in rows],
                                                       narrow_rows=[self.cells(r, True) for r in rows])
            self.show_count()
            self.place_preview()
            self.show_preview()


# The editor of the palette when neither $VISUAL nor $EDITOR is set: the first found on the PATH
DEFAULT_EDITORS = ("nano", "vi")


class JobWatchApp(App):
    TITLE = "job-watch"
    # One mode per tab, each with its own stack of screens: a screen opened on top (offer detail,
    # confirmation) stays in its tab, and Esc only closes such a screen
    MODES = {"home": HomeScreen, "offers": OffersScreen, "collect": CollectScreen, "match": MatchScreen,
             "generate": GenerateScreen}
    DEFAULT_MODE = "home"
    BINDINGS = [*(Binding(str(number), f"app.switch_mode('{mode}')", label, show=False)
                  for number, (mode, label) in enumerate(TABS, 1)),
                Binding("escape", "close", "Back", show=False),
                Binding("q", "quit", "Quit"),
                # The command palette, shown as "Settings" at the right of the footer: the theme (later:
                # open the settings and documents in the editor)
                Binding("ctrl+p", "command_palette", "Settings", show=False, priority=True)]
    # Sober look: neutral background, one accent color (focus), thin rounded borders
    # The screen never scrolls: header, tab bar and footer keep their lines, the body takes the rest
    # of the height (1fr) and scrolls by itself (the offers table, the home numbers)
    CSS = """
    Screen { background: $background; overflow: hidden hidden; }
    TabBar { height: 1; margin: 0 1; }
    .tab-spacer { width: 1fr; }
    #gemini-badge { width: auto; padding: 0 1; }
    QuotasScreen { align: center middle; }
    AddCompanyScreen { align: center middle; }
    #add-box { width: 76; max-width: 100%; height: auto; max-height: 100%; overflow-y: auto; padding: 1 2; background: $surface; border: round $accent; }
    #add-box Input { margin-top: 1; }
    #add-help { margin-top: 1; color: $foreground-muted; }
    #add-result { height: auto; margin-top: 1; }
    #add-question { height: auto; margin-top: 1; padding: 0 1; background: $boost; display: none; }
    #quotas-box { width: 50; max-width: 100%; height: auto; padding: 1 2; background: $surface; border: round $accent; }
    TabLabel.tab { width: auto; padding: 0 1; color: $foreground-muted; }
    TabLabel.tab:hover { color: $foreground; }
    TabLabel.tab.-active { color: $accent; text-style: bold underline; }
    #home-body { height: 1fr; }
    #numbers { height: auto; margin: 1 2; padding: 1 2; background: $surface; border: round $accent 40%; }
    #count { height: 1; margin: 1 2 0 2; color: $foreground-muted; }
    #offers-row { height: 1fr; margin: 0 2; }
    #offers { height: 1fr; width: 1fr; background: $surface; border: round $accent 40%; }
    #preview { width: 40%; height: 1fr; margin-left: 1; padding: 0 1; background: $surface;
               border: round $accent 40%; }
    .link-line { height: 1; margin-top: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #preview-working { height: 1; display: none; }
    #detail-body { height: 1fr; margin: 1 2 0 2; padding: 0 1; background: $surface; border: round $accent 40%; }
    #detail-body:focus { border: round $accent; }
    .detail-section { height: auto; margin-top: 1; }
    #offers:focus { border: round $accent; }
    .run-head { height: auto; margin: 1 2 0 2; }
    .run-blocked { height: auto; margin: 0 2; }
    .run-summary { height: auto; margin: 0 2; }
    #sources { height: 1; margin: 1 2 0 2; }
    #sources Checkbox { width: auto; height: 1; margin-right: 1; }
    .sources-label { width: auto; margin-right: 1; }
    #companies-count { width: auto; }
    #companies-box { width: 70; max-width: 100%; height: 80%; margin: 2 4; padding: 1 2; background: $surface;
                     border: round $accent; }
    #companies-selected { height: 1; margin-bottom: 1; text-style: bold; }
    #company-search { margin-bottom: 1; }
    #companies-help { height: auto; margin-bottom: 1; color: $foreground-muted; }
    #companies { height: 1fr; }
    CompaniesScreen { align: center middle; }
    #run-progress { margin: 1 2 0 2; }
    #task-bar { height: 1; padding: 0 2; color: $foreground-muted; }
    /* A greyed key of the footer: visibly greyed (the default "dim" does not reach the key and its label) */
    FooterKey.-disabled .footer-key--key { color: $text-disabled; text-style: none; }
    FooterKey.-disabled .footer-key--description { color: $text-disabled; }
    .run-line { height: 1; margin: 1 2 0 2; }
    #run-lines { height: 3; margin: 0 2; color: $foreground-muted; }
    .run-body { height: 1fr; }
    #run-results { height: 1fr; min-height: 4; margin: 1 2 1 2; background: $surface; border: round $accent 40%; }
    """

    theme_loaded = False
    task: str | None = None         # the long task running ("collect", "match"): one at a time in the app
    task_done = 0                   # its progress, for the task bar of every tab
    task_total = 0

    def __init__(self):
        super().__init__()
        self.selection: set[int] = set()        # offers ticked for the Generate tab (ids), in memory only
        self.working: dict[int, str] = {}       # offers an action runs on -> the column being computed

    def on_mount(self) -> None:
        self.theme = saved_theme(set(self.available_themes))
        if not self.theme_renders():
            self.theme = config.UI_THEME_DEFAULT
        self.theme_loaded = True

    def set_task(self, task: str | None, total: int = 0) -> None:
        """A long task starts (its kind and number of items) or ends (None): the tab shown updates its
        greyed keys and its reason at once; the others when they are shown again. The Gemini model
        "used now" is forgotten: the badge shows the next request of the task, or the chain."""
        self.task, self.task_done, self.task_total = task, 0, total
        quota.forget_current()
        if hasattr(self.screen, "task_changed"):
            self.screen.task_changed()

    def get_system_commands(self, screen):
        """The command palette (Settings): Textual's commands (theme...), the Gemini quotas, and the files
        edited by hand, opened in the user's editor."""
        yield from super().get_system_commands(screen)
        yield SystemCommand("Gemini quotas", "Requests of today per Gemini model, and when the quotas reset",
                            self.show_quotas)
        for file in files_to_edit():
            yield SystemCommand(f"{file.name} ({file.path.name})", f"{file.help}; opens in your editor ($EDITOR, else nano)",
                                partial(self.edit_file, file.path, file.help))

    def edit_file(self, path: Path, help_text: str) -> None:
        """Open a file in $VISUAL or $EDITOR (neither set: nano, else vi, found on the PATH), the app
        suspended meanwhile (the terminal is the editor's).
        The app never reads the file: it only hands its path over. Not during a long task (it may read
        the file)."""
        shown = path.relative_to(config.BASE_DIR) if path.is_relative_to(config.BASE_DIR) else path
        if self.task:
            self.notify("Wait for the task running to end before editing a file.", severity="warning", timeout=5)
            return
        if not path.exists():
            self.notify(f"Missing file: {shown}. {help_text}.", severity="warning", timeout=8)
            return
        editor = (os.environ.get("VISUAL") or os.environ.get("EDITOR")
                  or next((name for name in DEFAULT_EDITORS if shutil.which(name)), ""))
        if not editor:
            self.notify(f"No editor found: install nano, or export EDITOR=vim (code --wait...), then restart the "
                        f"app. File: {shown}", severity="warning", timeout=10)
            return
        try:
            with self.suspend():
                done = subprocess.run([*shlex.split(editor), str(path)], check=False)
        except SuspendNotSupported:
            self.notify(f"This terminal cannot hand over to an editor: open {shown} yourself.", severity="warning",
                        timeout=8)
            return
        except OSError as error:
            self.notify(f"The editor {editor!r} could not start ({error.strerror or error}).", severity="error",
                        timeout=8)
            return
        if done.returncode:
            self.notify(f"The editor ended with code {done.returncode}: {shown}", severity="warning", timeout=6)
        elif path.name == "user_config.py":
            self.notify("Settings saved? Restart the app to use them.", timeout=6)
        else:
            self.notify(f"Done: {shown}. Used from the next run.", timeout=4)

    def show_quotas(self) -> None:
        self.push_screen(QuotasScreen())

    def get_key_display(self, binding: Binding) -> str:
        """Every key of every footer (greyed ones included) as format.key_label writes it: "[x]", "[ESC]",
        "[CTRL+P]" (the palette key at the right too), never Textual's "^p" or "⏎"."""
        return key_label(binding.key)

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
