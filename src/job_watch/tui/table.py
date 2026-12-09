"""Tables of offers, shared by the tabs (Offers, Collect, Match, Generate): colors of the active theme, text columns cut
with "…" at their widest width, and narrower in a narrow terminal so that the other columns always stay
visible in full. Plus the loading indicator of the runs.

Text from the web (titles, companies) is always plain text, never read as markup.
"""
from typing import NamedTuple

from rich.cells import cell_len
from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.color import Color, ColorParseError
from textual.widgets import DataTable

from job_watch import config
from job_watch.matching import labels

# Loading indicator of a run (braille), one frame per tick, in the accent color
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# Columns of labels: wide enough for every label in full, whatever the rows shown when the table was drawn
# (a cell changed in place keeps the width of its column). LABEL_WIDTH: the label alone ("Not eligible");
# MATCH_CELL_WIDTH: the label and its percent ("Long shot 100%"), as match_cell shows it
LABEL_WIDTH = max(cell_len(name) for name in labels.LABELS)
MATCH_CELL_WIDTH = max(LABEL_WIDTH, *(cell_len(f"{name} 100%") for name in labels.LABELS if name != labels.NOT_ELIGIBLE))
SPINNER_SECONDS = 0.08
SPINNER_CELL_SECONDS = 0.15     # the indicator in one cell of a table (a row an action runs on): slower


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


def match_tone(label: str) -> str | None:
    """Theme variable of a label (matching/labels.py): success for Apply, warning for Check, error for
    Not eligible, none for Long shot."""
    return labels.TONES[label]


def match_cell(app: App, match: float | None, blocking: list[str], musts: int | None = None,
               excluded: list[str] | None = None, capped: list[str] | None = None) -> Text:
    """The label of a matched offer, then its percent, in the colors of the theme: "Apply 82%",
    "Long shot 55%", "Check 60%" (a blocking gap), "Check (2 req.)" (fewer than MATCH_MIN_REQUIREMENTS
    must requirements kept: the percent is no score), "Not eligible" without percent (a condition of the
    ad the profile fails: excluded); capped: the conditions it falls a little short of (at most Long shot);
    musts: None when unknown."""
    if match is None:
        return Text("-", style=tone(app, "foreground-muted", "dim"), justify="right")
    name = labels.label(match, blocking, musts, excluded, capped)
    if name == labels.NOT_ELIGIBLE:
        shown = name
    elif labels.few_requirements(musts):
        shown = f"{name} ({musts} req.)"
    else:
        shown = f"{name} {match:.0f}%"
    color = match_tone(name)
    return Text(shown, style=tone(app, color) if color else "", justify="right")


def label_cell(app: App, name: str | None) -> Text:
    """The Label column of the Offers tab: the label in the color of the theme, "-" when not matched yet."""
    if name is None:
        return Text("-", style=tone(app, "foreground-muted", "dim"))
    color = match_tone(name)
    return Text(name, style=tone(app, color) if color else "")


def percent_cell(app: App, match: float | None, blocking: list[str], musts: int | None = None,
                 excluded: list[str] | None = None, redo: bool = False) -> Text:
    """The Match column of the Offers tab, next to the label: "84%", "(2 req.)" (too few must requirements:
    the percent is no score), "-" (not matched, or Not eligible: no percent); then "!" for a blocking gap
    and "↻" when the match must be done again (requirements or profile changed)."""
    if match is None or excluded:
        cell = Text("-", style=tone(app, "foreground-muted", "dim"))
    elif labels.few_requirements(musts):
        cell = Text(f"({musts} req.)")
    else:
        cell = Text(f"{match:.0f}%")
    if blocking and match is not None and not excluded:
        cell.append(" !", style=tone(app, "warning"))
    if redo:
        cell.append(" ↻", style=tone(app, "accent"))
    cell.justify = "right"
    return cell


