"""The detail of an offer, opened with Enter from the Offers tab (on top of it: Esc goes back): the
offer in full, its link (one line, cut with "…", clickable to the whole URL; l opens it in the browser),
its score with the criteria that counted and their quotes, its match with each requirement, its
verdict and its proof in the profile (personal data, shown locally only), and the text of the ad.
Actions (score, match, CV, letter) come with the next lot."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Static

from job_watch.tui.ad_text import clean_ad
from job_watch.tui.data import Detail, docs_words, mark_seen, offer_detail, toggle_dismissed
from job_watch.tui.format import when
from job_watch.tui.table import link_text, match_cell, tone
from job_watch.tui.tabs import TabScreen

VERDICT_TONES = {"covered": "success", "partial": "warning", "missing": "error", "unknown": "foreground-muted"}


class DetailScreen(TabScreen):
    TAB = "offers"
    BINDINGS = [Binding("escape", "app.close", "Back"), Binding("l", "open_link", "Open link"),
                Binding("x", "dismiss", "Dismiss/restore")]

    def __init__(self, offer_id: int):
        super().__init__()
        self.offer_id = offer_id
        self.detail: Detail | None = None

    def body(self) -> ComposeResult:
        with VerticalScroll(id="detail-body"):
            yield Static(id="detail-head")
            yield Static(id="detail-link", classes="link-line")
            yield Static(id="detail-scores", classes="detail-section")
            yield Static(id="detail-requirements", classes="detail-section")
            yield Static(id="detail-ad", classes="detail-section")

    def on_mount(self) -> None:
        mark_seen(self.offer_id)                    # opened: no longer new (a dismissed offer stays dismissed)
        self.draw()
        self.query_one("#detail-body").focus()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw())

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "open_link":
            return True if self.detail and self.detail.preview.link else None
        return True

    def action_dismiss(self) -> None:
        status = toggle_dismissed(self.offer_id)
        self.notify("Dismissed: hidden from the active offers." if status == "dismissed" else "Restored.", timeout=3)
        self.draw()

    def action_open_link(self) -> None:
        if self.detail and self.detail.preview.link:
            self.app.open_url(self.detail.preview.link)

    def draw(self) -> None:
        self.detail = offer_detail(self.offer_id)
        muted = tone(self.app, "foreground-muted", "dim")
        if self.detail is None:
            self.query_one("#detail-head", Static).update(Text("This offer is no longer stored.", style=muted))
            return
        offer = self.detail.preview
        head = Text(offer.title + "\n", style="bold")
        head.append(" · ".join(p for p in (offer.company, offer.location, offer.source) if p), style=muted)
        head.append(f"\nFirst seen {when(offer.fetched)}", style=muted)
        words, color = {"dismissed": ("Dismissed (x to restore)", "warning")}.get(offer.status, ("", None))
        if words:
            head.append(f"\n{words}", style=tone(self.app, color))
        generated = offer.generated
        head.append(f"\n{docs_words(generated)}", style=tone(self.app, "success") if generated.folder else muted)
        if generated.folder:
            head.append(f": {generated.folder}", style=muted)
        self.query_one("#detail-head", Static).update(head)
        self.query_one("#detail-link", Static).update(link_text(offer.link, self.app))
        self.query_one("#detail-scores", Static).update(self.scores_text())
        self.query_one("#detail-requirements", Static).update(self.requirements_text())
        self.query_one("#detail-ad", Static).update(self.ad_text())
        self.refresh_bindings()

    def ad_text(self) -> Text:
        """The ad cleaned for display (ad_text.clean_ad: the stored text is unchanged), plain text, its
        headings in bold."""
        text = Text("The ad\n", style="bold")
        lines = clean_ad(self.detail.description)
        if not lines:
            text.append("No ad text stored.", style=tone(self.app, "foreground-muted", "dim"))
            return text
        for index, line in enumerate(lines):
            text.append(line.text, style="bold" if line.heading else "")
            if index < len(lines) - 1:
                text.append("\n")
        return text

    def scores_text(self) -> Text:
        detail, muted = self.detail, tone(self.app, "foreground-muted", "dim")
        offer = detail.preview
        text = Text("Score ", style="bold")
        text.append(f"{offer.score if offer.score is not None else '-'}", style="bold")
        text.append(f"  ({'rejected' if detail.status == 'rejected' else 'kept'})\n", style=muted)
        for reason in detail.reasons:
            text.append(f"  {reason}\n", style=tone(self.app, "error") if reason.startswith("rejected:") else "")
        text.append("Match ", style="bold")
        text.append_text(match_cell(self.app, offer.match, offer.blocking))
        for gap in offer.blocking:
            text.append(f"\n  ! {gap}", style=tone(self.app, "error"))
        return text

    def requirements_text(self) -> Text:
        detail, muted = self.detail, tone(self.app, "foreground-muted", "dim")
        text = Text("Requirements\n", style="bold")
        if not detail.requirements:
            text.append(f"{detail.preview.why_no_details or 'none'} (Match tab)", style=muted)
            return text
        for line in detail.requirements:
            text.append(f"{line.kind:<5} ", style=muted)
            text.append(f"{line.verdict:<8} ", style=tone(self.app, VERDICT_TONES.get(line.verdict, "")) or "")
            text.append(line.label)
            if line.proof:
                text.append(f"  — {line.proof}", style=muted)
            text.append("\n")
            if line.reason:
                text.append(f"               {line.reason}\n", style=muted)
        text.rstrip()
        return text
