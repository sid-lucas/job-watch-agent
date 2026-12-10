"""The display settings of the terminal app kept between launches (config.UI_SETTINGS_PATH, a JSON object
written by the app only): the theme, the display options and the sort of the Offers tab, and the sources and
companies ticked in the Collect tab. Display only, nothing personal.

Each value is checked by its reader (a wrong one gives its default); unknown keys are kept and ignored, so
a file written by a later version still opens. A missing or unreadable file gives the defaults (the app
says so once at its start, ui_problem); the next change writes a valid file again. Every write replaces the
file at once (a temporary file renamed over it): a crash never leaves half a file.
"""
import contextlib
import json
import os
import tempfile

from job_watch import config

VERSION = 1                                     # format of the file, written with every save


def _load() -> tuple[dict, str]:
    """(the settings, why the file could not be read): ({}, "") when there is no file yet."""
    try:
        text = config.UI_SETTINGS_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, ""
    except OSError as error:
        return {}, f"cannot be read: {error.strerror or error}"
    try:
        found = json.loads(text)
    except ValueError:
        return {}, "not valid JSON"
    return (found, "") if isinstance(found, dict) else ({}, "not a JSON object")


def read_ui() -> dict:
    """Every kept setting; empty when the file is missing or unreadable."""
    return _load()[0]


def ui_problem() -> str:
    """Why the file is unreadable ("" when it is fine or missing)."""
    return _load()[1]


def save_ui(name: str, value) -> None:
    """Keep one setting (the others unchanged); nothing written when it is already the kept value."""
    settings = read_ui()
    if name in settings and settings[name] == value and settings.get("version") == VERSION:
        return
    settings[name] = value
    settings["version"] = VERSION
    path = config.UI_SETTINGS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
