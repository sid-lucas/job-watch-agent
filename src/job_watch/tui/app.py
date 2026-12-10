"""The terminal app (Textual), keyboard only: tabs [1] Home, [2] Offers, [3] Collect, [4] Match, [5] Generate.
Each tab has its own module (home, offers, runs); this one holds the app: modes, keys, CSS, theme, palette.

    python -m job_watch.tui

Colors come from the active Textual theme only (CSS variables, or the same variables resolved for the
rich text of the screens, drawn again when the theme changes). The theme is chosen in the command
palette (Ctrl+P, "Settings" in the footer) and kept in config.UI_SETTINGS_PATH.
"""
from functools import partial
from pathlib import Path

from textual.app import App, SystemCommand
from textual.binding import Binding

from job_watch import checks, config, llm, quota
from job_watch.tui.data import HomeNumbers, OfferRow, files_to_edit
from job_watch.tui.editor import edit_file
from job_watch.tui.format import key_label
from job_watch.tui.home import HomeScreen, home_text
from job_watch.tui.offer_view import start_visit
from job_watch.tui.offers import OffersScreen
from job_watch.tui.quotas import QuotasScreen
from job_watch.tui.collect import CollectScreen
from job_watch.tui.generate import GenerateScreen
from job_watch.tui.match import MatchScreen
from job_watch.tui.table import match_cell
from job_watch.tui.tabs import TABS
from job_watch.tui.ui_settings import read_ui, save_ui, ui_problem


def saved_theme(available: set[str]) -> str:
    """The theme kept in the UI settings, or the default one when missing, unreadable or unknown."""
    name = read_ui().get("theme")
    return name if isinstance(name, str) and name in available else config.UI_THEME_DEFAULT


def save_theme(name: str) -> None:
    """Keep the theme for the next launch."""
    save_ui("theme", name)


