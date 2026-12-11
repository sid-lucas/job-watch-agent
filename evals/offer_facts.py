"""The stored facts and requirements of offers that decide the years and the degree, as job-watch match
--rescore reads them (checked again in code): for each offer whose title and company hold the words given
(case, accents, punctuation and suffixes such as "H/F" or "(f/m/d)" ignored; the closest titles of the
company are shown when none matches), the years asked with their quotes, experience_vague with its quote (raw and kept), the degree
of the whole ad (raw and as decided), and the requirement lines of experience, of years or of a degree, with
their quotes cut short.

No LLM call, the database opened read only, the profile never read: only words of the public ad are shown.

    python -u -m evals.offer_facts --company "Example Bank" --title "IAM Engineer"
"""
import argparse
import difflib
import re
import sqlite3

from job_watch import config
from job_watch.matching import eligibility
from job_watch.matching.requirements import (DEEP_EXPERIENCE, check_facts, check_requirements, deep_experience,
                                             prompt_id, roles_given, vague_experience)
from job_watch.offers.ask_criteria import OfferInput, checked_text
from job_watch.offers.storage import row_to_offer
from job_watch.text import fold

MAX_SHOWN = 90      # characters of a quote shown
MAX_CLOSEST = 8     # titles shown when none matches
# Suffixes of a title that name the genders of the candidates: "H/F", "F/H", "(f/m/d)", "m/w/d", "all genders"
_GENDERS = re.compile(r"\(?\b(?:[hfmwdx](?:\s*/\s*[hfmwdx]){1,3}|all genders?|tous genres)\b\)?")


def short(text: str) -> str:
    text = " ".join(str(text or "").split())
    return f'"{text if len(text) <= MAX_SHOWN else text[:MAX_SHOWN - 1] + "…"}"'


def normal(text: str) -> str:
    """A name compared without case, accents, gender suffixes ("H/F", "(f/m/d)"), slashes nor punctuation."""
    return " ".join(re.sub(r"[\W_]+", " ", _GENDERS.sub(" ", fold(text or "", spaces=True))).split())


def holds(name: str, words: str) -> bool:
    """Every word of the words given is a word of the name (any order), both normalized."""
    return set(normal(words).split()) <= set(normal(name).split())


def find(company: str, title: str) -> tuple[list[dict], list[str]]:
    """(the offers of a company holding the words of company whose title holds the words of title, the closest
    titles of that company when none does)."""
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        names = [row for row in conn.execute("SELECT rowid AS id, company, title FROM offers ORDER BY company, title")
                 if normal(company) in normal(row["company"])]
        ids = [row["id"] for row in names if holds(row["title"], title)]
        rows = [conn.execute("SELECT rowid AS id, * FROM offers WHERE rowid = ?", (i,)).fetchone() for i in ids]
    finally:
        conn.close()
    if rows:
        return [row_to_offer(row) for row in rows], []
    titles = {normal(row["title"]): f"{row['company']} | {row['title']}" for row in names}
    closest = difflib.get_close_matches(normal(title), list(titles), n=MAX_CLOSEST, cutoff=0.0)
    return [], [titles[name] for name in closest]


def kind_of(found) -> str:
    """general (several years asked), deep (a soft blocker, with its name) or none."""
    return "none" if found is None else "general" if found.kind == "general" else f"deep ({found.name})"


def relevant(r) -> bool:
    return r.category in ("experience", "education") or r.min_years is not None or r.condition == "degree"


def report(offer: dict) -> list[str]:
    lines = [f"{offer['company']} | {offer['title']} (id {offer['id']}, status {offer.get('status')})"]
    stored = offer.get("ad_requirements")
    if not isinstance(stored, list):
        return lines + ["  no stored requirements (not matched yet)"]
    current = "current" if offer.get("ad_requirements_prompt") == prompt_id() else "not current (↻)"
    query = OfferInput(company=offer["company"], title=offer["title"], location=offer.get("location") or "",
                       ad=offer.get("description") or "")
    text = checked_text(query)
    kept, dropped, notes = check_requirements(stored, text)
    lines.append(f"  extraction fingerprint: {current}; {len(stored)} raw items, {len(kept)} kept, {len(dropped)} dropped")
    raw = offer.get("ad_facts")
    if isinstance(raw, dict):
        facts, fact_notes = check_facts(raw, roles_given(), text)
        degree = raw.get("degree") if isinstance(raw.get("degree"), dict) else {}
        lines.append(f"  degree of the whole ad: raw level {degree.get('level')!r} required {degree.get('required')!r}; "
                     f"kept level {facts.degree.level!r} required {facts.degree.required}")
        lines.append(f"  experience_vague: raw {raw.get('experience_vague')!r} {short(raw.get('experience_evidence'))}; "
                     f"kept {facts.experience_vague} {short(facts.experience_evidence)}")
        lines.append(f"  min_years_required: raw {raw.get('min_years_required')!r} "
                     f"{short(raw.get('min_years_evidence'))}; kept {facts.min_years_required} "
                     f"{short(facts.min_years_evidence)}")
        level, required = eligibility._ad_degree(facts, kept)
        lines.append(f"  degree decided in code: {level or 'none'}, {'required' if required else 'not required'}")
        notes += fact_notes
    else:
        lines.append("  no facts of the whole ad stored (extracted before them)")
    asked = [r for r in kept if r.kind == "must" and r.min_years is not None]
    lines.append(f"  years asked (must lines): {max((r.min_years for r in asked), default='none')}"
                 f" from {len(asked)} requirement(s)")
    whole = facts.min_years_required if isinstance(raw, dict) else None
    decided = max([r.min_years for r in asked if not r.after_degree] + ([whole] if whole else []), default=None)
    lines.append(f"  years decided in code: {decided if decided is not None else 'none'}")
    deep = deep_experience(kept)
    lines.append(f"  deep experience without a number (must): {short(deep.quote) if deep else 'none'}")
    if isinstance(raw, dict) and facts.experience_vague:
        lines.append(f"  vague experience of the whole ad: {kind_of(vague_experience(facts.experience_evidence))}")
    elif deep:
        lines.append(f"  vague experience of the must line: {kind_of(vague_experience(deep.quote, DEEP_EXPERIENCE))}")
    for r in kept:
        if relevant(r):
            extra = [f"years {r.min_years}" if r.min_years is not None else "",
                     f"degree {r.degree}" if r.condition == "degree" else "",
                     f"options {' | '.join(r.options)}" if r.options else ""]
            shown = ", ".join(e for e in extra if e)
            lines.append(f"  - {r.kind} {r.category}: {r.label}{f' ({shown})' if shown else ''} {short(r.quote)}")
    for d in dropped:
        lines.append(f"  dropped: {d.reason}")
    for note in notes:
        lines.append(f"  note: {note[:MAX_SHOWN + 40]}")
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.offer_facts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--company", required=True, help="words of the company name (case ignored)")
    parser.add_argument("--title", required=True, help="words of the title of the offer (case ignored)")
    args = parser.parse_args(argv)
    if not config.DB_PATH.exists():
        raise SystemExit(f"No offers database: {config.DB_PATH}")
    offers, closest = find(args.company, args.title)
    if not offers:
        print(f"No offer of a company holding {args.company!r} with a title holding {args.title!r}")
        print("\n".join(["Closest titles of that company:", *(f"  {name}" for name in closest)]) if closest
              else "No offer of a company holding these words")
        raise SystemExit(1)
    for offer in offers:
        print("\n".join(report(offer)) + "\n")


if __name__ == "__main__":
    main()
