"""Display formats of the terminal app."""
from datetime import date, datetime

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Special keys written by name in capitals ("escape" -> "[ESC]")
KEY_NAMES = {"escape": "ESC", "enter": "ENTER", "space": "SPACE", "tab": "TAB", "up": "UP", "down": "DOWN",
             "left": "LEFT", "right": "RIGHT", "backspace": "BACKSPACE", "delete": "DEL"}
# Punctuation keys written as their character ("question_mark" -> "[?]")
KEY_CHARACTERS = {"question_mark": "?", "slash": "/"}


def key_label(key: str) -> str:
    """One key as the app writes it everywhere (footer, tab bar, action lines, messages): a letter or a
    digit as typed ("[x]", "[R]", "[1]", "[?]"), a special key or a combination in capitals ("[ESC]", "[CTRL+P]")."""
    if key in KEY_CHARACTERS:
        return f"[{KEY_CHARACTERS[key]}]"
    *modifiers, name = key.split("+")
    name = KEY_NAMES.get(name, name if len(name) == 1 else name.upper())
    if modifiers:
        return "[" + "+".join([m.upper() for m in modifiers] + [name.upper()]) + "]"
    return f"[{name}]"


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


def age(iso: str | None, today: date | None = None) -> str:
    """How long ago, in at most 5 characters (the Age column): "today", "3d", "2w", "5mo", "1y"; "-" when
    missing or unreadable; a date in the future (clock or source error) counts as today."""
    try:
        day = datetime.fromisoformat((iso or "")[:10]).date()
    except ValueError:
        return "-"
    days = ((today or date.today()) - day).days
    if days <= 0:
        return "today"
    for size, unit, limit in ((1, "d", 14), (7, "w", 60), (30, "mo", 365)):
        if days < limit:
            return f"{days // size}{unit}"
    return f"{days // 365}y"
