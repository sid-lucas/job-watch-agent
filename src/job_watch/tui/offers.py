"""The Offers tab: the table of the offers (by default the best 2 per company, best match first), the preview of
the selected one at the right (p shows or hides it), the selection for Generate (Space), hide / restore (h),
the search (/), the Display panel (f, tui/display.py: the view, the offers per company, the labels, the other
filters), the check of the links (c, tui/link_check.py), a sort by a click on a column header, and the detail
(Enter). The display options, the sort and the
preview are kept between launches (tui/offer_view.py); the search is not."""
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Input, Static

from job_watch import config
from job_watch.tui.data import (OfferRow, Preview, docs_words, few_requirements, few_words, links_to_check, local_words,
                                no_ad_words, offer_row, offer_rows, preview, toggle_hidden)
from job_watch.tui.detail import DetailScreen, status_text
from job_watch.tui.display import DisplayScreen
from job_watch.tui.link_check import LinkCheckScreen
from job_watch.tui.format import age, when
from job_watch.tui.offer_view import (LABEL_CHOICES, NOT_KEPT, best_rows, load_view, passes, row_label,
                                      save_view, searched, summary)
from job_watch.tui.table import (LABEL_WIDTH, SPINNER, SPINNER_CELL_SECONDS, Column, OfferTable, OpenTable, Tailed,
                                 label_cell, link_text, match_cell, percent_cell, spinner_cell, tone)
from job_watch.tui.tabs import TabScreen, blocked_reason


# A click on a column header sorts by its column (a second click: the other way)
COLUMN_SORTS = {"Label": "match", "Match": "match", "Score": "score", "Company": "company", "Age": "date"}


def preview_text(app: App, found: Preview | None, selected: bool = False, working: str = "") -> Text:
    """The preview panel: the offer in full (plain text: titles from the web are never markup)."""
    if found is None:
        return Text("No offer selected.", style=tone(app, "foreground-muted", "dim"))
    muted = tone(app, "foreground-muted", "dim")
    text = Text(found.title + "\n", style="bold")
    text.append(" · ".join(part for part in (found.company, found.location, found.source) if part) + "\n", style=muted)
    text.append_text(status_text(app, found.status, found.check_note))     # the words of the detail head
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
    text.append_text(spinner if working == "Match" else match_cell(app, found.match, found.blocking, found.musts,
                                                                   found.excluded, found.parts.get("capped")))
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


class SearchInput(Input):
    """The search above the table ([/]): Esc clears it, then goes back to the table; Enter or down goes back
    to the table, the search kept."""
    BINDINGS = [Binding("escape", "leave(True)", "Clear search"), Binding("down", "leave(False)", "Table", show=False)]

    def action_leave(self, clear: bool) -> None:
        if clear and self.value:
            self.value = ""
        else:
            self.screen.query_one("#offers", OfferTable).focus()


