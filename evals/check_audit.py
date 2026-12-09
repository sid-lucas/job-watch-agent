"""Compare the results of the app with reference verdicts given by hand on real offers (an audit).

The audit is personal (a verdict depends on the profile): data/personal/audit.tsv of the job-watch folder,
never in the repository. A tab-separated file, or a markdown table, with the columns
"#  Entreprise  Titre  Verdict  Raison"; Verdict: POSTULER, PEUT-ÊTRE or NON. A title cut with "…" (or "...")
is matched on its start. Fictitious example: evals/cases/audit.example.tsv.

No LLM call, nothing written in the databases: each row is looked up in offers.db by company and title
(case, accents and spaces ignored), then the app's result is read as the app shows it: the offer set aside
at the collection (listing filter, rejected, below the minimum score) or kept, its match label and percent
from matching.db, and whether that match must be done again (↻: requirements or profile changed).

    python -u -m evals.check_audit                      # data/personal/audit.tsv of the job-watch folder
    python -u -m evals.check_audit --audit PATH

Prints: the table of the reference verdicts by app result, the disagreements by group, and the themes of
the reasons of the rows the app put too high; the agreement rate (POSTULER: Apply; PEUT-ÊTRE: Long shot or
Check; NON: Not eligible or not kept), over the rows found and judged (not matched and not found apart).
Groups: "app too high" (the app ranks the offer above the reference, NON -> Apply included), "app too low",
"should not have been collected" (NON, kept by the collection, then Not eligible or not matched: right in
the end, but it cost a collection and a match). The same as JSON: evals/reports/<date>_audit.json.
"""
import argparse
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from job_watch import config, paths
from job_watch.matching import labels, store
from job_watch.matching.requirements import stored_requirements
from job_watch.matching.run import redo_checker
from job_watch.offers import storage
from job_watch.offers.prefilter import fold

REPORTS_DIR = Path(__file__).parent / "reports"
VERDICTS = ("POSTULER", "PEUT-ÊTRE", "NON")
NOT_KEPT, NOT_MATCHED, NOT_FOUND = "Not kept", "Not matched", "Not found"
COLUMNS = (*labels.LABELS, NOT_KEPT, NOT_MATCHED)
# Rank of a verdict and of a result of the app: what agrees has the same rank
REFERENCE_RANK = {"POSTULER": 2, "PEUT-ÊTRE": 1, "NON": 0}
APP_RANK = {labels.APPLY: 2, labels.LONG_SHOT: 1, labels.CHECK: 1, labels.NOT_ELIGIBLE: 0, NOT_KEPT: 0}
CUT = ("…", "...")
# Themes of the reference reasons (folded words or phrases, whole words, a plural or feminine end allowed); a
# reason may have several
THEMES = {
    "years of experience": ("ans", "annee", "year", "experience"),
    "degree": ("master", "msc", "phd", "doctorat", "diplome", "degree", "bachelor"),
    "language": ("allemand", "german", "italien", "italian", "deutsch", "m/w/d", "langue"),
    "role not targeted": ("metier", "poste hors", "hors cible", "role", "presales", "avant-vente", "commercial",
                          "technicien", "support", "helpdesk", "chef de projet", "manager", "pmo", "qa", "testeur",
                          "erp", "sap", "mobile", "embarque", "fpga", "recherche", "finance", "trading", "design"),
    "seniority": ("senior", "lead", "principal", "confirme", "experimente", "expert", "architect", "autonome"),
    "tool or technology": ("outil", "technologie", "expertise", "production", "php", "java", "kubernetes",
                           "openshift", "edr", "citrix", "purview", "pci"),
    "certification": ("certification", "cisa", "cissp"),
    "contract": ("stage", "contrat", "contract", "freelance", "roster", "mission", "etudiant", "non paye"),
    "location": ("lieu", "location", "suisse", "switzerland", "hors de suisse"),
    "not an offer": ("candidature spontanee", "open application", "surprise us", "non-offre"),
    "duplicate": ("doublon", "duplicate"),
}


class Row(BaseModel):
    number: str
    company: str
    title: str
    verdict: str
    reason: str = ""


