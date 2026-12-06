"""The Collect tab: the collection of job-watch collect (RSS feeds, career sites), the sources and the
companies ticked here (in memory only); one row per feed and company; stopped after the current company
on request (s), or at once (s again: the company in progress dropped, read again on the next run); what
was collected before is still saved. A company whose list was read completely less than
config.COLLECT_SKIP_HOURS ago is skipped (said on the lines of the run); e collects reading every list again. Written to the run journal (public run information),
which is closed at its end. Stopped too when only the local model is left; l then goes on with it. Also: Add a company (a), Check all links (k).
"""
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Checkbox, Static

from job_watch import checks, config, llm, report
from job_watch.offers.career_sites import registry_companies
from job_watch.offers.graph import STOPPED_NOW, build_graph, planned_steps
from job_watch.registry.store import load_registry
from job_watch.tui.add_company import AddCompanyScreen
from job_watch.tui.companies import CompaniesScreen
from job_watch.tui.data import check_all_links, links_to_check
from job_watch.tui.run_base import TIME_WIDTH, RunScreen, duration
from job_watch.tui.table import Column, OfferTable, spinner_cell, tone


COLLECT_COLUMNS = [Column("State"), Column("Source", config.TUI_COMPANY_WIDTH), Column("Time", width=TIME_WIDTH),
                   Column("Note", config.TUI_SOURCE_NOTE_WIDTH)]
# Steps of a collection after the sources: no row in the table, said on the progress line
AFTER_SOURCES = {"triage": "Triaging new RSS offers…", "score": "Scoring new offers…", "save": "Saving…",
                 "redo": "Judging local results again…", "links": "Checking offer links…", "ads": "Fetching missing ad texts…"}


def where_offers_go(counts: dict, stored: tuple[int, int] | None = None) -> str:
    """Where the offers of a source (or of the whole collection) went, in the same words everywhere:
    "13 listed, 11 filtered out (domain), 2 new stored: 1 scored, 1 rejected (0 already known)".
    filtered out: set aside at the listing, never stored; stored: (scored, rejected), the new offers
    stored with their verdict (scored: kept with a score), None before the save ("new to score")."""
    parts = [f"{counts['listed']} listed"]
    filtered = {reason: n for reason, n in counts["filtered"].items() if n}
    if filtered:
        why = next(iter(filtered)) if len(filtered) == 1 else ", ".join(f"{n} {r}" for r, n in filtered.items())
        parts.append(f"{sum(filtered.values())} filtered out ({why})")
    if counts["deferred"]:
        parts.append(f"{counts['deferred']} deferred to the next run")
    if stored is None:
        parts.append(f"{counts['to_store']} new to score")
    else:
        parts.append(f"{sum(stored)} new stored: {stored[0]} scored, {stored[1]} rejected")
    return ", ".join(parts) + f" ({counts['known']} already known)"


def stored_from(key: str, result: dict) -> tuple[int, int]:
    """(scored, rejected) of the new offers stored from one source ("rss:<feed>", "site:<company>")."""
    new_keys = set(map(tuple, result.get("new_offers", [])))
    kind, _, name = key.partition(":")
    mine = [o for o in result.get("offers", []) if (o["company"], o["key"]) in new_keys
            and (o.get("source") == name if kind == "rss" else
                 o.get("source") == "career_site" and o["company"] == name)]
    scored = sum(o.get("status") == "new" for o in mine)
    return scored, len(mine) - scored


def after_save(counts: dict, stored: tuple[int, int]) -> dict:
    """The counts of a source once saved: what was to store and is not (criteria deferred, or a
    duplicate of another source) counts as deferred."""
    return counts | {"deferred": counts["deferred"] + max(0, counts["to_store"] - sum(stored))}


def total_counts(all_counts: list[dict]) -> dict:
    total = {"listed": 0, "known": 0, "filtered": {}, "deferred": 0, "to_store": 0}
    for counts in all_counts:
        for name in ("listed", "known", "deferred", "to_store"):
            total[name] += counts[name]
        for reason, n in counts["filtered"].items():
            total["filtered"][reason] = total["filtered"].get(reason, 0) + n
    return total