class Tailed(Text):
    """A text cell ending with a mark (e.g. the documents of an offer after its title) that stays in sight
    when the text is cut: the text before it is cut instead."""

    def __init__(self, text: str | Text, tail: Text, style: str = ""):
        super().__init__(style=style, no_wrap=True)
        self.append_text(text) if isinstance(text, Text) else self.append(text)
        self.head = len(self.plain)
        self.append_text(tail)


def spinner_cell(app: App, tick: int) -> Text:
    """One frame of the loading indicator, in the accent color of the theme."""
    return Text(SPINNER[tick % len(SPINNER)], style=tone(app, "accent"), justify="right")


def link_text(url: str, app: App) -> Text:
    """A link on one line: cut with "…" when the line is too short to show it whole, and still pointing
    to the whole URL when clicked (the link of the style is the full URL, never the visible part)."""
    if not url:
        return Text("")
    from rich.style import Style
    return Text(url, style=Style(link=url, underline=True, color=tone(app, "accent") or None),
                no_wrap=True, overflow="ellipsis", end="")


def text_widths(available: int, fixed: list[int], wanted: list[int], padding: int = 2) -> list[int]:
    """Widths of the text columns: at most their wanted widths (longest text, capped by the config),
    narrower when the other columns (fixed widths, always shown in full) would not fit in the available
    width; padding: cells added around each column. Shrunk in proportion, the last text column takes
    what is left. At least 1 character each ("…"): in a very narrow terminal the fixed columns alone no
    longer fit, and the table scrolls sideways."""
    free = available - sum(width + padding for width in fixed) - len(wanted) * padding
    if free >= sum(wanted):
        return list(wanted)
    total = max(1, sum(wanted))
    widths = [max(1, min(want, free * want // total)) for want in wanted[:-1]]
    return widths + [max(1, min(wanted[-1], free - sum(widths)))]


def cut(text: str | Text, width: int) -> Text:
    """Plain text (or styled Text) cut to width cells, with "…" when longer (the full text is for the
    detail screen)."""
    if isinstance(text, Tailed) and text.cell_len > width:
        head, tail = text[:text.head], text[text.head:]
        head.truncate(max(1, width - tail.cell_len), overflow="ellipsis")
        head.append_text(tail)
        head.no_wrap = True
        return head
    cell = text.copy() if isinstance(text, Text) else Text(text)
    cell.no_wrap = True
    cell.truncate(width, overflow="ellipsis")
    return cell


class Column(NamedTuple):
    label: str
    widest: int = 0         # a text column (str or Text cells), cut with "…" at this width; 0: shown in full
    width: int = 0          # a column shown in full: at least this wide (cells that change while it shows)
    mark: int = 0           # a text column of Tailed cells: room kept for the mark at their end (it may come later)


def text_len(cell, mark: int) -> int:
    """The width a text cell wants: a Tailed cell, its text and at least mark cells for its mark."""
    if isinstance(cell, Tailed):
        return cell_len(cell.plain[:cell.head]) + max(mark, cell_len(cell.plain[cell.head:]))
    return cell_len(str(cell)) + mark


class OfferTable(DataTable):
    """A table of offers: columns of fixed cells (Text, shown in full) and text columns (str, cut with
    "…"). Drawn again on resize."""

    def __init__(self, columns: list[Column], **options):
        super().__init__(cursor_type="row", **options)
        self.spec = columns
        self.rows_data: list[tuple] = []
        self.keys: list[str] = []
        self.full_widths = False                # text columns at their widest from the start (a growing list)
        self.followed_y = 0.0                   # the scroll the table set last (another one: the user scrolled)
        self.headers: dict[str, str] = {}       # column -> header shown in its place (e.g. "Score ▾", the sort)

    def header(self, index: int) -> str:
        label = self.spec[index].label
        return self.headers.get(label, label)

    def show(self, rows: list[tuple], keys: list[str]) -> None:
        self.rows_data, self.keys = list(rows), list(keys)
        self.draw()

    def update_row(self, key: str, row: tuple) -> None:
        """Change every cell of one row in place (a row read again): the table is not built again, its
        cursor and scroll stay; a value longer than its column is cut, the widths are kept."""
        index = self.keys.index(key)
        self.rows_data[index] = row
        for column, value in zip(self.spec, row):
            self.update_cell(key, column.label, cut(value, self.columns[column.label].width) if column.widest
                             else value)

    def append_row(self, key: str, row: tuple) -> None:
        """One row added at the end, the table not built again (a growing list: set full_widths, the
        widths are kept); the view follows the new row when it showed the end of the list before."""
        following = self.scroll_y >= self.max_scroll_y
        self.rows_data.append(row)
        self.keys.append(key)
        self.add_row(*(cut(value, self.columns[column.label].width) if column.widest else value
                       for column, value in zip(self.spec, row)), key=key)
        if following:
            self.call_after_refresh(self.scroll_end, animate=False)

    def follow_row(self, key: str) -> None:
        """Show one row changed in place (a queue that advances), unless the user scrolled since the
        table last moved the view."""
        if self.scroll_y != self.followed_y:
            return
        index = self.keys.index(key)

        def reveal() -> None:
            # Textual's own way to keep its cursor in view (private helpers of DataTable), for a row
            self.scroll_to_region(self._get_row_region(index), animate=False, spacing=self._get_fixed_offset(),
                                  force=True)
            self.followed_y = self.scroll_y
        self.call_after_refresh(reveal)

    def set_cell(self, key: str, label: str, value: Text | str) -> None:
        """Change one cell (e.g. the loading indicator) without drawing the whole table again."""
        index, column = self.keys.index(key), [c.label for c in self.spec].index(label)
        row = list(self.rows_data[index])
        row[column] = value
        self.rows_data[index] = tuple(row)
        if self.spec[column].widest:
            value = cut(value, self.columns[label].width)
        self.update_cell(key, label, value)

    def available(self) -> int:
        """Width inside the table for the columns (border and vertical scrollbar left out); 0 before layout."""
        return max(0, self.region.width - self.styles.gutter.width - self.styles.scrollbar_size_vertical)

    def on_resize(self) -> None:
        self.draw()

    def draw(self) -> None:
        cursor, scrolled = self.cursor_row, (self.scroll_x, self.scroll_y)
        self.clear(columns=True)
        texts = [i for i, column in enumerate(self.spec) if column.widest]
        others = [i for i, column in enumerate(self.spec) if not column.widest]
        wanted = [self.spec[i].widest if self.full_widths else
                  min(self.spec[i].widest, max([cell_len(self.header(i)),
                                                *(text_len(r[i], self.spec[i].mark) for r in self.rows_data)]))
                  for i in texts]
        rows = self.rows_data
        fixed = [max([cell_len(self.header(i)), self.spec[i].width, *(r[i].cell_len for r in rows)]) for i in others]
        widths = text_widths(self.available(), fixed, wanted, 2 * self.cell_padding) if self.available() \
            else list(wanted)
        width = dict(zip(texts, widths)) | dict(zip(others, fixed))
        for i, column in enumerate(self.spec):
            self.add_column(self.header(i), width=width[i], key=column.label)
        for row, key in zip(rows, self.keys):
            self.add_row(*(cut(cell, width[i]) if i in texts else cell for i, cell in enumerate(row)), key=key)
        self.followed_y = scrolled[1]
        if self.rows_data:                          # the same row and the same scroll: the list never jumps
            self.move_cursor(row=min(cursor, len(self.rows_data) - 1), scroll=False)
            self.call_after_refresh(self.scroll_to, x=scrolled[0], y=scrolled[1], animate=False)


class OpenTable(OfferTable):
    """A table whose Enter opens the detail of the offer of its row (the screen handles DataTable.RowSelected),
    shown in the footer as "[ENTER] Open". The DataTable binds Enter hidden, and the focused table comes
    before the screen in the footer: without this, Enter was never shown."""
    BINDINGS = [Binding("enter", "select_cursor", "Open")]
