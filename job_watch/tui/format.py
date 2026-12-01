"""Display formats of the terminal app."""
from datetime import date, datetime

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _ago(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days} days ago"
    for size, unit, limit in ((7, "week", 30), (30, "month", 365), (365, "year", None)):
        if limit is None or days < limit:
            count = max(1, days // size)
            return f"{count} {unit}{'s' if count > 1 else ''} ago"


def when(iso: str | None, today: date | None = None, relative_only: bool = False) -> str:
    """Short date and how long ago, e.g. "30 Nov 2026 · 3 days ago"; "-" when missing or unreadable.
    relative_only: "3 days ago" (narrow terminal). A date in the future (clock or source error) is
    shown without the relative part."""
    try:
        day = datetime.fromisoformat((iso or "")[:10]).date()
    except ValueError:
        return "-"
    text = f"{day.day} {MONTHS[day.month - 1]} {day.year}"
    days = ((today or date.today()) - day).days
    if days < 0:
        return text
    return _ago(days) if relative_only else f"{text} · {_ago(days)}"