class CollectScreen(RunScreen):
    TAB, KIND, COLUMNS, STOP_AFTER = "collect", "collect", COLLECT_COLUMNS, "company"
    START_ACTIONS = ("collect", "collect_all")
    SETTING_ACTIONS = ("rss", "sites", "companies", "add", "links")
    BINDINGS = [Binding("c", "collect", "Collect"), Binding("e", "collect_all", "Collect, read every list again"),
                Binding("r", "rss", "RSS"),
                Binding("w", "sites", "Career sites"), Binding("o", "companies", "Companies"),
                Binding("a", "add", "Add a company"), Binding("k", "links", "Check all links"),
                Binding("l", "local", "Continue locally"), Binding("s", "stop", "Stop after this one"),
                Binding("s", "stop_now", "Stop now")]

    def __init__(self):
        super().__init__()
        self.unticked: set[str] = set()         # companies left out of the next collection (in memory)
        self.steps: dict[str, dict] = {}        # each step by key: label, status, note, start, seconds
        self.finished_steps: list[str] = []     # finished keys, in order
        # What is left of a collection stopped without Gemini: (sources, companies), for l
        self.left: tuple[list[str], list[str]] | None = None

    def reset(self) -> None:
        self.current, self.steps, self.finished_steps, self.left = None, {}, [], None
        self.query_one("#run-summary", Static).update("")
        if self.app.task != "links":
            self.query_one("#run-results", OfferTable).full_widths = False

    def settings(self) -> ComposeResult:
        """One compact line: "Sources: [x] RSS [r]  [x] Career sites [w]: 1 of 39 companies [o]" (labels as
        Text: "[r]" would be read as markup)."""
        with Horizontal(id="sources"):
            yield Static("Sources:", classes="sources-label")
            yield Checkbox(Text("RSS [r]"), True, id="source-rss", compact=True)
            yield Checkbox(Text("Career sites [w]:"), True, id="source-sites", compact=True)
            yield Static(id="companies-count")

    def all_companies(self) -> list[str]:
        """The companies of the registry that can be collected, in registry order."""
        return [company for company, _url in registry_companies(load_registry())]

    def ticked_companies(self) -> list[str]:
        return [company for company in self.all_companies() if company not in self.unticked]

    def ticked_sources(self) -> list[str]:
        """The sources of the next collection: career sites only with at least one company ticked."""
        sources = ["rss"] if self.query_one("#source-rss", Checkbox).value else []
        if self.query_one("#source-sites", Checkbox).value and self.ticked_companies():
            sources.append("career_sites")
        return sources

    def setup_reason(self) -> str:
        """Career sites ticked without Chromium: the collection waits (RSS alone needs nothing)."""
        if not self.query_one("#source-sites", Checkbox).value:
            return ""
        missing = checks.reason("collect", self.app.setup, career_sites=True)
        return f"{missing} (or untick Career sites)" if missing else ""

    def add_reason(self) -> str:
        """Add a company needs the Serper key and Chromium ("" during a task: greyed for that already)."""
        return "" if self.app.task else checks.reason("add_company", self.app.setup)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "add" and self.add_reason():
            return None
        if action == "local":                   # in the footer only after a collection stopped without Gemini
            return self.left is not None and not self.app.task
        return super().check_action(action, parameters)

    def key_reason(self, key: str) -> str:
        return self.add_reason() if key == "a" else super().key_reason(key)

    def nothing_to_do(self) -> str:
        rss, sites = (self.query_one(f"#source-{name}", Checkbox).value for name in ("rss", "sites"))
        if not rss and not sites:
            return "Nothing to collect: tick RSS or Career sites."
        if not rss and not self.ticked_companies():
            return "Nothing to collect: no company ticked (o to choose them)."
        return ""

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.show_what()
        self.task_changed()

    def action_rss(self) -> None:
        checkbox = self.query_one("#source-rss", Checkbox)
        checkbox.value = not checkbox.value

    def action_sites(self) -> None:
        checkbox = self.query_one("#source-sites", Checkbox)
        checkbox.value = not checkbox.value

    def action_companies(self) -> None:
        registry = load_registry()
        companies = [(name, registry[name].get("aliases") or []) for name in self.all_companies()]
        self.app.push_screen(CompaniesScreen(companies, set(self.unticked)), self.companies_chosen)

    def action_add(self) -> None:
        self.app.push_screen(AddCompanyScreen(), self.company_added)

    def company_added(self, company: str | None) -> None:
        """The form closed after "Collect its offers now? y": that company alone, career sites only (the
        ticks of the tab are not changed); the new company is ticked like the others."""
        self.show_what()
        if company and not self.app.task:
            self.start(planned_steps(["career_sites"], [company]), f"Collecting from {company}...",
                       lambda: self.worker(["career_sites"], [company]))

    def companies_chosen(self, unticked: set[str] | None) -> None:
        if unticked is not None:
            self.unticked = unticked
        self.show_what()
        self.task_changed()

    def task_changed(self) -> None:
        super().task_changed()
        for checkbox in self.query(Checkbox):                # no change of the sources during a task
            checkbox.disabled = bool(self.app.task)

    def action_collect(self, read_all: bool = False) -> None:
        """c: the lists read completely less than config.COLLECT_SKIP_HOURS ago are skipped; e (read_all): not."""
        if self.app.task or self.reason():
            return
        sources, ticked = self.ticked_sources(), self.ticked_companies()
        companies = ticked if len(ticked) < len(self.all_companies()) else None    # None: every company
        label = " and ".join({"rss": "RSS", "career_sites": f"{len(ticked)} career sites"}[s] for s in sources)
        self.start(planned_steps(sources, companies, read_all),
                   f"Collecting from {label}" + (", every list read again" if read_all else "") + "...",
                   lambda: self.worker(sources, companies, read_all=read_all))

    def action_collect_all(self) -> None:
        self.action_collect(read_all=True)

    def action_local(self) -> None:
        """l: what is left of the collection stopped without Gemini, with the local model."""
        if self.app.task or self.left is None:
            return
        sources, companies = self.left
        self.start(planned_steps(sources, companies), "Collecting what is left with the local model (slow)...",
                   lambda: self.worker(sources, companies, local=True))

    def action_links(self) -> None:
        """k: check the link of every active offer (closed when its page is gone), the longest ago first."""
        if self.app.task:
            return
        offers = links_to_check()
        if not offers:
            self.notify("No active offer with a link to check.", timeout=4)
            return
        self.STOP_AFTER = "link"
        self.query_one("#run-results", OfferTable).full_widths = True     # rows added one by one
        self.start(len(offers), f"Checking {len(offers)} offer links...", self.links_worker, kind="links")

    def links_worker(self) -> None:
        call = self.app.call_from_thread
        try:
            checked, every = check_all_links(
                on_start=lambda index, offer: call(self.link_started, offer),
                on_done=lambda offer, check: call(self.link_done, offer, check),
                stop=self.stop_requested.is_set)
            call(self.links_finished, checked, every, "")
        except (Exception, SystemExit) as error:
            call(self.links_finished, 0, False, f"{type(error).__name__}: {error}")

    def link_started(self, offer: dict) -> None:
        """The link being checked in the first row, fixed at the top (its cells changed in place)."""
        key = str(offer["id"])
        self.steps[key] = {"label": offer["company"], "start": time.monotonic(), "seconds": 0.0,
                           "status": "running", "note": f"{offer['title'][:50]}: checking..."}
        self.current = key
        table = self.query_one("#run-results", OfferTable)
        if "current" in table.keys:
            table.update_row("current", self.step_cells(key))
        else:
            self.draw_results()                 # the first link: the table starts with its row

    def link_done(self, offer: dict, check) -> None:
        """A link checked: one row added at the end, in the order the checks end; the others never move."""
        key = str(offer["id"])
        step = self.steps[key]
        step.update(status=check.result, note=f"{offer['title'][:50]}: {check.note}",
                    seconds=time.monotonic() - step["start"])
        self.finished_steps.append(key)
        self.current = None
        self.advance()
        self.query_one("#run-results", OfferTable).append_row(key, self.step_cells(key))

    def links_finished(self, checked: int, every: bool, error: str) -> None:
        results = [self.steps[key]["status"] for key in self.finished_steps]
        counts = f"{checked} checked, {results.count('closed')} closed, {results.count('unknown')} unknown"
        self.STOP_AFTER = "company"
        if error:
            self.end(f"Stopped: {error}")
        elif not every and self.stopped_now():
            self.end("Stopped now: the link in progress was left unchecked, the others checked are kept.")
        elif not every:
            self.end("Stopped after the current link.")
        else:
            self.end("Done.")
        ended = "Done" if every and not error else "Stopped"
        self.query_one("#run-summary", Static).update(Text(f"{ended}: {counts}"))

    def worker(self, sources: list[str], companies: list[str] | None, local: bool = False,
               read_all: bool = False) -> None:
        """local: go on when only the local model is left; read_all: the lists read recently too."""
        call = self.app.call_from_thread
        report.open_log()
        report.note(f"run: terminal app, collect --sources {','.join(sources)}"
                    + (f" --companies {','.join(companies)}" if companies is not None else "")
                    + (" --continue-local" if local else "") + (" --all" if read_all else ""))
        state = {"offers": [], "sources": sources, "stop": self.stop_requested.is_set,
                 "on_step": lambda *event: call(self.step_event, *event)}
        if companies is not None:
            state["companies"] = companies
        if read_all:
            state["read_all"] = True
        before = llm.model_calls()
        try:
            found = checks.run(["gemini"])
            call(self.app.gemini_checked, found)
            checks.skip_gemini(found)
            if local:
                llm.allow_local()
            with report.echo_to(lambda line: call(self.add_line, line)), llm.paced():   # spaced Gemini requests
                result = build_graph().invoke(state)
            report.note(llm.calls_line(before))
            if result.get("stopped"):
                report.note(f"stopped: {result['stopped']}")
            call(self.finished, result, "", sources)
        except (Exception, SystemExit) as error:
            call(self.finished, None, f"{type(error).__name__}: {error}")
        finally:
            report.close_log()                  # never open while a match runs: its lines are personal

    def step_event(self, key: str, label: str, status: str, note: str, counts: dict | None = None) -> None:
        """A source (RSS feed, company) gets a row; the steps after the sources (triage, criteria, save)
        are said on the progress line only."""
        if key in AFTER_SOURCES:
            if status == "running":
                self.query_one("#run-now", Static).update(Text(AFTER_SOURCES[key]))
            elif key != "triage":                            # the planned steps (graph.planned_steps)
                self.advance()
            return
        step = self.steps.setdefault(key, {"label": label, "start": time.monotonic(), "seconds": 0.0})
        step.update(status=status, note=where_offers_go(counts) if counts else note, counts=counts)
        if status == "running":
            self.current = key
        else:
            step["seconds"] = time.monotonic() - step["start"]
            self.finished_steps.append(key)
            self.current = None
            self.advance()
        self.draw_results()

    def finished(self, result: dict | None, error: str, sources: list[str] = ()) -> None:
        """Each source row says where its offers went once saved, the summary under the table adds them
        up; the progress line says how the run ended."""
        summary = ""
        if result is not None:
            saved = []
            for key, step in self.steps.items():
                if step.get("counts"):
                    stored = stored_from(key, result)
                    step["counts"] = after_save(step["counts"], stored)
                    step["note"] = where_offers_go(step["counts"], stored)
                    saved.append((step["counts"], stored))
            new_keys = set(map(tuple, result.get("new_offers", [])))
            new = [o for o in result.get("offers", []) if (o["company"], o["key"]) in new_keys]
            scored = sum(o.get("status") == "new" for o in new)
            summary = where_offers_go(total_counts([counts for counts, _ in saved]), (scored, len(new) - scored))
        no_gemini = result.get("stopped", "") if result is not None else ""
        if no_gemini:
            companies = result.get("companies_left", [])
            if llm.measured_local_models():     # never a local model that was not measured
                self.left = ([s for s in sources if s != "career_sites" or companies], companies)
        if error:
            self.end(f"Stopped: {error}")
        elif self.stopped_now():
            self.end(f"Stopped now: {STOPPED_NOW}")
        elif no_gemini:
            self.end(f"Stopped: {no_gemini}."
                     + (" [l] Continue with the local model (slow)" if self.left else " What is left waits."))
        elif self.stop_requested.is_set():
            self.end("Stopped after the current company: the companies left wait for the next run.")
        else:
            self.end("Done.")
        ended = "Done" if not error and not no_gemini and not self.stop_requested.is_set() else "Stopped"
        self.query_one("#run-summary", Static).update(Text(f"{ended}: {summary}") if summary else "")

    def current_start(self) -> float:
        return self.steps[self.current]["start"]

    def step_cells(self, key: str) -> tuple:
        step = self.steps[key]
        if step["status"] == "running":
            state = spinner_cell(self.app, self.tick)
            seconds = time.monotonic() - step["start"]
        else:                                   # a source done / failed; a link working / closed / unknown
            mark, color = {"done": ("✓", "success"), "ok": ("✓", "success"), "failed": ("✗", "error"),
                           "closed": ("✗", "error"), "stopped": ("–", "warning")}.get(step["status"], ("?", "warning"))
            state = Text(mark, style=tone(self.app, color), justify="right")
            seconds = step["seconds"]
        return state, step["label"], duration(seconds), step["note"]

    def draw_results(self) -> None:
        """The step in progress first (indicator, time so far, note), then the finished ones in order."""
        rows = [self.step_cells(key) for key in self.finished_steps]
        keys = list(self.finished_steps)
        if self.current is not None:
            rows.insert(0, self.step_cells(self.current))
            keys.insert(0, "current")
        table = self.query_one("#run-results", OfferTable)
        table.fixed_rows = 1 if self.current is not None else 0    # the step in progress stays in sight
        table.show(rows, keys)

    def show_what(self) -> None:
        total, ticked = len(self.all_companies()), len(self.ticked_companies())
        self.query_one("#run-what", Static).update(Text("[c] Collect new offers from the ticked sources   "
                                                        "[k] Check all links"))
        self.query_one("#companies-count", Static).update(Text(f"{ticked} of {total} companies [o]"))
