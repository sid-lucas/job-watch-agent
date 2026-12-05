"""Measure offer collection on job lists checked by hand (evals/cases/list_agent.json).

The list agent navigates, then the code extracts the offers of every observation. No Serper credits
are used.

    python -u -m evals.check_list_agent                    # every case
    python -m evals.check_list_agent --list watchmakers    # one company list
    python -m evals.check_list_agent --case UBS            # one case
    python -m evals.check_list_agent --quick               # 3 cases only, after each small change
    LLM_ONLY=ollama python -u -m evals.check_list_agent    # the local model (config.MEASURED_LOCAL_MODELS)
    python -m evals.check_list_agent --navigation          # navigation only, no extraction (cheaper)
"""
import argparse
import json
import os
import re
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from job_watch.list_agent.extraction import extract_observations
from job_watch.list_agent.run import AgentRun, pages_reached, run_list_agent
from job_watch.llm import allow_local, calls_since, model_calls

CASES_FILE = Path(__file__).parent / "cases" / "list_agent.json"
# Quick check after each small change: two paginated banks lists and one watchmaker; all 12 cases
# at the end of a step
QUICK_CASES = ("Lombard Odier", "ICRC", "Rolex")


# ---------- Cases (data file, validated at load time) ----------

class SampleTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1)
    page: int = Field(ge=1, description="Page (or number of 'load more' clicks + 1) where the title appears")


class ListCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: str = Field(min_length=1)
    company_list: Literal["banks_security", "watchmakers"]
    url: str = Field(pattern=r"^https?://")
    pagination: Literal["single", "numbered", "next_button", "load_more", "more_results"]
    expected_pages: int = Field(ge=1, description="Pages, or 'load more' clicks + 1, to read the whole list")
    expected_total: int | None = Field(default=None, ge=0)
    total_source: Literal["stated_by_page", "counted"] | None = None
    total_text: str | None = None
    checked_on: date
    sample_titles: list[SampleTitle] = Field(min_length=1, max_length=4)
    notes: str = ""

    @model_validator(mode="after")
    def check_total(self):
        if (self.expected_total is None) != (self.total_source is None):
            raise ValueError("total_source must be empty if and only if expected_total is empty")
        if (self.total_source == "stated_by_page") != (self.total_text is not None):
            raise ValueError("total_text must be set if and only if total_source is 'stated_by_page'")
        return self


class CaseFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cases: list[ListCase]


def load_cases(path: Path = CASES_FILE) -> list[ListCase]:
    return CaseFile.model_validate(json.loads(path.read_text(encoding="utf-8"))).cases


def select_cases(company_list: str | None = None, company: str | None = None, quick: bool = False) -> list[ListCase]:
    """Cases kept by the command line options, in file order."""
    return [c for c in load_cases()
            if (not company_list or c.company_list == company_list) and (not company or c.company == company)
            and (not quick or c.company in QUICK_CASES)]


# ---------- Runners ----------

class ListedOffer(BaseModel):
    title: str
    location: str
    link: str


class RunResult(BaseModel):
    offers: list[ListedOffer]
    seen_text: str              # all page text seen during the run, used to check grounding
    pages_reached: int
    llm_calls: int
    stop_reason: str
    verified: int | None = None         # offers whose link is verified in the page
    failed_chunks: int | None = None    # chunks for which every model failed


def agent_runner(case: ListCase) -> RunResult | None:
    """List agent (navigation), then extraction of every observation with new text by the code."""
    run = run_list_agent(case.url, case.company)
    if not run.observations:
        print(f"SKIP  {case.company:22} {run.stop}")
        return None
    extraction = extract_observations(case.company, run.observations)
    return RunResult(
        offers=[ListedOffer(title=o.title, location=o.location, link=o.link) for o in extraction.offers],
        seen_text="\n".join(obs.new_text_full for obs in run.observations),
        pages_reached=pages_reached(run.trail),
        llm_calls=run.llm_calls + extraction.chunks,
        stop_reason=run.stop,
        verified=sum(o.verified for o in extraction.offers),
        failed_chunks=extraction.failed_chunks,
    )




# ---------- Metrics ----------

# Typographic variants that an LLM may change when copying a title (no fuzzy matching beyond this)
_VARIANTS = str.maketrans({
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",   # dashes
    "‘": "'", "’": "'", "ʼ": "'", "´": "'", "`": "'",                      # apostrophes
    "∙": "·", "•": "·", "⋅": "·",                                # middle dots
})


def normalise(text: str) -> str:
    """Compare titles up to Unicode form, typographic variants, whitespace and case."""
    text = unicodedata.normalize("NFKC", text).translate(_VARIANTS)
    return re.sub(r"\s+", " ", text).strip().casefold()


class OfferRow(BaseModel):
    title: str
    location: str
    link: str
    grounded: bool                  # title found in the page text seen during the run


