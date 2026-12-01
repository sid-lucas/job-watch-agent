"""The tabs of the terminal app, always shown at the top, and the screen at the root of each tab."""
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.events import Click
from textual.screen import Screen
from textual.widgets import Footer, Header, Static

# The tabs, always shown at the top: (mode, label); the key of each one is its number
TABS = (("home", "Home"), ("watch", "Watch"), ("offers", "Offers"), ("generate", "Generate"), ("settings", "Settings"))


class TabLabel(Static):
    """One tab of the bar; a click is the same as its number key."""

    def __init__(self, text: str, mode: str, active: bool):
        super().__init__(text, id=f"tab-{mode}", classes="tab -active" if active else "tab", markup=False)
        self.mode = mode

    def on_click(self, event: Click) -> None:
        event.stop()
        if self.mode != self.app.current_mode:
            self.app.switch_mode(self.mode)


class TabBar(Horizontal):
    """The tabs of the app. Each tab screen has its own bar, its tab marked active when it is built (a
    CSS class, no animation): the marked tab is always the screen shown. Never takes the focus."""

    def __init__(self, active: str):
        super().__init__()
        self.active = active

    def compose(self) -> ComposeResult:
        for number, (mode, label) in enumerate(TABS, 1):
            yield TabLabel(f"{number} {label}", mode, mode == self.active)


class TabScreen(Screen):
    """A screen at the root of a tab: header, tab bar, its body, footer."""
    TAB = ""

    def compose(self) -> ComposeResult:
        yield Header()
        yield TabBar(self.TAB)
        yield from self.body()
        yield Footer()

    def body(self) -> ComposeResult:
        yield from ()