class Result(BaseModel):
    row: Row
    app: str                            # a label, NOT_KEPT, NOT_MATCHED or NOT_FOUND
    percent: float | None = None
    stale: bool = False                 # the match must be done again (↻)
    collected: bool = False             # kept by the collection (in the offers table, kept, at least MIN_SCORE)
    why: str = ""                       # the app's reason: set aside, rejected, Not eligible, to check
    found: str = ""                     # the offer found: "company | title" (and the other candidates)
    parts: dict | None = None           # parts of the match percent (3.7.0); None: absent (older code or match)

    @property
    def agrees(self) -> bool | None:
        """None when the app gave no judgement (not matched, not found)."""
        if self.app not in APP_RANK:
            return None
        return APP_RANK[self.app] == REFERENCE_RANK[self.row.verdict]

    @property
    def group(self) -> str:
        if self.app == NOT_MATCHED and self.row.verdict == "NON" and self.collected:
            return "should not have been collected"
        if self.app not in APP_RANK:
            return ""
        gap = APP_RANK[self.app] - REFERENCE_RANK[self.row.verdict]
        if gap > 0:
            return "app too high"
        if gap < 0:
            return "app too low"
        if self.row.verdict == "NON" and self.collected:
            return "should not have been collected"
        return ""


# ---------- the audit file ----------

def _verdict(text: str) -> str:
    plain = fold(text).replace(" ", "").replace("_", "-").upper()
    return {"POSTULER": "POSTULER", "PEUT-ETRE": "PEUT-ÊTRE", "PEUTETRE": "PEUT-ÊTRE", "NON": "NON"}.get(plain, "")


def _cells(line: str) -> list[str]:
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")]
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def read_audit(text: str) -> list[Row]:
    """The rows of an audit (tab-separated, or a markdown table), header first; SystemExit with one line per
    problem."""
    lines = [line for line in text.splitlines() if line.strip() and not re.fullmatch(r"[\s|:\-]+", line)]
    if not lines:
        raise SystemExit("The audit is empty")
    header = [fold(cell) for cell in _cells(lines[0])]
    wanted = {"number": "#", "company": "entreprise", "title": "titre", "verdict": "verdict", "reason": "raison"}
    missing = [name for name in wanted.values() if name not in header]
    if missing:
        raise SystemExit(f"Columns missing in the audit: {', '.join(missing)} (expected: # Entreprise Titre Verdict "
                         f"Raison)")
    at = {field: header.index(name) for field, name in wanted.items()}
    rows, problems = [], []
    for number, line in enumerate(lines[1:], start=2):
        cells = _cells(line) + [""] * len(header)
        values = {field: cells[index] for field, index in at.items()}
        verdict = _verdict(values["verdict"])
        if not verdict or not values["company"] or not values["title"]:
            problems.append(f"- line {number}: a company, a title and a verdict (POSTULER, PEUT-ÊTRE, NON) are "
                            f"needed: {line.strip()[:80]!r}")
            continue
        rows.append(Row(**{**values, "verdict": verdict}))
    if problems:
        raise SystemExit("Invalid audit:\n" + "\n".join(problems))
    return rows


def title_matches(wanted: str, title: str) -> bool:
    """The same title (case, accents, spaces ignored), or its start when the wanted one is cut ("…")."""
    plain = wanted.strip()
    cut = plain.endswith(CUT)
    wanted, title = fold(plain.removesuffix("…").removesuffix("...")), fold(title)
    return title.startswith(wanted) if cut else title == wanted


def company_matches(wanted: str, company: str) -> bool:
    """The same company, or one name the start of the other ("Lombard Odier" and "Lombard Odier Group")."""
    wanted, company = fold(wanted), fold(company)
    return wanted == company or company.startswith(wanted + " ") or wanted.startswith(company + " ")


# ---------- the app's result ----------

def _read(sql: str) -> list[sqlite3.Row]:
    if not config.DB_PATH.exists():
        return []
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    except sqlite3.OperationalError:            # a table not created yet
        return []
    finally:
        conn.close()