class CaseMetrics(BaseModel):
    company: str
    company_list: str
    found: int
    unique: int
    expected_total: int | None
    completeness: float | None      # unique offers / expected_total
    grounded: float | None          # share of titles found in the page text
    with_link: int
    samples_found: int
    samples_total: int
    samples_page1_found: int
    samples_page1_total: int
    pages_reached: int
    llm_calls: int
    stop_reason: str
    verified: int | None
    failed_chunks: int | None
    seconds: float
    offers: list[OfferRow]
    model_calls: dict[str, int] = {}    # calls answered (and failed) per model during the case


def measure(case: ListCase, result: RunResult, seconds: float) -> CaseMetrics:
    seen = normalise(result.seen_text)
    titles = [normalise(o.title) for o in result.offers]
    unique = len({(normalise(o.title), normalise(o.location)) for o in result.offers})
    found_titles = set(titles)
    samples = [(normalise(s.title) in found_titles, s.page) for s in case.sample_titles]
    rows = [OfferRow(title=o.title, location=o.location, link=o.link, grounded=t in seen)
            for o, t in zip(result.offers, titles)]
    return CaseMetrics(
        company=case.company,
        company_list=case.company_list,
        found=len(result.offers),
        unique=unique,
        expected_total=case.expected_total,
        completeness=unique / case.expected_total if case.expected_total else None,
        grounded=sum(r.grounded for r in rows) / len(rows) if rows else None,
        with_link=sum(1 for o in result.offers if o.link),
        samples_found=sum(ok for ok, _ in samples),
        samples_total=len(samples),
        samples_page1_found=sum(ok for ok, page in samples if page == 1),
        samples_page1_total=sum(1 for _, page in samples if page == 1),
        pages_reached=result.pages_reached,
        llm_calls=result.llm_calls,
        stop_reason=result.stop_reason,
        verified=result.verified,
        failed_chunks=result.failed_chunks,
        seconds=round(seconds, 1),
        offers=rows,
    )


def format_model_calls(calls: dict[str, int]) -> str:
    return ", ".join(f"{name} {count}" for name, count in calls.items()) or "no LLM call"


def pct(value: float | None) -> str:
    return "  -  " if value is None else f"{value:5.0%}"


def print_case(m: CaseMetrics, verbose: bool = False) -> None:
    expected = "?" if m.expected_total is None else str(m.expected_total)
    print(f"      {m.company:22} offers {m.unique:4}/{expected:>4} ({pct(m.completeness)})  "
          f"dup {m.found - m.unique:2}  grounded {pct(m.grounded)}  links {m.with_link:4}  "
          f"samples {m.samples_found}/{m.samples_total} (p1 {m.samples_page1_found}/{m.samples_page1_total})  "
          f"pages {m.pages_reached}  llm {m.llm_calls}  "
          + (f"verified {m.verified}/{m.unique}  failed chunks {m.failed_chunks}  " if m.verified is not None else "")
          + f"{m.seconds}s  [{m.stop_reason}]")
    print(f"            models: {format_model_calls(m.model_calls)}")
    if verbose:
        for row in m.offers:
            if not row.grounded:
                print(f"            not grounded: {row.title!r} | {row.location!r} | {row.link or '(no link)'}")


def print_summary(metrics: list[CaseMetrics], skipped: int) -> None:
    print()
    for company_list in sorted({m.company_list for m in metrics}):
        group = [m for m in metrics if m.company_list == company_list]
        with_total = [m for m in group if m.expected_total]
        completeness = (sum(min(m.unique, m.expected_total) for m in with_total)
                        / sum(m.expected_total for m in with_total)) if with_total else None
        grounded = [m.grounded for m in group if m.grounded is not None]
        print(f"{company_list:15} cases {len(group):2}  "
              f"completeness {pct(completeness)} (on {len(with_total)} cases with a total)  "
              f"grounded {pct(sum(grounded) / len(grounded) if grounded else None)}  "
              f"samples {sum(m.samples_found for m in group)}/{sum(m.samples_total for m in group)}  "
              f"duplicates {sum(m.found - m.unique for m in group)}  "
              f"llm calls {sum(m.llm_calls for m in group)}  {sum(m.seconds for m in group):.0f}s"
              + (f"  verified {sum(m.verified for m in group)}/{sum(m.unique for m in group)}"
                 if all(m.verified is not None for m in group) else ""))
    print(f"skipped: {skipped}")


# ---------- Navigation only (--navigation): pages reached, no extraction ----------

class NavigationMetrics(BaseModel):
    company: str
    company_list: str
    pagination: str
    pages_reached: int
    pages_expected: int
    furthest_sample_page: int
    furthest_sample_seen: bool
    stop: str
    explanation: str
    llm_calls: int
    input_tokens: int
    clicks_refused: int
    navigations_refused: int
    back_to_list: int
    seconds: float
    clicks: list[str]                   # clicks done and refused, in order, for the report
    model_calls: dict[str, int] = {}    # calls answered (and failed) per model during the case

    @property
    def complete(self) -> bool:
        return self.pages_reached >= self.pages_expected and self.furthest_sample_seen


