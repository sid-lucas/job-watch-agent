"""The eligibility gate of the matching, decided in code only: the conditions extracted from an ad
(requirements.py: condition, degree, after_degree, min_years) against the facts of the profile
(profile.read_facts). No model reads the facts.

Each condition the profile fails gives one reason, with the quote of the ad:
- not eligible: the profile certainly fails it;
- at most Long shot (capped): the profile falls a little short (2 years of experience asked);
- to check: the code cannot settle it (a fact not given, "or equivalent", an unclear wording, a
  nationality it cannot compare); the label becomes Check.
Rules (the most careful choice when a case is not certain):
- years: a must requirement with min_years, against the experience after the degree (after_degree) or the
  total experience of the profile (projects, internship and thesis count, as the profile says). When the
  profile has fewer years than asked, the number asked decides: from config.MATCH_YEARS_ASKED_NOT_ELIGIBLE
  (3) not eligible, from MATCH_YEARS_ASKED_LONG_SHOT (2) at most Long shot, below nothing (settings.toml,
  [match_labels]); to check when the profile does not give its years;
- degree: a must condition "degree" above the highest degree of the profile: not eligible, to check with
  "or equivalent" or an alternative of a level the profile has;
- seniority: a position senior or higher (senior, lead, principal, staff, head of) stated in a condition
  whose quote names that level, or the words senior, sr, principal, head of in the title: not eligible; a
  level for beginners (junior, entry level, early career, graduate, new grad, intern...) is what the search
  looks for: never a reason; a condition that names no level is to check, unless the level of the whole ad
  (AdFacts.seniority) is known and not excluded;
- work permit: asked while the profile has none: not eligible;
- nationality, student status: to check (the code cannot compare a list of states or an enrolment).
A nice requirement is never a condition, except the level of the position.

The facts of the whole ad (requirements.AdFacts, given by the extraction; None for requirements stored
before them: the rules above only):
- not eligible: an off-target role (role_class); a level of the position in config.MATCH_EXCLUDED_SENIORITY
  (senior, lead by default); a PhD required above the degree of the profile (or none given);
- soft blockers: a master's or bachelor's degree required above the degree of the profile (or none given);
  a required language that the languages section of the profile does not list, at any level (no
  languages section: not compared). The degree of the whole ad replaces the degree conditions above;
- several years of experience required without a number (experience_vague), and no number of years asked:
  the rule of the years as if config.MATCH_VAGUE_YEARS (3) were asked ("Several years required");
- the degree is the lowest level accepted, read with the degree conditions of the requirements (a lower
  level named by their options; "or equivalent" or an optional one: not required);
- the required languages are groups of alternatives: a group is a soft blocker only when the profile
  lists none of its languages;
- one soft blocker: at most Long shot; Not eligible with a second one, with years asked above the profile
  from config.MATCH_YEARS_ASKED_LONG_SHOT (2), or a match percent under config.MATCH_LONG_SHOT_MIN (settle(),
  once the percent is known).
"""
import re

from pydantic import BaseModel

from job_watch import config
from job_watch.matching.profile import LANGUAGE_NAMES, Facts
from job_watch.matching.requirements import AdFacts, Requirement
from job_watch.text import fold

MAX_QUOTE_SHOWN = 120
DEGREE_RANK = {"secondary": 1, "bachelor": 2, "master": 3, "doctorate": 4}
AD_DEGREES = {"bachelor": "bachelor", "master": "master", "phd": "doctorate"}     # AdFacts.degree -> DEGREE_RANK
PROFILE_DEGREES = {"secondaire": "secondary", "bachelor": "bachelor", "master": "master", "doctorat": "doctorate"}
# Words that name a degree of a level, in an alternative given by the ad (EN, FR, DE)
_DEGREE_WORDS = {"secondary": ("cfc", "efz", "maturite", "matura", "high school", "apprenticeship", "apprentissage",
                               "lehre", "secondary"),
                 "bachelor": ("bachelor", "licence", "bsc", "hes", "fachhochschule", "fh")}
# Every level named in a quote or an option of a degree condition: the lowest one is the level accepted
_LEVEL_WORDS = {**_DEGREE_WORDS, "master": ("master", "masters", "msc", "m sc", "mas"),
                "doctorate": ("phd", "ph d", "doctorate", "doctorat", "doktor", "doctoral")}