class Sources(BaseModel):
    """What the app stored, read once."""
    offers: list[dict]                  # offers table (every status)
    listed: list[dict]                  # listed_offers set aside at the listing (never in offers)
    scores: dict                        # (company, key) -> (percent, blocking, excluded[, parts]): no parts before 3.7.0

    @classmethod
    def read(cls) -> "Sources":
        listed = [dict(r) for r in _read("SELECT company, key, title, reject_reason FROM listed_offers WHERE kept = 0")]
        offers = [storage.row_to_offer(r) for r in _read("SELECT rowid AS id, * FROM offers")]   # JSON decoded
        return cls(offers=offers, listed=listed, scores=store.scores())


def _reasons(offer: dict) -> list[str]:
    reasons = offer.get("reasons")
    return [str(r) for r in reasons] if isinstance(reasons, list) else []


def result(row: Row, sources: Sources, to_redo) -> Result:
    """The app's result for one row of the audit."""
    found = [o for o in sources.offers if company_matches(row.company, o["company"]) and title_matches(row.title, o["title"])]
    if not found:
        aside = [o for o in sources.listed if company_matches(row.company, o["company"])
                 and title_matches(row.title, o["title"])]
        if aside:
            return Result(row=row, app=NOT_KEPT, why=f"set aside at the listing: {aside[0]['reject_reason'] or '?'}",
                          found=f"{aside[0]['company']} | {aside[0]['title']}")
        return Result(row=row, app=NOT_FOUND)
    # Several offers: the kept one with the best score, then the most recent
    found.sort(key=lambda o: (o.get("status") == "new", o.get("score") or 0, o.get("fetched") or ""), reverse=True)
    offer = found[0]
    shown = f"{offer['company']} | {offer['title']}" + (f" (and {len(found) - 1} other)" if len(found) > 1 else "")
    if offer.get("status") != "new" or offer.get("score") is None:
        rejected = [r for r in _reasons(offer) if r.startswith("rejected")]
        return Result(row=row, app=NOT_KEPT, why="; ".join(rejected) or f"status {offer.get('status')}", found=shown)
    if offer["score"] < config.MIN_SCORE:
        return Result(row=row, app=NOT_KEPT, why=f"score {offer['score']} below min_score {config.MIN_SCORE}",
                      found=shown)
    match = sources.scores.get((offer["company"], offer["key"]))
    if match is None:
        return Result(row=row, app=NOT_MATCHED, collected=True, found=shown)
    percent, blocking, excluded, *rest = match          # 3 values before 3.7.0 (no parts), 4 since
    parts = (rest[0] or None) if rest else None         # {}: a match stored before 3.7.0
    requirements = stored_requirements(offer)
    musts = None if requirements is None else sum(r.kind == "must" for r in requirements)
    capped = (parts or {}).get("capped", [])
    label = (labels.label(percent, blocking, musts, excluded, capped) if parts is not None
             else labels.label(percent, blocking, musts, excluded))       # the label of the code before 3.7.0
    why = "; ".join([*(f"not eligible: {e}" for e in excluded), *(f"capped: {c}" for c in capped),
                     *(f"to check: {b}" for b in blocking)])
    return Result(row=row, app=label, percent=percent, stale=bool(to_redo(offer)), collected=True, why=why,
                  found=shown, parts=parts)


# ---------- the report ----------

def confusion(results: list[Result]) -> list[str]:
    """The reference verdicts (rows) by result of the app (columns), not found apart."""
    widths = [max(len(name), 3) for name in COLUMNS]
    lines = [f"{'':<16}" + "  ".join(f"{name:>{w}}" for name, w in zip(COLUMNS, widths)) + "  Not found"]
    for verdict in VERDICTS:
        row = [r for r in results if r.row.verdict == verdict]
        counts = [sum(r.app == name for r in row) for name in COLUMNS]
        lines.append(f"{f'{verdict} ({len(row)})':<16}" + "  ".join(f"{n:>{w}}" for n, w in zip(counts, widths))
                     + f"  {sum(r.app == NOT_FOUND for r in row):>9}")
    return lines


def shown(found: Result) -> str:
    app = found.app if found.percent is None or found.app == labels.NOT_ELIGIBLE else f"{found.app} {found.percent:.0f}%"
    return app + (" ↻" if found.stale else "")