class OffersScreen(TabScreen):
    TAB = "offers"
    COLUMNS = [Column(" "), Column("Label", width=LABEL_WIDTH), Column("Match"), Column("Score"), Column("Company", config.TUI_COMPANY_WIDTH),
               Column("Title", config.TUI_TITLE_WIDTH, mark=2), Column("Age")]
    BINDINGS = [Binding("enter", "open_detail", "Open", show=True), Binding("space", "select", "Select"),
                Binding("h", "hide", "Hide"), Binding("l", "open_link", "Link"),
                # / is written in the search box (and in the [?] panel): a footer short enough for 120 columns
                Binding("slash", "search", "Search", show=False), Binding("f", "display", "Display"),
                Binding("p", "preview", "Preview"), Binding("c", "check_links", "Links")]

    def __init__(self):
        super().__init__()
        self.view = load_view()                     # every display option, kept between launches
        self.hidden = 0                             # the rows the offers per company hide
        self.shown: Preview | None = None           # the offer of the preview
        self.rows: dict[int, OfferRow] = {}         # every row read last (the shown and the filtered out)
        self.turning: set[int] = set()              # the offers an action ran on (their rows read again at its end)
        self.query_text = ""                        # the search ([/]), not kept

    def body(self) -> ComposeResult:
        with Horizontal(id="offers-bar"):
            yield SearchInput(placeholder="[/] Search a title, a company, a place", id="search", compact=True)
            yield Static(id="view-line")
        yield Static(id="count")
        with Horizontal(id="offers-row"):
            yield OpenTable(self.COLUMNS, id="offers")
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
            if str(offer_id) not in table.keys:
                continue
            if column == "Docs":                    # the documents: the mark after the title turns
                table.set_cell(str(offer_id), "Title", Tailed(self.rows[offer_id].title,
                                                              Text(" ") + spinner_cell(self.app, self.tick)))
            else:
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

    def wide(self) -> bool:
        return self.size.width >= config.TUI_PREVIEW_MIN_WIDTH

    def place_preview(self) -> None:
        """At the right, 40 % of the width, when wanted ([p]) and the terminal has PREVIEW_MIN_WIDTH columns;
        hidden below."""
        panel = self.query_one("#preview")
        shown = self.view.preview and self.wide()
        if panel.display != shown:
            panel.display = shown
            if shown:
                self.show_preview()

    def action_preview(self) -> None:
        """p: the preview shown or hidden, kept between launches; in a narrow terminal, why it stays hidden."""
        if not self.wide():
            self.notify(f"Preview: needs a terminal of {config.TUI_PREVIEW_MIN_WIDTH} columns at least "
                        f"(now {self.size.width}).", timeout=4, markup=False)
            return
        self.view.preview = not self.view.preview
        save_view(self.view)
        self.place_preview()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.show_preview()

    def show_preview(self) -> None:
        """The offer under the cursor in the preview (read only when the preview is shown)."""
        if not self.query_one("#preview").display:
            return
        found = preview(self.selected()) if self.selected() is not None else None
        self.shown = found                          # kept for the indicator (no read at each frame)
        self.query_one("#preview-text", Static).update(
            preview_text(self.app, found, selected=self.selected() in self.app.selection,
                         working=self.app.working.get(self.selected(), "")))
        self.show_working()
        self.query_one("#preview-link", Static).update(link_text(found.link if found else "", self.app))

    def selected(self) -> int | None:
        """The id of the offer selected in the table."""
        table = self.query_one("#offers", OfferTable)
        key = table.keys[table.cursor_row] if table.keys and 0 <= table.cursor_row < len(table.keys) else None
        return int(key) if key else None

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

    def action_hide(self) -> None:
        """h: hide the selected offer (status "dismissed"), or restore it; the selection stays at the same place."""
        if self.selected() is None:
            return
        offer_id = self.selected()
        status = toggle_hidden(offer_id)
        self.notify("Hidden ([f] Display, Status Hidden, shows the hidden offers)." if status == "dismissed"
                    else "Restored.", timeout=3, markup=False)
        self.refresh_row(offer_id)                  # its row only, unless it leaves the view

    def action_search(self) -> None:
        """/: the search above the table (the table follows as you type)."""
        self.query_one("#search", SearchInput).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_text = event.value
        self.draw()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#offers", OfferTable).focus()

    def action_display(self) -> None:
        """f: the Display panel, on top of the tab; applied with f or Enter, kept between launches. The table is
        drawn again once, when the tab is shown again (on_screen_resume, after this callback)."""
        def chosen(found) -> None:
            if found is not None:
                self.view = found
                save_view(self.view)
        self.app.push_screen(DisplayScreen(self.view, [row.company for row in self.rows.values()]), chosen)

    def action_check_links(self) -> None:
        """c: check the links of the offers ticked, shown, or every kept one (a choice on top of the tab); the
        offers whose page is gone become Closed. The ticks are cleared after a check of the ticked offers."""
        if reason := blocked_reason(self.app.task):
            self.notify(reason, severity="warning", timeout=4, markup=False)
            return
        table = self.query_one("#offers", OfferTable)
        scopes = {"selected": links_to_check(set(self.app.selection)) if self.app.selection else [],
                  "displayed": links_to_check({int(key) for key in table.keys}) if table.keys else [],
                  "all": links_to_check()}

        def ended(found) -> None:
            if found is None:
                return
            if found["scope"] == "selected":
                self.app.selection.clear()
            self.draw()                             # closed offers leave the default view; the preview too
            self.notify(f"Links: {found['summary']}", timeout=6, markup=False)
        self.app.push_screen(LinkCheckScreen(scopes), ended)

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        """A click on a column header: sorted by that column; clicked again, the other way."""
        event.stop()
        sort = COLUMN_SORTS.get(str(event.column_key.value))
        if sort:
            self.sort_by(sort, not self.view.reverse if sort == self.view.sort else False)

    def sort_by(self, sort: str, reverse: bool) -> None:
        self.view.sort, self.view.reverse = sort, reverse
        save_view(self.view)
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

    def cells(self, row: OfferRow) -> tuple:
        """The cells of one row: its label in its color, its match percent ("!" blocking gap, "↻" to redo),
        its score ("local 35": from a local model, provisional), a ✓
        after the title when a CV or a letter is written, its age; a hidden, closed or not kept offer greyed
        (shown by the Display panel)."""
        muted = tone(self.app, "foreground-muted", "dim")
        grey = muted if row.status in ("dismissed", "closed") or not row.kept else ""
        label = (Text(NOT_KEPT if not row.kept else row.label or "-", style=grey) if grey
                 else label_cell(self.app, row.label))
        match = (Text("-" if row.match is None or row.excluded else f"{row.match:.0f}%", style=grey, justify="right")
                 if grey else percent_cell(self.app, row.match, row.blocking, row.musts, row.excluded, row.redo))
        score = Text("local " if row.local else "", style=grey or tone(self.app, "warning"), justify="right")
        score.append(str(row.score), style=grey or tone(self.app, "foreground"))
        docs = Text(" ✓", style=grey or tone(self.app, "success")) if row.docs else Text("")
        return (self.mark(row), label, match, score, Text(row.company, style=grey), Tailed(row.title, docs, style=grey),
                Text(age(row.fetched), style=grey, justify="right"))

    def visible(self, row: OfferRow) -> bool:
        """Shown by the filters and the search (before the offers per company)."""
        return passes(self.view.filter, row, since=self.app.previous_visit) and searched(self.query_text, row)

    def refresh_row(self, offer_id: int) -> None:
        """One offer read again: its cells changed in place (its place kept, even if the sort would move it);
        the whole table only when it enters or leaves the view (or is no longer shown), or when the offers per
        company are limited (a change may give a company other slots)."""
        row = offer_row(offer_id)
        table = self.query_one("#offers", OfferTable)
        if row is None or self.visible(row) != (str(offer_id) in table.keys) or self.view.per_company is not None:
            self.draw()
            return
        if str(offer_id) not in table.keys:
            return
        self.rows[offer_id] = row
        table.update_row(str(offer_id), self.cells(row))
        self.show_count()
        if self.selected() == offer_id:
            self.show_preview()

    def show_count(self) -> None:
        """The lines above the table, from the rows read last (no read of the databases): the view, the offers per
        company and the sort, then how many offers are shown, out of every one read, how many the offers per
        company hide, and the shown ones by label."""
        self.query_one("#view-line", Static).update(Text(f"View: {summary(self.view)} [f]", no_wrap=True,
                                                         overflow="ellipsis"))
        table = self.query_one("#offers", OfferTable)
        shown = [self.rows[int(key)] for key in table.keys if int(key) in self.rows]
        parts = [f"{len(shown)} of {len(self.rows)} {'offer' if len(self.rows) == 1 else 'offers'}"]
        if self.hidden:
            parts.append(f"{self.hidden} {'offer' if self.hidden == 1 else 'offers'} hidden by Offers per company "
                         "([f] All shows them)")
        for name in LABEL_CHOICES:
            count = sum(row_label(row) == name for row in shown)
            if count:
                parts.append(f"{count} {name}")
        for count, words in ((sum(row.status == "new" for row in shown), "new"),
                             (sum(row.redo for row in shown), "↻ to redo"),
                             (len(self.app.selection), "selected")):
            if count:
                parts.append(f"{count} {words}")
        self.query_one("#count", Static).update(Text(" · ".join(parts), no_wrap=True, overflow="ellipsis"))

    def shown_rows(self, every: list[OfferRow]) -> list[OfferRow]:
        """The rows of the table, in order: filtered and searched, the best ones of each company, sorted; how many
        the offers per company hide is kept for the line above the table."""
        rows = [row for row in every if self.visible(row)]
        shown = best_rows(rows, self.view.sort, self.view.reverse, self.view.per_company)
        self.hidden = len(rows) - len(shown)
        return shown

    def draw(self) -> None:
        """Fill the table, in one rendering (no intermediate position shown): when the list changes (the
        display options, the search, the sort, the tab shown again, a row entering or leaving the view, a theme
        change). The sorted column has an arrow in its header (▴: the other way)."""
        every = offer_rows(not_kept=NOT_KEPT in self.view.filter.labels)
        self.rows = {row.id: row for row in every}
        shown = self.shown_rows(every)
        table = self.query_one("#offers", OfferTable)
        sorted_column = "Label" if self.view.sort == "match" else next(
            (column for column, sort in COLUMN_SORTS.items() if sort == self.view.sort), "")
        table.headers = {sorted_column: f"{sorted_column} {'▴' if self.view.reverse else '▾'}"}
        with self.app.batch_update():
            table.show([self.cells(row) for row in shown], [str(row.id) for row in shown])
            self.show_count()
            self.place_preview()
            self.show_preview()