_EQUIVALENT = re.compile(r"\b(equivalent\w*|equivalence|gleichwertig\w*|aquivalent\w*|comparable)\b")
# A condition "seniority" is not eligible only when its quote names one of these levels
_SENIOR_LEVELS = re.compile(r"\b(senior|sr|lead|principal|staff|head of)\b")
# A level for beginners, in a condition "seniority" (EN, FR, DE, IT): never a reason
_JUNIOR_LEVELS = re.compile(r"\b(junior|jr|entry[ -]?level|early[ -]?career|graduates?|new[ -]?grads?|"
                            r"recent[ -]?grads?|interns?|internships?|trainees?|apprentices?|stagiaires?|debutants?|"
                            r"jeunes? diplomes?|praktik\w*|berufseinsteiger\w*|absolvent\w*|werkstudent\w*|"
                            r"neolaureat\w*|tirocin\w*|stagist\w*)\b")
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
    soft: list[str] = []                # soft blockers ("Master required", "German required"), settled by settle()
    soft_languages: list[str] = []      # the ISO codes of the required languages among them
    years_asked: float = 0.0            # the most years asked above the profile that count, 0 without them


def _quoted(reason: str, quote: str) -> str:
    quote = " ".join(quote.split())
    if not quote:
        return reason
    shown = quote if len(quote) <= MAX_QUOTE_SHOWN else quote[:MAX_QUOTE_SHOWN - 1].rstrip() + "…"
    return f'{reason}: "{shown}"'


def unquoted(reason: str) -> str:
    """A reason without the quote of the ad that _quoted added (a short summary); other reasons unchanged."""
    head, quoted, tail = reason.rpartition(': "')
    return head if quoted and tail.endswith('"') else reason


def _words(text: str, words: tuple[str, ...]) -> bool:
    folded = fold(text, spaces=True)
    return any(re.search(rf"\b{re.escape(word)}\b", folded) for word in words)


def years_words(years: float) -> str:
    return f"{years:g} year{'' if years == 1 else 's'} required"


def _years(r: Requirement, facts: Facts, found: Eligibility, asked: str = "") -> None:
    """The years asked, when the profile has fewer (config.MATCH_YEARS_ASKED_*): from NOT_ELIGIBLE not
    eligible, from LONG_SHOT at most Long shot, below nothing. asked: how the years are said ("3 years
    required" by default)."""
    have = facts.years_after_degree if r.after_degree else facts.total_years
    what = "experience after the degree" if r.after_degree else "total experience"
    asked = asked or years_words(r.min_years)
    if have is None:
        found.to_check.append(_quoted(f"{asked}, {what} not given in the profile", r.quote))
        return
    if have >= r.min_years or r.min_years < config.MATCH_YEARS_ASKED_LONG_SHOT:
        return
    found.years_asked = max(found.years_asked, r.min_years)
    if r.min_years >= config.MATCH_YEARS_ASKED_NOT_ELIGIBLE:
        found.excluded.append(_quoted(asked, r.quote))
    else:
        found.capped.append(_quoted(f"{asked} (long shot)", r.quote))


def lowest_degree(r: Requirement) -> str:
    """The lowest level a degree condition accepts: its degree, or a lower level named by one of its options
    ("Bachelor's or master's degree", options bachelor and master, accepts a bachelor even read as master).
    Its quote is not read for levels: "not eligible with only a bachelor's degree" names one it refuses."""
    named = [level for level, words in _LEVEL_WORDS.items() if any(_words(option, words) for option in r.options)]
    return min([r.degree, *named], key=DEGREE_RANK.__getitem__)


def or_equivalent(r: Requirement) -> bool:
    """A requirement that accepts an equivalent ("or equivalent experience")."""
    return any(fold(option, spaces=True) == "equivalent" for option in r.options) or bool(_EQUIVALENT.search(fold(r.quote)))


def _degree(r: Requirement, facts: Facts, found: Eligibility) -> None:
    mine = PROFILE_DEGREES.get(facts.degree or "")
    asked = lowest_degree(r)
    if mine is None:
        found.to_check.append(_quoted(f"{asked} degree asked, highest degree not given in the profile", r.quote))
        return
    if DEGREE_RANK[mine] >= DEGREE_RANK[asked]:
        return
    r = r.model_copy(update={"degree": asked})
    reason = f"{r.degree} degree asked, {facts.degree} in the profile"
    lower = [level for level, rank in DEGREE_RANK.items() if rank <= DEGREE_RANK[mine]]
    alternative = any(_words(option, _DEGREE_WORDS.get(level, (level,))) for option in r.options for level in lower)
    equivalent = or_equivalent(r)
    if equivalent or alternative:
        found.to_check.append(_quoted(reason + (" (or equivalent)" if equivalent else " (alternatives)"), r.quote))
    else:
        found.excluded.append(_quoted(reason, r.quote))


