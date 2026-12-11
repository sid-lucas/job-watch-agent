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
- nationality: met (no reason) when nationality_met() settles it: a group of states (CERN, ITU/UN, EU, EFTA,
  EEA: fixed lists of countries.py) holding a nationality of the profile, a country named held as a
  nationality, or, for a residence or a right to work, as the country of residence or with a Swiss work
  permit for Switzerland; else to check;
- student status: to check (the code cannot compare an enrolment).
A nice requirement is never a condition, except the level of the position.

The facts of the whole ad (requirements.AdFacts, given by the extraction; None for requirements stored
before them: the rules above only):
- not eligible: an off-target role (role_class); a level of the position in config.MATCH_EXCLUDED_SENIORITY
  (senior, lead by default); a PhD required above the degree of the profile (or none given);
- soft blockers: a master's or bachelor's degree required above the degree of the profile (or none given);
  a required language that the languages section of the profile does not list, at any level (no
  languages section: not compared). The degree of the whole ad replaces the degree conditions above;
- the years of professional experience the whole ad requires (min_years_required, with its quote): the rule of
  the years, when above every must number of years of the requirements (a line of years listed as nice while
  the ad requires them);
- several years of experience required without a number (experience_vague, or a must requirement of
  experience whose quote asks for a depth of experience: requirements.deep_experience), and no number of
  years asked, as requirements.vague_experience decides from the quote (never skills, knowledge or wording
  for beginners): general professional experience is the rule of the years as if config.MATCH_VAGUE_YEARS (3)
  were asked ("Several years required"); deep experience on a tool, a technology or a domain is a soft
  blocker when the profile has fewer years ("Strong Kubernetes experience required");
- the degree is the lowest level accepted, read with the degree conditions of the requirements (a lower
  level named by their options, never a school; "or equivalent" or an optional one: not required; a must one
  without an equivalent: required);
- the required languages are groups of alternatives: a group is a soft blocker only when the profile
  lists none of its languages;
- one soft blocker: at most Long shot; Not eligible with a second one, with years asked above the profile
  from config.MATCH_YEARS_ASKED_LONG_SHOT (2), or a match percent under config.MATCH_LONG_SHOT_MIN (settle(),
  once the percent is known).
