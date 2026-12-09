"""The eligibility gate of the matching, decided in code only: the conditions extracted from an ad
(requirements.py: condition, degree, after_degree, min_years) against the facts of the profile
(profile.read_facts). No model reads the facts.

Each condition the profile fails gives one reason, with the quote of the ad:
- not eligible: the profile certainly fails it;
- at most Long shot (capped): the profile falls a little short (years of experience);
- to check: the code cannot settle it (a fact not given, "or equivalent", an unclear wording, a
  nationality it cannot compare); the label becomes Check.
Rules (the most careful choice when a case is not certain):
- years: a must requirement with min_years, against the experience after the degree (after_degree) or the
  total experience of the profile (projects, internship and thesis count, as the profile says): a gap up to
  config.MATCH_YEARS_GAP_OK counts for nothing, from MATCH_YEARS_GAP_NOT_ELIGIBLE not eligible, in between
  at most Long shot (settings.toml, [match_labels]); to check when the profile does not give its years;
- degree: a must condition "degree" above the highest degree of the profile: not eligible, to check with
  "or equivalent" or an alternative of a level the profile has;
- seniority: a position senior or higher (senior, lead, principal, staff, head of) stated in a condition
  whose quote names that level, or the words senior, sr, principal, head of in the title: not eligible;
- work permit: asked while the profile has none: not eligible;
- nationality, student status: to check (the code cannot compare a list of states or an enrolment).
A nice requirement is never a condition, except the level of the position.
"""
import re

from pydantic import BaseModel

from job_watch import config
from job_watch.matching.profile import Facts
from job_watch.matching.requirements import Requirement
from job_watch.text import fold

MAX_QUOTE_SHOWN = 120
DEGREE_RANK = {"secondary": 1, "bachelor": 2, "master": 3, "doctorate": 4}
PROFILE_DEGREES = {"secondaire": "secondary", "bachelor": "bachelor", "master": "master", "doctorat": "doctorate"}
# Words that name a degree of a level, in an alternative given by the ad (EN, FR, DE)
_DEGREE_WORDS = {"secondary": ("cfc", "efz", "maturite", "matura", "high school", "apprenticeship", "apprentissage",
                               "lehre", "secondary"),
                 "bachelor": ("bachelor", "licence", "bsc", "hes", "fachhochschule", "fh")}
_EQUIVALENT = re.compile(r"\b(equivalent\w*|equivalence|gleichwertig\w*|aquivalent\w*|comparable)\b")
# A condition "seniority" is not eligible only when its quote names one of these levels
_SENIOR_LEVELS = re.compile(r"\b(senior|sr|lead|principal|staff|head of)\b")
# The title alone: the unambiguous words only ("lead" and "staff" have other meanings in a title)
_SENIOR_TITLE = re.compile(r"\b(senior|sr|principal|head of)\b")
# A professional context in an experience requirement: projects and courses cannot cover it
PROFESSIONAL = re.compile(r"\b(production|professional|professionally|commercial|industry|industrial|corporate|"
                          r"in a company|professionnel(?:le)?s?|en entreprise|en production|industriel(?:le)?|"
                          r"berufserfahrung|beruflich\w*|produktiv\w*)\b", re.IGNORECASE)


def professional(requirement: Requirement) -> bool:
    """An experience requirement whose quote or label names a professional context."""
    return requirement.category == "experience" and bool(
        PROFESSIONAL.search(requirement.quote) or PROFESSIONAL.search(requirement.label))


class Eligibility(BaseModel):
    excluded: list[str] = []            # not eligible, each reason with its quote
    capped: list[str] = []              # at most Long shot (a gap of years), each reason with its quote
    to_check: list[str] = []            # not settled by the code


def _quoted(reason: str, quote: str) -> str:
    quote = " ".join(quote.split())
    shown = quote if len(quote) <= MAX_QUOTE_SHOWN else quote[:MAX_QUOTE_SHOWN - 1].rstrip() + "…"
    return f'{reason}: "{shown}"'