def case_lines(found: Result) -> list[str]:
    lines = [f"  {found.row.number:>3} {found.row.verdict:<9} -> {shown(found):<16} {found.row.company} | {found.row.title}"]
    if found.row.reason:
        lines.append(f"        reference: {found.row.reason}")
    if found.why:
        lines.append(f"        app: {found.why}")
    if found.percent is not None and found.parts is None:
        lines.append("        parts: absent")
    return lines


def themes(results: list[Result]) -> Counter:
    counts = Counter()
    for found in results:
        reason = fold(found.row.reason)
        hits = [theme for theme, words in THEMES.items()
                if any(re.search(rf"(?<![a-z0-9]){re.escape(word)}(?:s|e|es)?(?![a-z0-9])", reason) for word in words)]
        counts.update(hits or ["other"])
    return counts


def agreement(results: list[Result]) -> tuple[int, int]:
    judged = [r for r in results if r.agrees is not None]
    return sum(bool(r.agrees) for r in judged), len(judged)


def report(results: list[Result]) -> list[str]:
    lines = [*confusion(results), ""]
    groups = ("app too high", "app too low", "should not have been collected")
    for group in groups:
        members = [r for r in results if r.group == group]
        lines.append(f"{group} ({len(members)})")
        for found in members:
            lines += case_lines(found)
        lines.append("")
    for title, app in (("not matched", NOT_MATCHED), ("not found in offers.db", NOT_FOUND)):
        members = [r for r in results if r.app == app]
        if members:
            lines.append(f"{title} ({len(members)})")
            lines += [line for found in members for line in case_lines(found)[:1]]
            lines.append("")
    stale = sum(r.stale for r in results)
    lines.append("themes of the reference reasons, app too high: "
                 + (", ".join(f"{theme} {n}" for theme, n in themes([r for r in results if r.group == groups[0]])
                              .most_common()) or "none"))
    agreed, judged = agreement(results)
    lines.append(f"agreement: {agreed}/{judged}" + (f" ({100 * agreed / judged:.0f}%)" if judged else "")
                 + f"; not matched {sum(r.app == NOT_MATCHED for r in results)}, not found "
                 f"{sum(r.app == NOT_FOUND for r in results)}" + (f"; {stale} matches to redo (↻)" if stale else ""))
    return lines


def as_json(results: list[Result], audit: Path) -> dict:
    agreed, judged = agreement(results)
    return {"audit": paths.shown(audit), "rows": len(results), "agreement": agreed, "judged": judged,
            "rate": round(agreed / judged, 3) if judged else None,
            "confusion": {v: {c: sum(r.row.verdict == v and r.app == c for r in results)
                              for c in (*COLUMNS, NOT_FOUND)} for v in VERDICTS},
            "themes_too_high": dict(themes([r for r in results if r.group == "app too high"])),
            "results": [{**r.row.model_dump(), "app": r.app, "percent": r.percent, "stale": r.stale,
                         "collected": r.collected, "why": r.why, "found": r.found, "group": r.group}
                        for r in results]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.check_audit", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--audit", type=Path, help="audit file (default: data/personal/audit.tsv)")
    args = parser.parse_args(argv)
    path = args.audit or config.PERSONAL_DIR / "audit.tsv"
    if not path.is_file():
        raise SystemExit(f"No audit at {paths.shown(path)} (format: evals/cases/audit.example.tsv)")
    rows = read_audit(path.read_text(encoding="utf-8"))
    sources, to_redo = Sources.read(), redo_checker()
    results = [result(row, sources, to_redo) for row in rows]
    print(f"audit: {paths.shown(path)}, {len(rows)} rows (no LLM call; Apply from {config.MATCH_APPLY_MIN:g}%)\n")
    for line in report(results):
        print(line)
    REPORTS_DIR.mkdir(exist_ok=True)
    out = REPORTS_DIR / f"{datetime.now():%Y-%m-%d_%H%M}_audit.json"
    out.write_text(json.dumps(as_json(results, path), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\nreport: {paths.shown(out)}")


if __name__ == "__main__":
    main()
