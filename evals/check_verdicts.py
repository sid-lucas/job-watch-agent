"""Check the labels of the matching (matching/labels.py) against the verdicts of the user on real offers.

The cases are personal (a verdict depends on the profile): data/personal/verdicts.json of the job-watch
folder, never in the repository. Format: evals/cases/verdicts.example.json (fictitious offers). Each case
names a stored offer (company and key, as in offers.db) with the verdict of the user: apply, long_shot
or no, the reason, and its kind (eligibility, coverage, other).

No LLM call, nothing written in the databases: each offer is judged again from its stored requirements
and its stored matching answers, with the current rules of the code and the current settings (as
job-watch match --rescore). An offer whose stored answers cannot be judged again (requirements or
profile changed since) is counted as "not matched": run job-watch match first.

    python -u -m evals.check_verdicts                   # the cases of the job-watch folder
    JOB_WATCH_HOME=~/other python -u -m evals.check_verdicts
    python -u -m evals.check_verdicts --cases PATH
    python -u -m evals.check_verdicts --template        # writes the cases file to fill (never overwrites)

Measures: the "no" labelled Apply (goal 0), the "apply" still labelled Apply, the "apply" and
"long_shot" labelled Not eligible (wrongly ruled out, goal 0), the "no" for eligibility whose stored
requirements hold an eligibility condition (conditions, years, must languages); the table of the
verdicts by label. Each case shows the conditions extracted from its ad.
"""
import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from job_watch import config, paths
from job_watch.matching import labels, store
from job_watch.matching.compare import score, stored_results
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import Requirement, stored_facts, stored_requirements
from job_watch.offers import storage

EXAMPLE_PATH = Path(__file__).parent / "cases" / "verdicts.example.json"       # fictitious, in the repository
VERDICTS = ("apply", "long_shot", "no")
NOT_MATCHED = "not matched"
COLUMNS = (*labels.LABELS, NOT_MATCHED)


def cases_path() -> Path:
    return config.PERSONAL_DIR / "verdicts.json"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company: str
    key: str
    title: str = ""                     # to read the file only
    link: str = ""                      # to read the file only
    verdict: Literal["apply", "long_shot", "no"]
    reason: str = ""
    reason_kind: Literal["eligibility", "coverage", "other", ""] = ""


class Outcome(BaseModel):
    case: Case
    label: str                          # one of labels.LABELS, or NOT_MATCHED
    percent: float | None = None
    blocking: list[str] = []
    excluded: list[str] = []            # the conditions the profile fails (Not eligible)
    conditions: list[str] = []          # the eligibility conditions of its stored requirements
    why: str = ""                       # why the offer is not matched

    @property
    def off(self) -> bool:
        """A label that the verdict says is wrong: a "no" labelled Apply, an "apply" not labelled Apply,
        an "apply" or "long_shot" labelled Not eligible."""
        return ((self.case.verdict == "no" and self.label == labels.APPLY)
                or (self.case.verdict == "apply" and self.label != labels.APPLY)
                or (self.case.verdict != "no" and self.label == labels.NOT_ELIGIBLE))


