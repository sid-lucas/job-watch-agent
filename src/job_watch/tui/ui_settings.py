"""The display settings of the terminal app kept between launches (config.UI_SETTINGS_PATH, a JSON object):
the theme, and the filter, sort and preview of the Offers tab. Display only, nothing personal."""
import json

from job_watch import config


def read_ui() -> dict:
    """Every kept setting; empty when the file is missing or unreadable (each value is checked by its reader)."""
    try:
        found = json.loads(config.UI_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_ui(name: str, value) -> None:
    """Keep one setting (the others unchanged); nothing written when it is already the kept value."""
    settings = read_ui()
    if name in settings and settings[name] == value:
        return
    settings[name] = value
    config.UI_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.UI_SETTINGS_PATH.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
