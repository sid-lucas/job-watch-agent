"""What the Offers tab shows of the offers read (data.offer_rows), without Textual: the display options of the
Display panel ([f], tui/display.py: a view, the offers per company, the labels, the other filters), the search
([/]) and the sort (a click on a column header; a view sets the first one). The options are kept between
launches in the UI settings (tui/ui_settings.py, key "offers": display only), with the start of the previous
visit.

Views (presets): "To apply" (default: the best 2 offers per company, Apply, Long shot, Check and not matched
yet, by match), "New" (first seen since the previous visit, every label but Not kept, every offer, by date),
"All" (every label, every offer, by date). Any other choice of options is "Custom" (the sort apart).

Offers per company (slots, best_rows: the one place of its rules): the best 1, 2 or 3, or all. Slot 1 the best
match (by label: Apply, Long shot, Check; then the match percent; no matched offer: the best collection score),
slot 2 the best collection score among the others, slot 3 the next best match (none: the next best score).
Never an offer Not eligible or Not kept in a slot (a company without another one shows fewer). Ties: the most
recently first seen first. The other offers of the company are hidden, not deleted (the line above the table
counts them; All shows them). The rows shown are then sorted as any rows: never kept next to the other rows of
their company.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from job_watch import config
from job_watch.matching import labels
from job_watch.text import fold
from job_watch.tui.data import OfferRow, label_order
from job_watch.tui.ui_settings import read_ui, save_ui, ui_problem

NOT_MATCHED = "Not matched"                                     # the label of the offers not matched yet
NOT_KEPT = "Not kept"                                           # set aside by the collection, or under MIN_SCORE
LABEL_CHOICES = (*labels.LABELS, NOT_MATCHED, NOT_KEPT)
LABEL_WORDS = {NOT_MATCHED: "Not matched yet"}                 # how a label is said in the Display panel
# Statuses as stored -> as shown (the status "dismissed" is the hidden one)
STATUS_WORDS = {"new": "New", "seen": "Seen", "dismissed": "Hidden", "closed": "Closed"}
MATCH_CHOICES = (50, 60, 70, 80, 90)                            # Match >= (percent), besides none
DAYS_CHOICES = {0: "today", 7: "7 days", 30: "30 days"}         # First seen within, besides any time

Label = Literal["Apply", "Long shot", "Check", "Not eligible", "Not matched", "Not kept"]
Status = Literal["new", "seen", "dismissed", "closed"]
Sort = Literal["match", "score", "date", "company"]
SORT_WORDS = {"match": "by match", "score": "by collection score", "date": "by date", "company": "by company"}
# Offers per company: the best 1, 2 or 3 (slots), or all (None)
PER_COMPANY = {1: "Best 1", 2: "Best 2", 3: "Best 3", None: "All"}
SLOT_KINDS = ("match", "score", "match")                        # what each slot takes first (see slots)


class OfferFilter(BaseModel):
    """The filters of the Offers tab (Display panel); a row is shown when it passes every part."""
    model_config = ConfigDict(extra="ignore")
    labels: list[Label] = [labels.APPLY, labels.LONG_SHOT, labels.CHECK, NOT_MATCHED]
    statuses: list[Status] = ["new", "seen"]
    redo_only: bool = False                     # only the offers whose match must be done again (↻)
    min_score: int | None = Field(default=None, ge=0)   # None: no minimum beyond the one of the offers read
    min_match: int | None = Field(default=None, ge=0, le=100)   # matched offers only
    company: str = ""                           # "": every company
    days: int | None = Field(default=None, ge=0)        # first seen within so many days (0: today); None: any time
    since_visit: bool = False                   # first seen since the start of the previous visit only


def score_choices(kept: int | None = None) -> list[int]:
    """Score >= values offered above MIN_SCORE (every 10 up to 80), with the kept one when it is another."""
    found = [value for value in range(10, 90, 10) if value > config.MIN_SCORE]
    return sorted({*found, kept}) if kept is not None and kept > config.MIN_SCORE else found


def row_label(row: OfferRow) -> str:
    """The label of a row for the filters: Not kept, its match label, or Not matched."""
    return NOT_KEPT if not row.kept else row.label or NOT_MATCHED


def passes(found: OfferFilter, row: OfferRow, today: date | None = None, since: str | None = None) -> bool:
    """Whether the filters show this row. since: the start of the previous visit (since_visit; None: every
    offer is new)."""
    if row_label(row) not in found.labels or row.status not in found.statuses:
        return False
    if found.redo_only and not row.redo:
        return False
    if found.min_score is not None and row.score < found.min_score:
        return False
    if found.min_match is not None and row.match is not None and row.match < found.min_match:
        return False
    if found.company and row.company != found.company:
        return False
    if found.since_visit and since and (row.first_seen or row.fetched) <= since:
        return False
    if found.days is not None:
        try:
            day = datetime.fromisoformat(row.fetched[:10]).date()
        except ValueError:
            return False
        return day >= (today or date.today()) - timedelta(days=found.days)
    return True


def searched(query: str, row: OfferRow) -> bool:
    """A part of the title, the company or the place, without case or accents; an empty search keeps all."""
    wanted = fold(query, spaces=True)
    return not wanted or any(wanted in fold(text, spaces=True) for text in (row.title, row.company, row.location))


def _recent(row: OfferRow) -> str:
    return row.first_seen or row.fetched


def _sort_key(sort: str):
    """(key, value present, best first): rows without the value (not matched, no date) always go last."""
    return {"match": (label_order, lambda r: r.match is not None and r.kept, False),
            "score": (lambda r: (r.score, _recent(r)), lambda r: True, True),
            "date": (lambda r: _recent(r), lambda r: bool(_recent(r)), True),
            "company": (lambda r: (fold(r.company), fold(r.title)), lambda r: True, False)}[sort]


def _desc(text: str) -> tuple:
    """A text that sorts the other way (the most recent first in an ascending sort); an empty text (no date)
    last, a text before the longer ones it starts."""
    return (*(-ord(char) for char in text), 1)


def sorted_rows(rows: list[OfferRow], sort: str, reverse: bool = False) -> list[OfferRow]:
    """The rows in the order asked (reverse: the other way), stable: equal rows keep the order of offer_rows."""
    key, present, descending = _sort_key(sort)
    having = [row for row in rows if present(row)]
    return sorted(having, key=key, reverse=descending != reverse) + [row for row in rows if not present(row)]


# ---------- offers per company ----------

def slotted(row: OfferRow) -> bool:
    """An offer that may take a slot: neither Not eligible nor Not kept."""
    return row_label(row) not in (labels.NOT_ELIGIBLE, NOT_KEPT)


def _best_match(rows: list[OfferRow]) -> OfferRow | None:
    matched = [row for row in rows if row.label in (labels.APPLY, labels.LONG_SHOT, labels.CHECK)]
    return min(matched, key=lambda r: (labels.rank(r.label), -(r.match or 0), _desc(_recent(r))), default=None)


def _best_score(rows: list[OfferRow]) -> OfferRow | None:
    return min(rows, key=lambda r: (-r.score, _desc(_recent(r))), default=None)


def slots(rows: list[OfferRow], count: int) -> list[OfferRow]:
    """The offers shown for one company, at most count (1 to 3), in slot order: the best match (label, then
    percent), the best collection score among the others, the next best match; a match slot with no matched
    offer left takes the best score. Ties: the most recently first seen first. Never Not eligible or Not kept:
    fewer when the company has nothing else."""
    left = [row for row in rows if slotted(row)]
    chosen = []
    for kind in SLOT_KINDS[:count]:
        best = (_best_match(left) if kind == "match" else None) or _best_score(left)
        if best is None:
            break
        chosen.append(best)
        left.remove(best)
    return chosen


def best_rows(rows: list[OfferRow], sort: str, reverse: bool = False, count: int | None = 2) -> list[OfferRow]:
    """The rows shown, in the order of the sort: every row (count None), or the slots of each company only (a
    company with no slot shows none). The slots only decide which rows are shown: the rows shown are then
    sorted as any rows, never kept next to the other rows of their company."""
    if count is not None:
        by_company: dict[str, list[OfferRow]] = {}
        for row in rows:
            by_company.setdefault(row.company, []).append(row)
        chosen = {id(row) for found in by_company.values() for row in slots(found, count)}
        rows = [row for row in rows if id(row) in chosen]
    return sorted_rows(rows, sort, reverse)


# ---------- the view ----------

class OffersView(BaseModel):
    """What the Offers tab keeps between launches: every display option (the search apart). The sort is set by a
    view, then by a click on a column header, and the preview by [p] (neither in the Display panel). Keys of
    older versions are ignored, or read as the new ones (grouping "all": every offer; the sorts label, age,
    title; the preview "auto", null: shown)."""
    model_config = ConfigDict(extra="ignore")
    filter: OfferFilter = OfferFilter()
    per_company: Literal[1, 2, 3] | None = 2    # None: every offer
    sort: Sort = "match"
    reverse: bool = False
    preview: bool = True                        # wanted ([p]); shown when the terminal is wide enough

    @field_validator("preview", mode="before")
    @classmethod
    def _old_preview(cls, value):
        return True if value is None else value

    @model_validator(mode="before")
    @classmethod
    def _old_grouping(cls, values):
        if isinstance(values, dict) and "per_company" not in values and values.get("grouping") == "all":
            values = {**values, "per_company": None}
        return values

    @field_validator("sort", mode="before")
    @classmethod
    def _old_sorts(cls, value):
        """The sorts kept before the Display panel: label is by match, age by date, title by company."""
        return {"label": "match", "age": "date", "title": "company"}.get(value, value)


def preset(name: str) -> OffersView:
    """The options of a view (preset): To apply, New, All."""
    every = list(LABEL_CHOICES)
    return {"To apply": OffersView(),
            "New": OffersView(filter=OfferFilter(labels=[n for n in every if n != NOT_KEPT], since_visit=True),
                              per_company=None, sort="date"),
            "All": OffersView(filter=OfferFilter(labels=every), per_company=None, sort="date")}[name]


PRESETS = ("To apply", "New", "All")
CUSTOM = "Custom"


def _options(view: OffersView) -> dict:
    """The options that make a view (the sort and the preview apart: a header click or [p] keeps the view);
    labels compared as a set."""
    found = view.model_dump(exclude={"sort", "reverse", "preview"})
    found["filter"]["labels"] = sorted(found["filter"]["labels"])
    found["filter"]["statuses"] = sorted(found["filter"]["statuses"])
    return found


def view_name(view: OffersView) -> str:
    """The name of the view these options make: one of PRESETS, else Custom."""
    return next((name for name in PRESETS if _options(preset(name)) == _options(view)), CUSTOM)


def with_options(view: OffersView, chosen: OffersView) -> OffersView:
    """The options chosen in the Display panel, applied: the sort of their view when it is another view (a
    preset sets the first sort), else the sort kept; the preview always kept."""
    name = view_name(chosen)
    if name != CUSTOM and name != view_name(view):
        return chosen.model_copy(update={"sort": preset(name).sort, "reverse": False, "preview": view.preview})
    return chosen.model_copy(update={"sort": view.sort, "reverse": view.reverse, "preview": view.preview})


def summary(view: OffersView) -> str:
    """The view in a few words, above the table: "To apply · Best 2 per company · by match ▾"."""
    per_company = "All offers" if view.per_company is None else f"{PER_COMPANY[view.per_company]} per company"
    return f"{view_name(view)} · {per_company} · {SORT_WORDS[view.sort]} {'▴' if view.reverse else '▾'}"


def load_view() -> OffersView:
    """The view kept in the UI settings; the default one when missing or invalid (an unknown label, a
    file written by hand)."""
    try:
        return OffersView.model_validate(read_ui().get("offers") or {})
    except ValidationError:
        return OffersView()


def save_view(view: OffersView) -> None:
    save_ui("offers", view.model_dump(mode="json"))


def start_visit(now: str | None = None) -> str | None:
    """The start of this visit kept (the app starts), and the start of the previous one given (None: the
    first visit), for the view New."""
    previous = read_ui().get("visit")
    if not ui_problem():                        # an unreadable file is said first, then written by a change
        save_ui("visit", now or datetime.now(timezone.utc).isoformat(timespec="seconds"))  # as offers are stamped
    return previous if isinstance(previous, str) else None
