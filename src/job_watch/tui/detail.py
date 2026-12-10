"""The detail of an offer, opened with Enter from the Offers or the Match tab (on top of it: Esc goes back): the
offer in full, its link (one line, cut with "…", clickable to the whole URL; l opens it in the browser),
its score with the criteria that counted and their quotes, its match with each requirement, its
verdict and its proof in the profile (personal data, shown locally only), and the text of the ad.
Actions, in the order of their steps: score (the criteria, for an offer not scored) -> match -> CV,
letter or both; an action whose step before is missing stays shown, greyed, with the reason ("Score
first", "Match first"), and a key pressed anyway says it. One long task at a time in the app: an action
runs in a worker thread as the task of the app (task bar), with its result shown here at its end; x
cancels it at the next safe point (stopping.py): the step in progress is not written, the steps finished
before are kept (an ad text read again stays when its match is cancelled)."""
import subprocess
import threading

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.events import Key
from textual.widgets import Static

from job_watch import checks, report, stopping

from job_watch.tui.ad_clean import clean_ad, plain_line
from job_watch.tui.data import (Detail, Steps, check_offer_link, docs_words, fetch_ad_text, generate_documents,
                                few_requirements, few_words, local_words, mark_seen, no_ad_words, match_offer, offer_detail,
                                offer_status, offer_steps, part_lines, read_ad_again, score_offer, toggle_hidden, why_lines)
from job_watch.tui.format import key_label, when
from job_watch.tui.table import SPINNER, SPINNER_SECONDS, link_text, match_cell, tone

# How a status is said in the head of the detail and in the preview of Offers: (words, theme color or None)
STATUS_WORDS = {"new": ("New: not opened yet", "accent"), "seen": ("Seen", None),
                "dismissed": ("Hidden ([h] Hide/restore)", "warning"), "closed": ("Closed: no longer online", "warning")}


def status_text(app, status: str, check_note: str = "") -> Text:
    """The status of an offer in words, in its color; a closed offer with why ("HTTP 404": the note of the
    last check of its link)."""
    words, color = STATUS_WORDS.get(status, (status, None))
    if status == "closed" and check_note:
        words += f" ({check_note.removeprefix('closed: ')})"
    return Text(words, style=tone(app, color) if color else tone(app, "foreground-muted", "dim"))
from job_watch.tui.tabs import TabScreen, blocked_reason

def open_folder(folder: str) -> None:
    """A folder in the file manager of the desktop (xdg-open), detached: nothing printed under the app."""
    subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


# The actions of the detail: (action, key, label)
ACTIONS = (("ad", "a", "Fetch ad text"), ("score", "s", "Score"), ("match", "m", "Match"), ("cv", "v", "CV"), ("letter", "t", "Letter"),
           ("both", "b", "CV and letter"), ("link", "c", "Check link"))
# v, t and b in the footer: one entry, "[v][t][b] CV, letter, both" (as in the Generate tab)
DOCS = Binding.Group("CV, letter, both")

VERDICT_TONES = {"covered": "success", "partial": "warning", "missing": "error", "unknown": "foreground-muted"}