def measure_navigation(case: ListCase, run: AgentRun) -> NavigationMetrics:
    seen = normalise("\n".join(o.text + "\n" + o.new_text for o in run.observations))
    furthest = max(case.sample_titles, key=lambda s: s.page)
    kinds = [e.kind for e in run.trail]
    return NavigationMetrics(
        company=case.company, company_list=case.company_list, pagination=case.pagination,
        pages_reached=pages_reached(run.trail), pages_expected=case.expected_pages,
        furthest_sample_page=furthest.page, furthest_sample_seen=normalise(furthest.title) in seen,
        stop=run.stop, explanation=run.explanation, llm_calls=run.llm_calls, input_tokens=sum(run.input_tokens),
        clicks_refused=kinds.count("click_refused"), navigations_refused=kinds.count("navigation_refused"),
        back_to_list=kinds.count("back_to_list"), seconds=run.seconds,
        clicks=[f"{e.kind}: {e.detail[:100]}" for e in run.trail
                if e.kind in ("click", "cookie_accepted", "click_refused", "back_to_list")])


def print_navigation(metrics: list[NavigationMetrics]) -> None:
    print(f"\n{'case':22} {'pages':>7} {'far.':>5} {'stop':32} {'llm':>4} {'tokens':>8} {'ref.':>4} {'nav.':>4} "
          f"{'back':>4} {'time':>6}")
    for m in metrics:
        far = "yes" if m.furthest_sample_seen else "NO"
        print(f"{m.company[:22]:22} {m.pages_reached:>3}/{m.pages_expected:<3} {far:>5} {m.stop[:32]:32} "
              f"{m.llm_calls:>4} {m.input_tokens:>8} {m.clicks_refused:>4} {m.navigations_refused:>4} "
              f"{m.back_to_list:>4} {m.seconds:>5.0f}s")
    for company_list in sorted({m.company_list for m in metrics}):
        group = [m for m in metrics if m.company_list == company_list]
        print(f"{company_list}: {sum(m.complete for m in group)}/{len(group)} complete, "
              f"{sum(m.llm_calls for m in group)} llm calls, {sum(m.input_tokens for m in group)} input tokens")


def run_navigation(cases: list[ListCase], report: Path | None) -> None:
    """--navigation: per case, pages reached / expected, whether the sample title of the furthest page
    was seen, stop reason, LLM calls and input tokens, refusals; no extraction."""
    metrics = []
    for case in cases:
        print(f"... {case.company}", flush=True)
        before = model_calls()
        metrics.append(measure_navigation(case, run_list_agent(case.url, case.company)))
        m = metrics[-1]
        m.model_calls = calls_since(before)
        print(f"    pages {m.pages_reached}/{m.pages_expected}, {m.stop}, {m.llm_calls} llm calls"
              + (f" ({m.explanation})" if m.explanation else ""), flush=True)
        print(f"    models: {format_model_calls(m.model_calls)}", flush=True)
    print_navigation(metrics)
    if report:
        report.write_text(json.dumps([m.model_dump() for m in metrics], indent=2, ensure_ascii=False))
        print(f"report: {report}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", choices=["banks_security", "watchmakers"])
    parser.add_argument("--case", help="company name of a single case")
    parser.add_argument("--quick", action="store_true", help=f"only {', '.join(QUICK_CASES)}")
    parser.add_argument("--verbose", action="store_true", help="print the titles that are not grounded")
    parser.add_argument("--report", type=Path, help="write the metrics and extracted offers to this JSON file")
    parser.add_argument("--navigation", action="store_true",
                        help="navigation only (pages reached, calls, tokens), no extraction: cheaper")
    args = parser.parse_args()

    if os.environ.get("LLM_ONLY"):
        allow_local(unmeasured=True)            # LLM_ONLY=ollama: measure the local model, whichever it is
    cases = select_cases(args.list, args.case, args.quick)
    if args.navigation:
        run_navigation(cases, args.report)
        return
    metrics, skipped = [], 0
    for case in cases:
        print(f"... {case.company}", flush=True)
        start, before = time.perf_counter(), model_calls()
        result = agent_runner(case)
        if result is None:
            skipped += 1
            continue
        m = measure(case, result, time.perf_counter() - start)
        m.model_calls = calls_since(before)
        metrics.append(m)
        print_case(m, args.verbose)
    print_summary(metrics, skipped)
    if args.report:
        args.report.write_text(json.dumps([m.model_dump() for m in metrics], ensure_ascii=False, indent=2),
                               encoding="utf-8")
        print(f"report: {args.report}")


if __name__ == "__main__":
    main()
