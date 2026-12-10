"""The Gemini quotas of today, opened from the command palette (Ctrl+P, "Settings"): every model with a
known limit or a request today, its requests, its daily limit, and when the quotas reset."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Static

from job_watch import config, quota
from job_watch.tui.table import tone
from job_watch.tui.tabs import quota_tone


def quota_lines(app) -> Text:
    counts = quota.today()
    models = list(config.GEMINI_DAILY_LIMITS) + [m for m in counts if m not in config.GEMINI_DAILY_LIMITS]
    text = Text(f"Requests today; the quotas reset at midnight Pacific time, in {quota.hours_to_reset()}h.\n\n",
                style=tone(app, "foreground-muted", "dim"))
    width = max((len(quota.short_name(m)) for m in models), default=0)
    for model in models:
        count, limit = counts.get(model, 0), config.GEMINI_DAILY_LIMITS.get(model)
        name = quota_tone(count, limit)
        text.append(f"{quota.short_name(model):<{width}}  ")
        text.append(f"{count:>4}/{limit if limit else '?'}\n", style=tone(app, name) if name else "")
    return text


class QuotasScreen(ModalScreen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def compose(self) -> ComposeResult:
        with Vertical(id="quotas-box"):
            yield Static(Text("Gemini quotas", style="bold"))
            yield Static(quota_lines(self.app), id="quotas")
        yield Footer(compact=True)
