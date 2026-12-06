"""The Offers tab: the table of the kept offers (best match first), the preview of the selected one,
the selection for Generate (Space), dismiss / restore (x), the filter (f), and the detail (Enter)."""
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static

from job_watch import config
from job_watch.tui.data import (VIEWS, OfferRow, Preview, docs_words, few_requirements, few_words, in_view, local_words,
                                no_ad_words, offer_row, offer_rows, preview, showing_line, toggle_dismissed)
from job_watch.tui.detail import DetailScreen
from job_watch.tui.format import when
from job_watch.tui.table import (SPINNER, SPINNER_CELL_SECONDS, Column, OfferTable, link_text, match_cell,
                                 spinner_cell, tone)
from job_watch.tui.tabs import TabScreen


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
    text.append_text(spinner if working == "Match" else match_cell(app, found.match, found.blocking, found.musts, found.excluded))
    text.append("\n")
    if found.local:
        text.append(local_words(found.local) + "\n", style=tone(app, "warning"))
    for reason in found.excluded:
        text.append(f"✗ {reason}\n", style=tone(app, "error"))
    for gap in found.blocking:
        text.append(f"! {gap}\n", style=tone(app, "warning"))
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
        """The cells of one row ("local 35": the score comes from a local model, provisional); a dismissed or closed offer greyed (shown by the filter)."""
        muted = tone(self.app, "foreground-muted", "dim")
        grey = muted if row.status in ("dismissed", "closed") else ""
        match = (Text("-", style=muted, justify="right") if grey
                 else match_cell(self.app, row.match, row.blocking, row.musts, row.excluded))
        score = Text("local " if row.local else "", style=grey or tone(self.app, "warning"), justify="right")
        score.append(str(row.score), style=grey or tone(self.app, "foreground"))
        return (self.mark(row), match, score, Text(row.company, style=grey),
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