class DetailScreen(TabScreen):
    TAB = "offers"
    # In the footer: its actions, in the order of their steps, then the offer, then back
    BINDINGS = [*(Binding(key, f"act('{action}')", label, group=DOCS if action in ("cv", "letter", "both") else None)
                  for action, key, label in ACTIONS),
                Binding("x", "cancel", "Cancel"), Binding("l", "open_link", "Open link"),
                Binding("h", "hide", "Hide/restore"), Binding("d", "open_folder", "Docs folder"),
                Binding("escape", "app.close", "Back")]

    def __init__(self, offer_id: int, tab: str = "offers"):
        super().__init__()
        self.TAB = tab                              # the tab it was opened from, marked in the tab bar
        self.offer_id = offer_id
        self.detail: Detail | None = None
        self.steps: Steps | None = None
        self.running = ""                           # the action running from this screen
        self.cancel = threading.Event()             # x: stop it now
        self.stage, self.tick = "", 0

    def body(self) -> ComposeResult:
        with VerticalScroll(id="detail-body"):
            yield Static(id="detail-head")
            yield Static(id="detail-link", classes="link-line")
            yield Static(id="detail-actions", classes="detail-section")
            yield Static(id="detail-progress")
            yield Static(id="detail-scores", classes="detail-section")
            yield Static(id="detail-requirements", classes="detail-section")
            yield Static(id="detail-ad", classes="detail-section")

    def on_mount(self) -> None:
        self.opened_new = offer_status(self.offer_id) == "new"     # said in the head, though opened now
        mark_seen(self.offer_id)                    # opened: no longer new (a hidden offer stays hidden)
        self.set_interval(SPINNER_SECONDS, self.spin)
        self.draw()
        self.query_one("#detail-body").focus()
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.draw())

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "open_link":
            return True if self.detail and self.detail.preview.link else None
        if action == "open_folder":
            return True if self.detail and self.detail.preview.generated.folder else None
        if action == "act":
            return None if self.reason(parameters[0]) else True
        if action == "cancel":                      # shown only while an action of this screen runs
            return bool(self.running) and not self.cancel.is_set()
        return True

    def reason(self, action: str) -> str:
        """Why an action cannot run now ("" when it can): a task running, its step before missing, or what
        it needs outside Python (checks.py)."""
        return self.step_reason(action) or self.setup_reason(action)

    def setup_reason(self, action: str) -> str:
        options = {"ad": ("fetch_ad", {}), "match": ("match", {}), "cv": ("generate", {"what": "cv"}),
                   "letter": ("generate", {"what": "letter"}), "both": ("generate", {"what": "both"})}
        if action not in options:
            return ""
        step, extra = options[action]
        return checks.reason(step, self.app.setup, short=True, **extra)

    def step_reason(self, action: str) -> str:
        if self.app.task:
            return "Running…" if self.running else blocked_reason(self.app.task)
        steps = self.steps
        if steps is None:
            return "This offer is no longer stored"
        if action == "link":
            return "" if self.detail and self.detail.preview.link else "No link"
        if action == "ad":
            if self.detail is None or (self.detail.preview.has_ad and not self.thin()):
                return "Already stored"
            return "" if self.detail.preview.link else "No link"
        if action == "score":
            return "Already scored" if steps.scored else ""
        if steps.rejected:                          # match, CV, letter: never for an offer rejected
            return "Rejected by the criteria"
        if action == "match":
            if not steps.scored:
                return "Score first"
            if steps.matched:
                return "Already matched"
            if self.detail is not None and not self.detail.preview.has_ad:
                return "No ad text"                 # the requirements are read in the ad: nothing to match
            return ""
        return "" if steps.matched else "Match first"

    def thin(self) -> bool:
        """Matched on too few must requirements: a can read its page again."""
        offer = self.detail.preview if self.detail else None
        return bool(offer and offer.match is not None and few_requirements(offer.musts))

    def task_changed(self) -> None:
        super().task_changed()
        if self.detail is not None:
            self.query_one("#detail-actions", Static).update(self.actions_text())

    def on_key(self, event: Key) -> None:
        """A greyed action key pressed anyway: a short notification says why."""
        for action, key, _label in ACTIONS:
            if event.key == key and self.reason(action):
                event.stop()
                self.notify(self.reason(action), severity="warning", timeout=4, markup=False)

    def action_act(self, action: str) -> None:
        if self.reason(action):
            return
        task = {"score": "score-offer", "match": "match-offer", "link": "check-offer", "ad": "fetch-ad"}.get(
            action, "generate")
        self.running = action
        self.stage = {"score": "Scoring", "match": "Matching", "link": "Checking the link",
                      "ad": "Opening its page"}.get(action, "Generating") + "…"
        if action != "link":                        # its row in Offers turns (a link check is short)
            self.app.working[self.offer_id] = {"score": "Score", "match": "Match", "ad": "Score"}.get(action, "Docs")
        self.cancel.clear()
        self.app.set_task(task, 1)
        self.query_one("#detail-progress", Static).update("")
        self.run_worker(lambda: self.act_worker(action), thread=True, exclusive=True, group="detail")

    def act_worker(self, action: str) -> None:
        """The action, in a worker thread; its lines go to the progress line, never to the terminal."""
        call = self.app.call_from_thread

        def log(line: str) -> None:
            call(setattr, self, "stage", line.strip()[:100])
        try:
            with report.echo_to(log), stopping.watch(self.cancel):
                if action == "score":
                    problem = score_offer(self.offer_id, log=log)
                    result = ("✓ Scored." if not problem else f"Not scored: {problem}.", not problem)
                elif action == "match":
                    problem = match_offer(self.offer_id, log=log)
                    result = ("✓ Matched." if not problem else f"Not matched: {problem}.", not problem)
                elif action == "ad" and self.detail.preview.has_ad:
                    result = self.again_message(*read_ad_again(self.offer_id, log=log))
                elif action == "ad":
                    result = self.fetch_message(fetch_ad_text(self.offer_id, log=log))
                elif action == "link":
                    check = check_offer_link(self.offer_id)
                    result = ({"ok": f"✓ Link working ({check.note}).", "closed": f"Closed: {check.note}.",
                               "unknown": f"Unknown: {check.note} (nothing changed)."}[check.result],
                              check.result == "ok") if check else ("This offer is no longer stored.", False)
                else:
                    done = generate_documents(self.offer_id, action, log=log)
                    result = self.generation_message(action, done)
        except stopping.Cancelled:
            result = ("Cancelled: the step in progress was not written (the steps finished before are kept).", False)
        except (Exception, SystemExit) as error:            # SystemExit: a cloud model in a local chain...
            result = (f"Stopped: {type(error).__name__}: {error}", False)
        call(self.act_done, *result)

    def action_cancel(self) -> None:
        """c: the action running stops at the next safe point (a cloud call or a page already running ends
        first, about 30 s at most)."""
        if self.running:
            self.cancel.set()
            self.stage = "Cancelling…"
            self.refresh_bindings()

    @staticmethod
    def fetch_message(done) -> tuple[str, bool]:
        if done is None:
            return "This offer is no longer stored.", False
        if done.result == "fetched":
            verdict = f"score {done.score}" if done.status == "new" else "now rejected by the criteria"
            note = f" ({done.note})" if done.note else ""
            return f"✓ Ad text fetched, criteria asked on it: {verdict}{note}.", True
        return f"Not fetched: {done.note}.", False

    @staticmethod
    def again_message(done, problem: str) -> tuple[str, bool]:
        if done is None:
            return "This offer is no longer stored.", False
        if done.result == "unchanged":
            return f"Page read again: {done.note}.", False
        if done.result != "fetched":
            return f"Not read: {done.note}.", False
        if done.status != "new":
            return "✓ Ad text read again: now rejected by the criteria.", True
        if problem:
            return f"Ad text read again (score {done.score}), not matched: {problem}.", False
        return f"✓ Ad text read again, criteria asked on it (score {done.score}), matched again.", True

    @staticmethod
    def generation_message(action: str, done) -> tuple[str, bool]:
        if done.failure:
            return f"Nothing written: {done.failure}", False
        what = {"cv": "CV", "letter": "Letter", "both": "CV and letter"}[action]
        failures = [f for f in (f"CV: {done.cv_failure}" if done.cv_failure else "",
                                f"letter: {done.letter_failure}" if done.letter_failure else "") if f]
        if failures:
            return f"Failed: {'; '.join(failures)}", False
        holes = f" · {done.holes} text(s) to write by hand (in red in the PDF)" if done.holes else ""
        return f"✓ {what} written{holes}", True

    def act_done(self, message: str, ok: bool) -> None:
        self.running = ""
        self.app.working.pop(self.offer_id, None)       # before the task ends: the rows are read again then
        self.app.set_task(None)
        self.draw()
        self.query_one("#detail-progress", Static).update(
            Text(message, style=tone(self.app, "success" if ok else "warning")))

    def spin(self) -> None:
        if self.running:
            self.tick += 1
            text = Text(SPINNER[self.tick % len(SPINNER)], style=tone(self.app, "accent"))
            self.query_one("#detail-progress", Static).update(text + Text(f" {self.stage}", no_wrap=True,
                                                                             overflow="ellipsis"))

    def actions_text(self) -> Text:
        """Each action with its key: available in the accent color, else greyed with its reason."""
        muted, accent = tone(self.app, "foreground-muted", "dim"), f"bold {tone(self.app, 'accent')}"
        text = Text("Actions ", style="bold")
        for action, key, label in ACTIONS:
            why = self.reason(action)
            text.append("  ")
            text.append(key_label(key), style=muted if why else accent)
            label = "Read ad again" if action == "ad" and self.thin() else label
            text.append(f" {label}", style=muted if why else "")
            if why and not self.app.task:
                text.append(f" ({why})", style=muted)
        return text

    def action_hide(self) -> None:
        status = toggle_hidden(self.offer_id)
        self.opened_new = False                     # restored: seen, no longer new
        self.notify("Hidden ([f] Display in Offers shows the hidden offers)." if status == "dismissed" else "Restored.", timeout=3,
                    markup=False)
        self.draw()

    def action_open_folder(self) -> None:
        """o: the folder of its CV and letter in the file manager."""
        if self.detail and self.detail.preview.generated.folder:
            open_folder(self.detail.preview.generated.folder)

    def action_open_link(self) -> None:
        if self.detail and self.detail.preview.link:
            self.app.open_url(self.detail.preview.link)

    def draw(self) -> None:
        self.detail = offer_detail(self.offer_id)
        self.steps = offer_steps(self.offer_id)
        muted = tone(self.app, "foreground-muted", "dim")
        if self.detail is None:
            self.query_one("#detail-head", Static).update(Text("This offer is no longer stored.", style=muted))
            return
        offer = self.detail.preview
        head = Text(offer.title + "\n", style="bold")
        head.append(" · ".join(p for p in (offer.company, offer.location, offer.source) if p), style=muted)
        head.append(f"\nFirst seen {when(offer.fetched)}", style=muted)
        head.append("\n")
        head.append_text(status_text(self.app, "new" if self.opened_new and offer.status == "seen" else offer.status,
                                     offer.check_note))
        generated = offer.generated
        head.append(f"\n{docs_words(generated)}", style=tone(self.app, "success") if generated.folder else muted)
        if generated.folder:
            head.append(f": {generated.short} ([d] to open)", style=muted)
        self.query_one("#detail-head", Static).update(head)
        self.query_one("#detail-link", Static).update(link_text(offer.link, self.app))
        self.query_one("#detail-actions", Static).update(self.actions_text())
        self.query_one("#detail-scores", Static).update(self.scores_text())
        self.query_one("#detail-requirements", Static).update(self.requirements_text())
        self.query_one("#detail-ad", Static).update(self.ad_text())
        self.refresh_bindings()

    def ad_text(self) -> Text:
        """The ad cleaned for display (ad_clean.clean_ad: the stored text is unchanged), plain text, its
        headings in bold."""
        text = Text("The ad\n", style="bold")
        lines = clean_ad(self.detail.description)
        if not lines:
            fetch = " · [a] Fetch ad text" if self.detail.preview.link else ""   # without a link: nothing to open
            text.append(no_ad_words(self.detail.preview) + fetch, style=tone(self.app, "warning"))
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
        if offer.local:
            text.append(f"  {local_words(offer.local)}\n", style=tone(self.app, "warning"))
        for reason in detail.reasons:
            text.append(f"  {reason}\n", style=tone(self.app, "error") if reason.startswith("rejected:") else "")
        text.append("Match ", style="bold")
        text.append_text(match_cell(self.app, offer.match, offer.blocking, offer.musts, offer.excluded,
                                           offer.parts.get("capped")))
        for line in why_lines(offer):               # why, in plain words, before the parts in detail
            text.append(f"\n  {line}")
        for line in part_lines(offer):
            text.append(f"\n  {line}", style=muted)
        for reason in offer.excluded:
            text.append(f"\n  ✗ {reason}", style=tone(self.app, "error"))
        for gap in offer.blocking:
            text.append(f"\n  ! {gap}", style=tone(self.app, "warning"))
        if self.thin():
            text.append(f"\n  {few_words(offer.musts)} · [a] Read ad again", style=tone(self.app, "warning"))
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
            if line.proof:                          # a line of the profile: its Markdown left out (display only)
                text.append(f"  — {plain_line(line.proof)}", style=muted)
            text.append("\n")
            if line.reason:
                text.append(f"               {plain_line(line.reason)}\n", style=muted)
        text.rstrip()
        return text