def unquoted(reason: str) -> str:
    """A reason without the quote of the ad that _quoted added (a short summary); other reasons unchanged."""
    head, quoted, tail = reason.rpartition(': "')
    return head if quoted and tail.endswith('"') else reason


def _words(text: str, words: tuple[str, ...]) -> bool:
    folded = fold(text, spaces=True)
    return any(re.search(rf"\b{re.escape(word)}\b", folded) for word in words)


def _years(r: Requirement, facts: Facts, found: Eligibility) -> None:
    """The gap between the years asked and the years of the profile (config.MATCH_YEARS_GAP_*)."""
    have = facts.years_after_degree if r.after_degree else facts.total_years
    what = "experience after the degree" if r.after_degree else "total experience"
    if have is None:
        found.to_check.append(_quoted(f"{r.min_years} years asked, {what} not given in the profile", r.quote))
        return
    gap = r.min_years - have
    if gap <= config.MATCH_YEARS_GAP_OK:
        return
    reason = f"{r.min_years} years asked, {have:g} of {what} in the profile (gap {gap:g})"
    if gap >= config.MATCH_YEARS_GAP_NOT_ELIGIBLE:
        found.excluded.append(_quoted(reason, r.quote))
    else:
        found.capped.append(_quoted(reason + ": at most Long shot", r.quote))


def _degree(r: Requirement, facts: Facts, found: Eligibility) -> None:
    mine = PROFILE_DEGREES.get(facts.degree or "")
    if mine is None:
        found.to_check.append(_quoted(f"{r.degree} degree asked, highest degree not given in the profile", r.quote))
        return
    if DEGREE_RANK[mine] >= DEGREE_RANK[r.degree]:
        return
    reason = f"{r.degree} degree asked, {facts.degree} in the profile"
    lower = [level for level, rank in DEGREE_RANK.items() if rank <= DEGREE_RANK[mine]]
    alternative = any(_words(option, _DEGREE_WORDS.get(level, (level,))) for option in r.options for level in lower)
    equivalent = (any(fold(option, spaces=True) == "equivalent" for option in r.options)
                  or bool(_EQUIVALENT.search(fold(r.quote))))
    if equivalent or alternative:
        found.to_check.append(_quoted(reason + (" (or equivalent)" if equivalent else " (alternatives)"), r.quote))
    else:
        found.excluded.append(_quoted(reason, r.quote))


def check(requirements: list[Requirement], facts: Facts, title: str = "") -> Eligibility:
    """The eligibility of one offer: its requirements (title: the title of the offer) against the facts."""
    found = Eligibility()
    for r in requirements:
        if r.condition == "seniority":
            if _SENIOR_LEVELS.search(fold(r.quote)):
                found.excluded.append(_quoted("senior position", r.quote))
            else:
                found.to_check.append(_quoted("level of the position", r.quote))
        if r.kind != "must":
            continue
        if r.min_years is not None:
            _years(r, facts, found)
        if r.condition == "degree" and r.degree:
            _degree(r, facts, found)
        elif r.condition == "work_permit":
            if facts.work_permit is None:
                found.to_check.append(_quoted("work permit asked, not given in the profile", r.quote))
            elif facts.work_permit == "aucune":
                found.excluded.append(_quoted("work permit asked, none in the profile", r.quote))
        elif r.condition == "nationality":
            mine = facts.nationalities or []
            if not any(_words(r.quote, (fold(name, spaces=True),)) for name in mine):
                found.to_check.append(_quoted("nationality asked" + ("" if mine else ", not given in the profile"),
                                              r.quote))
        elif r.condition == "student" and facts.student is not True:
            found.to_check.append(_quoted("students only?", r.quote))
    if title and not any(e.startswith("senior position") for e in found.excluded) \
            and _SENIOR_TITLE.search(fold(title)) and "junior" not in fold(title):
        found.excluded.append(_quoted("senior position (title)", title))
    return found
