"""What the Offers tab shows of the offers read (data.offer_rows), without Textual: the filter ([f], tui/filters.py),
the search ([/]) and the sort ([o], or a click on a column header). The filter, the sort and the preview
are kept between launches in the UI settings (tui/ui_settings.py, key "offers": display only).

By default the table shows the active offers (new and seen) that are matched Apply, Long shot or Check,
or not matched yet: Not eligible, hidden (status "dismissed") and closed offers are shown through the filter.
"""
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_watch import config
from job_watch.matching import labels
from job_watch.text import fold
from job_watch.tui.data import OfferRow, label_order
from job_watch.tui.ui_settings import read_ui, save_ui

NOT_MATCHED = "Not matched"                                     # the label filter of the offers not matched yet
LABEL_CHOICES = (*labels.LABELS, NOT_MATCHED)
# Statuses as stored -> as shown (the status "dismissed" is the hidden one)
STATUS_WORDS = {"new": "New", "seen": "Seen", "dismissed": "Hidden", "closed": "Closed"}
MATCH_CHOICES = (50, 60, 70, 80, 90)                            # Match >= (percent), besides none
DAYS_CHOICES = {0: "today", 7: "7 days", 30: "30 days"}         # First seen within, besides any time

Label = Literal["Apply", "Long shot", "Check", "Not eligible", "Not matched"]
Status = Literal["new", "seen", "dismissed", "closed"]


class OfferFilter(BaseModel):
    """The filter of the Offers tab ([f]); a row is shown when it passes every part."""
    model_config = ConfigDict(extra="ignore")
    labels: list[Label] = [labels.APPLY, labels.LONG_SHOT, labels.CHECK, NOT_MATCHED]
    statuses: list[Status] = ["new", "seen"]
    redo_only: bool = False                     # only the offers whose match must be done again (↻)
    min_score: int | None = Field(default=None, ge=0)   # None: MIN_SCORE (the offers read have it at least)
    min_match: int | None = Field(default=None, ge=0, le=100)   # matched offers only
    company: str = ""                           # "": every company
    days: int | None = Field(default=None, ge=0)        # first seen within so many days (0: today); None: any time


def score_choices(kept: int | None = None) -> list[int]:
    """Score >= values offered above MIN_SCORE (every 10 up to 80), with the kept one when it is another."""
    found = [value for value in range(10, 90, 10) if value > config.MIN_SCORE]
    return sorted({*found, kept}) if kept is not None and kept > config.MIN_SCORE else found


def row_label(row: OfferRow) -> str:
    return row.label or NOT_MATCHED


def passes(found: OfferFilter, row: OfferRow, today: date | None = None) -> bool:
    """Whether the filter shows this row."""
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


def summary(found: OfferFilter) -> str:
    """The filter in a few words, above the table: "default", or what differs from it."""
    default, parts = OfferFilter(), []
    if found.labels != default.labels:
        parts.append(", ".join(name for name in LABEL_CHOICES if name in found.labels) or "no label")
    if found.statuses != default.statuses:
        parts.append(", ".join(STATUS_WORDS[s] for s in STATUS_WORDS if s in found.statuses) or "no status")
    if found.redo_only:
        parts.append("↻ only")
    if found.min_score is not None:
        parts.append(f"score >= {found.min_score}")
    if found.min_match is not None:
        parts.append(f"match >= {found.min_match}%")
    if found.company:
        parts.append(found.company)
    if found.days is not None:
        parts.append(f"seen {DAYS_CHOICES.get(found.days, f'{found.days} days')}" if found.days else "seen today")
    return " · ".join(parts) or "default"


# The orders of the table: [o] goes through SORTS; a click on a column header sorts by its column
SORTS = ("label", "match", "score", "company", "age")
COLUMN_SORTS = {"Label": "label", "Match": "match", "Score": "score", "Company": "company", "Title": "title",
                "Age": "age"}


def _sort_key(sort: str):
    """(key, value present, best first): rows without the value (not matched, no date) always go last."""
    return {"label": (label_order, lambda r: r.match is not None, False),
            "match": (lambda r: r.match, lambda r: r.match is not None, True),
            "score": (lambda r: r.score, lambda r: True, True),
            "company": (lambda r: (fold(r.company), fold(r.title)), lambda r: True, False),
            "title": (lambda r: fold(r.title), lambda r: True, False),
            "age": (lambda r: r.fetched, lambda r: bool(r.fetched), True)}[sort]


def sorted_rows(rows: list[OfferRow], sort: str, reverse: bool = False) -> list[OfferRow]:
    """The rows in the order asked (reverse: the other way), stable: equal rows keep the order of offer_rows
    (by label, best match first)."""
    key, present, descending = _sort_key(sort)
    having = [row for row in rows if present(row)]
    return sorted(having, key=key, reverse=descending != reverse) + [row for row in rows if not present(row)]


class OffersView(BaseModel):
    """What the Offers tab keeps between launches."""
    model_config = ConfigDict(extra="ignore")
    filter: OfferFilter = OfferFilter()
    sort: Literal["label", "match", "score", "company", "title", "age"] = "label"
    reverse: bool = False
    preview: bool | None = None                 # None: by the width of the terminal; True / False: chosen with [p]


def load_view() -> OffersView:
    """The view kept in the UI settings; the default one when missing or invalid (an unknown label, a
    file written by hand)."""
    try:
        return OffersView.model_validate(read_ui().get("offers") or {})
    except ValidationError:
        return OffersView()


def save_view(view: OffersView) -> None:
    save_ui("offers", view.model_dump(mode="json"))