def load_cases(path: Path) -> list[Case]:
    """The cases of a file ({"cases": [...]}), validated; SystemExit with one line per problem."""
    if not path.is_file():
        raise SystemExit(f"No cases at {paths.shown(path)}: run with --template to write the file to fill, or copy "
                         f"{EXAMPLE_PATH.name} (evals/cases/) and fill it.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise SystemExit(f"Invalid {path.name}: {error}") from None
    items = raw.get("cases") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise SystemExit(f"Invalid {path.name}: expected {{\"cases\": [...]}}")
    cases, problems = [], []
    for number, item in enumerate(items, start=1):
        try:
            cases.append(Case.model_validate(item))
        except ValidationError as error:
            for problem in error.errors():
                where = ".".join(str(part) for part in problem["loc"]) or "case"
                problems.append(f"- case {number}, {where}: {problem['msg']}")
    if problems:
        raise SystemExit(f"Invalid {path.name}:\n" + "\n".join(problems))
    return cases


def conditions(requirements: list[Requirement]) -> list[str]:
    """The eligibility conditions extracted from the ad: conditions, years of experience, must languages."""
    found = []
    for r in requirements:
        if r.condition:
            found.append(r.condition + (f" {r.degree}" if r.degree else "") + (" or equivalent" if any(
                o.casefold() == "equivalent" for o in r.options) else ""))
        if r.min_years is not None:
            found.append(f"{r.min_years} years{' after the degree' if r.after_degree else ''} ({r.label})")
        if r.category == "language" and r.kind == "must":
            found.append(f"{r.label}{f' {r.level}' if r.level else ''}")
    return found


def outcome(case: Case, profile: str) -> Outcome:
    """The label of the offer of one case, from what is stored (no LLM call)."""
    offer = storage.offer_by_key(case.company, case.key)
    if offer is None:
        return Outcome(case=case, label=NOT_MATCHED, why="offer not in offers.db")
    requirements = stored_requirements(offer)
    if not requirements:
        return Outcome(case=case, label=NOT_MATCHED, why="no stored requirements (job-watch match)")
    results, why = stored_results(offer, requirements, profile)
    if results is None:
        return Outcome(case=case, label=NOT_MATCHED, why=why, conditions=conditions(requirements))
    found = score(requirements, results, profile, offer.get("title") or "", offer.get("description") or "",
                  stored_facts(offer))
    musts = sum(r.kind == "must" for r in requirements)
    return Outcome(case=case, label=labels.label(found.percent, found.blocking, musts, found.excluded,
                                                 found.parts.capped),
                   percent=found.percent, blocking=found.blocking, excluded=found.excluded,
                   conditions=conditions(requirements))


def table(outcomes: list[Outcome]) -> list[str]:
    """The verdicts (rows) by label (columns)."""
    widths = [max(len(name), 3) for name in COLUMNS]
    lines = [f"{'':<16}" + "  ".join(f"{name:>{w}}" for name, w in zip(COLUMNS, widths))]
    for verdict in VERDICTS:
        row = [o for o in outcomes if o.case.verdict == verdict]
        counts = [sum(o.label == name for o in row) for name in COLUMNS]
        lines.append(f"{f'{verdict} ({len(row)})':<16}" + "  ".join(f"{n:>{w}}" for n, w in zip(counts, widths)))
    return lines


def measures(outcomes: list[Outcome]) -> list[str]:
    def count(verdicts: tuple[str, ...], label: str) -> tuple[int, int]:
        row = [o for o in outcomes if o.case.verdict in verdicts]
        return sum(o.label == label for o in row), len(row)
    no_apply, _ = count(("no",), labels.APPLY)
    apply_kept, applies = count(("apply",), labels.APPLY)
    ruled_out, _ = count(("apply", "long_shot"), labels.NOT_ELIGIBLE)
    eligibility = [o for o in outcomes if o.case.verdict == "no" and o.case.reason_kind == "eligibility"]
    kinds = Counter(o.case.reason_kind or "-" for o in outcomes if o.case.verdict == "no" and o.label == labels.APPLY)
    by_kind = ", ".join(f"{kind} {n}" for kind, n in sorted(kinds.items()))
    return [f"no -> Apply: {no_apply} (goal 0)" + (f"; by reason: {by_kind}" if by_kind else ""),
            f"apply kept Apply: {apply_kept}/{applies}",
            f"apply or long_shot -> Not eligible: {ruled_out} (goal 0)",
            f"no for eligibility with a condition extracted: {sum(bool(o.conditions) for o in eligibility)}"
            f"/{len(eligibility)}",
            f"not matched: {sum(o.label == NOT_MATCHED for o in outcomes)}"]


def case_line(found: Outcome) -> str:
    case = found.case
    shown = found.label if found.percent is None or found.label == labels.NOT_ELIGIBLE \
        else f"{found.label} {found.percent:.0f}%"
    line = f"{'OFF ' if found.off else 'ok  '}{case.verdict:<9} -> {shown:<14} {case.company} | {case.title or case.key}"
    details = [f"reason ({case.reason_kind or '-'}): {case.reason}" if case.reason else "",
               *(f"not eligible: {reason}" for reason in found.excluded),
               f"to check: {'; '.join(found.blocking)}" if found.blocking else "",
               f"conditions: {'; '.join(found.conditions)}" if found.conditions else "", found.why]
    return line + "".join(f"\n      {d}" for d in details if d)


def template(path: Path) -> None:
    """The cases file to fill: one case per matched offer, verdict left empty (never overwrites)."""
    if path.exists():
        raise SystemExit(f"{paths.shown(path)} already exists: nothing written")
    cases = []
    for match in store.all_stored():
        offer = storage.offer_by_key(match["company"], match["key"])
        if offer is not None:
            cases.append({"company": offer["company"], "key": offer["key"], "title": offer["title"],
                          "link": offer.get("link") or "", "verdict": "", "reason": "", "reason_kind": ""})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(cases)} matched offers written to {paths.shown(path)}: fill verdict (apply, long_shot, no), "
          f"reason and reason_kind (eligibility, coverage, other); remove the cases you do not judge")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.check_verdicts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", type=Path, help="cases file (default: data/personal/verdicts.json)")
    parser.add_argument("--template", action="store_true", help="write the cases file to fill, from the matched offers")
    args = parser.parse_args(argv)
    path = args.cases or cases_path()
    if args.template:
        template(path)
        return
    cases = load_cases(path)
    profile = read_profile()
    print(f"cases: {paths.shown(path)}, {len(cases)} (no LLM call; Apply from {config.MATCH_APPLY_MIN:g}%)")
    outcomes = []
    for case in cases:
        outcomes.append(outcome(case, profile))
        print(case_line(outcomes[-1]))
    print()
    for line in [*table(outcomes), "", *measures(outcomes)]:
        print(line)


if __name__ == "__main__":
    main()