class JobWatchApp(App):
    TITLE = "job-watch"
    # One mode per tab, each with its own stack of screens: a screen opened on top (offer detail,
    # confirmation) stays in its tab, and Esc only closes such a screen
    MODES = {"home": HomeScreen, "offers": OffersScreen, "collect": CollectScreen, "match": MatchScreen,
             "generate": GenerateScreen}
    DEFAULT_MODE = "home"
    BINDINGS = [*(Binding(str(number), f"app.switch_mode('{mode}')", label, show=False)
                  for number, (mode, label) in enumerate(TABS, 1)),
                Binding("escape", "close", "Back", show=False),
                # After the keys of the screen, the same on every screen: the keys of the screen, explained
                # (Textual's help panel, at the right), and quit
                Binding("question_mark", "keys", "Keys"),
                Binding("q", "quit", "Quit"),
                # The command palette, shown as "Settings" at the right of the footer: the theme, the
                # Gemini quotas, the files edited by hand
                Binding("ctrl+p", "command_palette", "Settings", show=False, priority=True)]
    # Sober look: neutral background, one accent color (focus), thin rounded borders
    # The screen never scrolls: header, tab bar and footer keep their lines, the body takes the rest
    # of the height (1fr) and scrolls by itself (the offers table, the home numbers)
    CSS = """
    Screen { background: $background; overflow: hidden hidden; }
    TabBar { height: 1; margin: 0 1; }
    .tab-spacer { width: 1fr; }
    #gemini-badge { width: auto; padding: 0 1; }
    #kie-badge { width: auto; padding: 0 1; }
    QuotasScreen { align: center middle; }
    AddCompanyScreen { align: center middle; }
    #add-box { width: 76; max-width: 100%; height: auto; max-height: 100%; overflow-y: auto; padding: 1 2; background: $surface; border: round $accent; }
    #add-box Input { margin-top: 1; }
    #add-help { margin-top: 1; color: $foreground-muted; }
    #add-result { height: auto; margin-top: 1; }
    #add-question { height: auto; margin-top: 1; padding: 0 1; background: $boost; display: none; }
    #quotas-box { width: 50; max-width: 100%; height: auto; padding: 1 2; background: $surface; border: round $accent; }
    TabLabel.tab { width: auto; padding: 0 1; color: $foreground-muted; }
    TabLabel.tab:hover { color: $foreground; }
    TabLabel.tab.-active { color: $accent; text-style: bold underline; }
    #home-body { height: 1fr; }
    #numbers { height: auto; margin: 1 2; padding: 1 2; background: $surface; border: round $accent 40%; }
    #offers-bar { height: 1; margin: 0 2; }
    #search { width: 1fr; height: 1; }
    #view-line { width: auto; margin-left: 2; color: $foreground-muted; }
    #count { height: 1; margin: 0 2; color: $foreground-muted; }
    #offers-row { height: 1fr; margin: 0 2; }
    #offers { height: 1fr; width: 1fr; background: $surface; border: round $accent 40%; }
    #preview { width: 40%; height: 1fr; margin-left: 1; padding: 0 1; background: $surface;
               border: round $accent 40%; }
    #preview-working { height: 1; display: none; }
    .link-line { height: 1; margin-top: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #detail-body { height: 1fr; margin: 1 2 0 2; padding: 0 1; background: $surface; border: round $accent 40%; }
    #detail-body:focus { border: round $accent; }
    .detail-section { height: auto; margin-top: 1; }
    #offers:focus { border: round $accent; }
    .run-head { height: auto; margin: 1 2 0 2; }
    .run-blocked { height: auto; margin: 0 2; }
    .run-summary { height: auto; margin: 0 2; }
    #sources { height: 1; margin: 1 2 0 2; }
    #sources Checkbox { width: auto; height: 1; margin-right: 1; }
    .sources-label { width: auto; margin-right: 1; }
    #companies-count { width: auto; }
    #companies-box { width: 70; max-width: 100%; height: 80%; margin: 2 4; padding: 1 2; background: $surface;
                     border: round $accent; }
    #companies-selected { height: 1; margin-bottom: 1; text-style: bold; }
    #company-search { margin-bottom: 1; }
    #companies-help { height: auto; margin-bottom: 1; color: $foreground-muted; }
    #companies { height: 1fr; }
    CompaniesScreen { align: center middle; }
    #choose-sources { height: 1; margin-bottom: 1; }
    #choose-sources Checkbox { width: auto; height: 1; margin-right: 2; }
    ConfirmScreen { align: center middle; }
    DisplayScreen { align: center middle; }
    #display-box { width: 86; max-width: 100%; height: auto; max-height: 100%; overflow-y: auto; padding: 1 2;
                   background: $surface; border: round $accent; }
    .display-line { height: 1; }
    .display-line Checkbox { width: auto; height: 1; margin-right: 2; }
    .display-line RadioSet { layout: horizontal; width: auto; height: 1; border: none; }
    .display-line RadioButton { width: auto; margin-right: 2; }
    .display-line Select { width: 22; }
    .display-name { width: 20; }
    .display-next { width: 12; margin-left: 3; }
    .display-title { margin-bottom: 1; }
    .display-group { margin-top: 1; }
    .display-gap { margin-top: 1; }
    #display-help { margin-top: 1; color: $foreground-muted; }
    LinkCheckScreen { align: center middle; }
    #links-box { width: 72; max-width: 100%; height: auto; max-height: 100%; padding: 1 2; background: $surface;
                 border: round $accent; }
    #links-box RadioSet { layout: horizontal; width: auto; height: 1; border: none; }
    #links-box RadioButton { width: auto; margin-right: 2; }
    .links-line { height: auto; margin-top: 1; }
    #links-progress { margin-top: 1; }
    .links-help { margin-top: 1; color: $foreground-muted; }
    #confirm-box { width: 64; max-width: 100%; height: auto; padding: 1 2; background: $surface; border: round $accent; }
    #confirm-detail { margin-top: 1; }
    #confirm-help { margin-top: 1; color: $foreground-muted; }
    #run-progress { margin: 1 2 0 2; }
    #task-bar { height: 1; padding: 0 2; color: $foreground-muted; }
    /* A greyed key of the footer: visibly greyed (the default "dim" does not reach the key and its label) */
    FooterKey.-disabled .footer-key--key { color: $text-disabled; text-style: none; }
    FooterKey.-disabled .footer-key--description { color: $text-disabled; }
    .run-line { height: 1; margin: 1 2 0 2; }
    #run-lines { height: 3; margin: 0 2; color: $foreground-muted; }
    .run-body { height: 1fr; }
    #run-results { height: 1fr; min-height: 4; margin: 1 2 1 2; background: $surface; border: round $accent 40%; }
    """

    theme_loaded = False
    task: str | None = None         # the long task running ("collect", "match"): one at a time in the app
    task_done = 0                   # its progress, for the task bar of every tab
    task_total = 0

    def __init__(self):
        super().__init__()
        self.selection: set[int] = set()        # offers ticked for the Generate tab (ids), in memory only
        self.working: dict[int, str] = {}       # offers an action runs on -> the column being computed
        self.told_local: set[str] = set()       # why the local model answers, already notified in this task
        self.setup: dict | None = None          # checks.Check by name (Chromium, Ollama...), None until checked
        self.previous_visit = start_visit()     # this visit kept; the start of the previous one (view New of Offers)

    def on_mount(self) -> None:
        if problem := ui_problem():             # said once; the defaults are used, a change writes it again
            self.notify(f"{config.UI_SETTINGS_PATH.name} {problem}: default display and sources used; "
                        "the next change writes it again.", severity="warning", timeout=10, markup=False)
        self.theme = saved_theme(set(self.available_themes))
        if not self.theme_renders():
            self.theme = config.UI_THEME_DEFAULT
        self.theme_loaded = True
        self.run_worker(self.check_setup, thread=True, group="setup")
        self.set_interval(1, self.tell_local)

    def check_setup(self) -> None:
        """What the steps need outside Python (checks.py: Chromium, Ollama and its models, Typst, keys),
        checked once in a thread at startup (about a second); until then nothing is greyed for it."""
        found = checks.run(checks.all_names())
        self.call_from_thread(self.setup_checked, found)

    def setup_checked(self, found: dict) -> None:
        self.setup = found
        if hasattr(self.screen, "task_changed"):
            self.screen.task_changed()          # its keys and reasons, and Home its setup line

    def gemini_checked(self, found: dict) -> None:
        """The Gemini key tested again (start of a collection): Home and the badge follow."""
        self.setup = {**(self.setup or {}), **found}

    def tell_local(self) -> None:
        """One notification per task and cause when the local model starts to answer in place of Gemini."""
        local = quota.local_now()
        if local and local[1] not in self.told_local:
            self.told_local.add(local[1])
            self.notify(f"{local[1]}: the local model {local[0]} answers instead, slower.", severity="warning",
                        timeout=10, markup=False)

    def set_task(self, task: str | None, total: int = 0) -> None:
        """A long task starts (its kind and number of items) or ends (None): the tab shown updates its
        greyed keys and its reason at once; the others when they are shown again. The Gemini model
        "used now" is forgotten: the badge shows the next request of the task, or the chain. At a start, the
        Gemini models skipped in the task before are tried again."""
        self.task, self.task_done, self.task_total = task, 0, total
        self.tell_local()                       # a task shorter than the interval says it too
        quota.forget_current()
        if task:
            llm.new_task()
            self.told_local.clear()
        if hasattr(self.screen, "task_changed"):
            self.screen.task_changed()

    def get_system_commands(self, screen):
        """The command palette (Settings): Textual's commands (theme...), the Gemini quotas, and the files
        edited by hand, opened in the user's editor."""
        yield from super().get_system_commands(screen)
        yield SystemCommand("Gemini quotas", "Requests of today per Gemini model, and when the quotas reset",
                            self.show_quotas)
        for file in files_to_edit():
            yield SystemCommand(f"{file.name} ({file.path.name})", f"{file.help}; opens in your editor ($EDITOR, else nano)",
                                partial(self.edit_file, file.path, file.help))

    def edit_file(self, path: Path, help_text: str) -> None:
        edit_file(self, path, help_text)

    def show_quotas(self) -> None:
        self.push_screen(QuotasScreen())

    def get_key_display(self, binding: Binding) -> str:
        """Every key of every footer (greyed ones included) as format.key_label writes it: "[x]", "[ESC]",
        "[CTRL+P]" (the palette key at the right too), never Textual's "^p" or "⏎"."""
        return key_label(binding.key)

    def action_keys(self) -> None:
        """?: show or hide the panel of the keys of the screen (Textual's help panel, at the right)."""
        if self.screen.query("HelpPanel"):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    def action_close(self) -> None:
        """Esc: close a screen opened on top of a tab, never the tab itself."""
        if len(self.screen_stack) > 1:
            self.pop_screen()

    def theme_renders(self) -> bool:
        """Whether the rich text of the screens can be drawn with the active theme (a saved theme that
        cannot is replaced by the default one at launch, instead of failing at every launch)."""
        try:
            sample = HomeNumbers(total=1, kept=1, shown=1, rejected=0, matched=1,
                                 best=OfferRow(id=1, title="t", company="c", source="s", score=1, fetched="",
                                               match=80.0, blocking=["b"]))
            for text in (home_text(self, sample), match_cell(self, 80.0, []), match_cell(self, 55.0, []),
                         match_cell(self, 60.0, ["b"]), match_cell(self, None, [])):
                for style in (text.style, *(span.style for span in text.spans)):
                    if isinstance(style, str) and style:
                        self.console.get_style(style)       # strict: rich would replace it silently
        except Exception:                       # any rendering error: the default theme is used
            return False
        return True

    def watch_theme(self, name: str) -> None:
        """Keep a theme chosen in the app; never the startup default before the saved one is loaded."""
        if self.theme_loaded:
            save_theme(name)


def main() -> None:
    JobWatchApp().run()