"""
import re

from pydantic import BaseModel

from job_watch import config
from job_watch.matching import countries
from job_watch.matching.profile import LANGUAGE_NAMES, Facts
from job_watch.matching.requirements import (DEEP_EXPERIENCE, AdFacts, Requirement, VagueExperience,
                                             deep_experience, vague_experience)
from job_watch.text import fold

MAX_QUOTE_SHOWN = 120
DEGREE_RANK = {"secondary": 1, "bachelor": 2, "master": 3, "doctorate": 4}
AD_DEGREES = {"bachelor": "bachelor", "master": "master", "phd": "doctorate"}     # AdFacts.degree -> DEGREE_RANK
PROFILE_DEGREES = {"secondaire": "secondary", "bachelor": "bachelor", "master": "master", "doctorat": "doctorate"}
# Words that name a degree of a level, in an alternative given by the ad (EN, FR, DE). A school or a type of
# school (university, HES, EPF, FH) names where a degree comes from, not its level: "Master (HES, university
# or EPF)" asks for a master
_DEGREE_WORDS = {"secondary": ("cfc", "efz", "maturite", "matura", "high school", "apprenticeship", "apprentissage",
                               "lehre", "secondary"),
                 "bachelor": ("bachelor", "licence", "bsc")}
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


# Words of a nationality condition (EN, FR, DE): a group of states, a residence or a right to work
_CERN = re.compile(r"\bcern\b")
_ASSOCIATE = re.compile(r"\bassocia\w*")
_UN = re.compile(r"\b(united nations|nations unies|vereinte\w* nationen|(un|itu|uno)( |-)member\w*|"
                 r"(of|in) the (un|itu)\b|\bonu\b|\buit\b)")
_ITU = re.compile(r"\b(itu|uit|international telecommunication union|union internationale des telecommunications)\b")
_EU = re.compile(r"\b(eu|ue|european union|union europeenne|europaischen union|eu-\w+)\b")
_EFTA = re.compile(r"\b(efta|aele|association europeenne de libre-echange)\b")
_EEA = re.compile(r"\b(eea|eee|ewr|european economic area|espace economique europeen)\b")
_RIGHT_TO_WORK = re.compile(r"\b(residen\w*|reside\w*|domicil\w*|permits?|visas?|work authori[sz]ation|"
                            r"authori[sz]ed to work|right to work|eligible to work|permis|autorisation de travail|"
                            r"droit de travailler|sejour|bewilligung\w*|arbeitsbewilligung\w*|aufenthalt\w*|"
                            r"wohnsitz\w*|arbeitserlaubnis)\b")


def nationality_met(quote: str, facts: Facts) -> bool:
    """True when the profile meets a nationality condition of the ad, compared in code (countries.py): a
    group of states (CERN, ITU/UN, EU, EFTA, EEA) holding one of its nationalities; or a country the
    quote names, held as a nationality, or, for a residence or a right to work, as the country of
    residence, or Switzerland with a Swiss work permit. False when not met or not known (to check)."""
    text = fold(quote, spaces=True)
    mine = countries.codes(facts.nationalities)
    if facts.work_permit == "nationalité suisse":
        mine |= {"CH"}
    groups = []
    if _CERN.search(text):
        groups.append(countries.CERN_MEMBERS | (countries.CERN_ASSOCIATES if _ASSOCIATE.search(text) else set()))
    if _UN.search(text) or _ITU.search(text):
        groups.append(countries.ITU_MEMBERS if _ITU.search(text) else countries.UN_MEMBERS)
    if _EU.search(text) or _EFTA.search(text) or _EEA.search(text):
        groups.append((countries.EU_MEMBERS if _EU.search(text) else set())
                      | (countries.EFTA_MEMBERS if _EFTA.search(text) else set())
                      | (countries.EEA_MEMBERS if _EEA.search(text) else set()))
    if any(mine & group for group in groups):
        return True
    named = countries.named(quote)
    if mine & named:
        return True
    if not _RIGHT_TO_WORK.search(text):
        return False
    swiss_permit = facts.work_permit not in (None, "aucune")
    return bool(countries.codes(facts.residence) & named) or ("CH" in named and swiss_permit)


def _levels(r: Requirement) -> list[str]:
    """The levels of a degree condition: its degree and the levels named by its options (never a school)."""
    return [r.degree, *(level for level, words in _LEVEL_WORDS.items() if any(_words(option, words) for option in r.options))]


def lowest_degree(r: Requirement) -> str:
    """The lowest level a degree condition accepts: its degree, or a lower level named by one of its options
    ("Bachelor's or master's degree", options bachelor and master, accepts a bachelor even read as master).
    Its quote is not read for levels: "not eligible with only a bachelor's degree" names one it refuses."""
    return min(_levels(r), key=DEGREE_RANK.__getitem__)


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
    """(the level required, as DEGREE_RANK names, "" for none; required) of the degree of the whole ad, read with
    the must degree conditions of its requirements: the highest level among the whole ad (when required) and the
    conditions, each at its lowest level; at most the lowest level of a condition whose options name a lower
    degree ("Bachelor or Master": a bachelor). Not required when a condition accepts an equivalent or is optional.
    A must condition makes the degree required even when the whole ad says not required, and a school is never
    a level ("Master (HES, university or EPF)" is a master)."""
    conditions = [r for r in requirements if r.condition == "degree" and r.degree]
    if any(or_equivalent(r) or r.kind != "must" for r in conditions):
        return "", False
    stated = [AD_DEGREES[ad.degree.level]] if ad.degree.required and ad.degree.level in AD_DEGREES else []
    levels = [*stated, *(lowest_degree(r) for r in conditions)]
    if not levels:
        return "", False
    rank = DEGREE_RANK.__getitem__
    level = max(levels, key=rank)
    alternatives = [lowest_degree(r) for r in conditions if len({*_levels(r)}) > 1]
    return min([level, *alternatives], key=rank), True


def _ad_years(ad: AdFacts | None, requirements: list[Requirement]) -> int | None:
    """The years required by the whole ad (min_years_required) when above every must number of years of the
    requirements (not counted from the degree): those years replace theirs; else None."""
    if ad is None or ad.min_years_required is None:
        return None
    lines = [r.min_years for r in requirements if r.kind == "must" and r.min_years is not None and not r.after_degree]
    return ad.min_years_required if ad.min_years_required > max(lines, default=0) else None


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
    years = _ad_years(ad, requirements)
    if years is not None:
        _years(Requirement(quote=ad.min_years_evidence, kind="must", category="experience", label="Years required",
                           options=[], min_years=years, level=""), facts, found)
    deep = None if ad.experience_vague else deep_experience(requirements)
    if (ad.experience_vague or deep) and ad.min_years_required is None \
            and not any(r.kind == "must" and r.min_years is not None for r in requirements):
        quote = ad.experience_evidence if ad.experience_vague else deep.quote
        kind = vague_experience(quote) if ad.experience_vague else vague_experience(quote, DEEP_EXPERIENCE)
        if kind is not None:
            _vague(kind, quote, facts, found)


def _vague(kind: VagueExperience, quote: str, facts: Facts, found: Eligibility) -> None:
    """Several years asked without a number (requirements.vague_experience), when the profile has fewer than
    config.MATCH_VAGUE_YEARS: general professional experience is the rule of the years with that number
    ("Several years required"); deep experience on a tool or a domain is a soft blocker ("Strong Kubernetes
    experience required"). To check when the profile does not give its years."""
    years = config.MATCH_VAGUE_YEARS
    vague = Requirement(quote=quote, kind="must", category="experience", label="Several years", options=[],
                        min_years=years, level="")
    if kind.kind == "general":
        _years(vague, facts, found, asked="Several years required")
        return
    asked = f"Strong {kind.name} experience required"
    if facts.total_years is None:
        found.to_check.append(_quoted(f"{asked}, total experience not given in the profile", quote))
    elif facts.total_years < years:
        found.soft.append(asked)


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
    ad_years = _ad_years(ad, requirements)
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
        if r.min_years is not None and (ad_years is None or r.after_degree):     # else the years of the whole ad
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
            if not any(_words(r.quote, (fold(name, spaces=True),)) for name in mine) \
                    and not nationality_met(r.quote, facts):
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