def _ad_degree(ad: AdFacts, requirements: list[Requirement]) -> tuple[str, bool]:
    """(the lowest level accepted, as DEGREE_RANK names, "" for none; required) of the degree of the whole ad,
    read with the degree conditions of its requirements: the lowest level any of them accepts, and not
    required when one accepts an equivalent or is optional."""
    conditions = [r for r in requirements if r.condition == "degree" and r.degree]
    if not ad.degree.required or ad.degree.level not in AD_DEGREES:
        return "", False
    if any(or_equivalent(r) or r.kind != "must" for r in conditions):
        return "", False
    levels = [AD_DEGREES[ad.degree.level], *(lowest_degree(r) for r in conditions)]
    return min(levels, key=DEGREE_RANK.__getitem__), True


def _whole_ad(ad: AdFacts, facts: Facts, found: Eligibility, requirements: list[Requirement]) -> None:
    """The facts of the whole ad against the facts of the profile: not eligible, or soft blockers. An
    off-target role, a senior or lead level and vague years come with their quote of the ad (check_facts)."""
    if ad.role_class == "off_target":
        found.excluded.append(_quoted("Off-target role", ad.role_evidence))
    if ad.seniority in config.MATCH_EXCLUDED_SENIORITY and not any(e.startswith("senior position")
                                                                     for e in found.excluded):
        found.excluded.append(_quoted(f"{ad.seniority.capitalize()} role", ad.seniority_evidence))
    level, required = _ad_degree(ad, requirements)
    if required:
        mine = PROFILE_DEGREES.get(facts.degree or "")
        if mine is None or DEGREE_RANK[mine] < DEGREE_RANK[level]:
            word = {"doctorate": "PhD", "master": "Master", "bachelor": "Bachelor"}.get(level, level.capitalize())
            (found.excluded if level == "doctorate" else found.soft).append(f"{word} required")
    if facts.languages is not None:
        for group in ad.required_languages:
            if not any(code in facts.languages for code in group):
                names = [LANGUAGE_NAMES.get(code, code.upper()) for code in group]
                found.soft.append(f"{names[0]} required" if len(names) == 1 else f"One of {', '.join(names)} required")
                found.soft_languages.extend(group)
    if ad.experience_vague and not any(r.kind == "must" and r.min_years is not None for r in requirements):
        years = config.MATCH_VAGUE_YEARS
        vague = Requirement(quote=ad.experience_evidence, kind="must", category="experience", label="Several years",
                            options=[], min_years=years, level="")
        _years(vague, facts, found, asked="Several years required")


def settle(found: Eligibility, percent: float) -> Eligibility:
    """The soft blockers settled, once the match percent is known: one alone is at most Long shot; two, one
    with years asked above the profile (from MATCH_YEARS_ASKED_LONG_SHOT), or one under MATCH_LONG_SHOT_MIN
    are Not eligible."""
    if not found.soft:
        return found
    first = found.soft[0]
    if len(found.soft) >= 2:
        reason = f"{', '.join(found.soft)} (soft blockers)"
    elif found.years_asked >= config.MATCH_YEARS_ASKED_LONG_SHOT:
        reason = f"{first}, and {years_words(found.years_asked)}"
    elif percent < config.MATCH_LONG_SHOT_MIN:
        reason = f"{first}, and a match under {config.MATCH_LONG_SHOT_MIN:g}%"
    else:
        return found.model_copy(update={"capped": [*found.capped, f"{first} (long shot)"]})
    return found.model_copy(update={"excluded": [*found.excluded, reason]})


def check(requirements: list[Requirement], facts: Facts, title: str = "", ad: AdFacts | None = None) -> Eligibility:
    """The eligibility of one offer: its requirements (title: the title of the offer) and the facts of its
    whole ad (None: stored before them) against the facts of the profile; the soft blockers are settled by
    settle()."""
    found = Eligibility()
    for r in requirements:
        if r.condition == "seniority":
            quote = fold(r.quote)
            if _JUNIOR_LEVELS.search(quote):
                pass                                    # a level for beginners: what the search looks for
            elif _SENIOR_LEVELS.search(quote):
                found.excluded.append(_quoted("senior position", r.quote))
            elif ad is None or ad.seniority == "unknown":
                found.to_check.append(_quoted("level of the position", r.quote))
        if r.kind != "must":
            continue
        if r.min_years is not None:
            _years(r, facts, found)
        if r.condition == "degree" and r.degree and ad is None:     # else the degree of the whole ad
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
    if ad is not None:
        _whole_ad(ad, facts, found, requirements)
    return found
