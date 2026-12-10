"""Criteria of the user (criteria.toml): plain questions answered by the LLM, and generic checks done by code.

    {"ask": "Is the job located outside Switzerland?", "reject": True}
    {"ask": "Is the job in Geneva?", "points": 15, "group": "location"}
    {"type": "company_tier", "tier": "top", "points": 20, "group": "company"}

Each criterion either rejects the offer ("reject": True) or gives points ("points": N). Criteria
sharing a "group" are exclusive: only the best "yes" of the group counts. "absence": True marks a
question answered by the absence of something in the ad (no quote can prove it).

This module validates the settings when the program starts, with messages that name the criterion.
It also scores one offer: the answers of the LLM (yes / no / unknown, with a quote of the ad) are
checked in code (a "yes" needs its quote in the text), then any reject criterion answered yes
rejects the offer; otherwise the score is the sum of the points of the "yes" criteria, the best one
per group. Unknown never rejects and never gives points.
"""
import hashlib
import re
import unicodedata
from datetime import date
from typing import Annotated, Literal

from pydantic import (BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError, field_validator,
                      model_validator)
from job_watch.text import fold

MAX_PROFILE_CHARS = 1000    # a short context for the LLM, never a CV
MAX_LABEL_CHARS = 50        # name of a criterion in the reasons shown
MAX_EVIDENCE_CHARS = 150    # quote shown in a reason

# Domains of the triage (offers/triage.py), a closed list with what the LLM is told about each one.
# General, never the user's preferences: kept_domains in criteria.toml chooses among them.

# Domains (closed list) with what the LLM is told about each one
DOMAINS = {
    "Technology/IT": "software, IT infrastructure, cloud, network, cybersecurity, data, AI, IT support "
                "(developer, sysadmin, SOC analyst, data engineer, IT project manager)",
    "Engineering & R&D (non-IT)": "engineering and technicians outside IT: mechanical, electrical, "
                                  "microtechnology, chemistry, research labs, quality engineering, maintenance",
    "Finance, banking & accounting": "banking, investment, wealth management, accounting, audit, controlling, "
                                     "non-IT risk and compliance",
    "Sales, marketing & communication": "sales, client advisors in shops, marketing, communication, events, "
                                        "public relations",
    "HR, legal & administration": "human resources, legal, administration, assistants, procurement, facilities",
    "Operations, production & logistics": "production, watchmaking, manufacturing, logistics, supply chain, "
                                          "warehouse, operations, catering",
    "Healthcare & humanitarian": "medical and health roles, humanitarian delegates and field roles",
    "Security & safety (physical)": "guards, physical security, safety at work, building security, fire safety",
    "Education & training": "teachers, trainers, apprentices' coaches, academic positions",
    "Other": "the title gives no clue at all",
}


class _Effect(BaseModel):
    """What a "yes" does: reject the offer, or give points (within a group, if any)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reject: Literal[True] | None = None
    points: int | None = None
    group: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def one_effect(self):
        if (self.reject is None) == (self.points is None):
            raise ValueError('give either "reject": True or "points": N (exactly one of them)')
        if self.points == 0:
            raise ValueError('"points" must not be 0')
        if self.reject and self.group is not None:
            raise ValueError('"group" only applies to criteria with "points"')
        return self


def cut_between_words(text: str, limit: int) -> str:
    """The text, or its start cut between two words with "…" (at most limit + 1 characters)."""
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


class Criterion(_Effect):
    """A question answered by the LLM with yes / no / unknown and a quote of the ad."""
    ask: str = Field(min_length=1)
    label: str | None = Field(default=None, min_length=1, max_length=MAX_LABEL_CHARS)   # shown instead of the question
    absence: bool = False       # "yes" accepted without a quote, only when the full ad was read
    # A question on a number of years ("at least 4 years of experience"): its "yes" is kept only when
    # the quote states a number of years of at least this; None: read from the question itself
    min_years: int | None = Field(default=None, ge=1, le=50)

    @property
    def years(self) -> int | None:
        """The number of years the question asks for: min_years, else read from the question."""
        return self.min_years if self.min_years is not None else years_asked(self.ask)

    @property
    def short(self) -> str:
        """Name shown with a reason: the label, else the question cut."""
        if self.label:
            return self.label
        if len(self.ask) <= MAX_LABEL_CHARS:
            return self.ask
        return cut_between_words(self.ask, MAX_LABEL_CHARS)

    @model_validator(mode="after")
    def absence_gives_points(self):
        if self.absence and self.reject:
            raise ValueError('"absence" only applies to criteria with "points" (an absence never rejects)')
        return self


class CompanyTier(_Effect):
    """The company of the offer is one of the companies of this tier (name or alias, whole names)."""
    type: Literal["company_tier"]
    tier: str = Field(min_length=1)


class PostedOlderThan(_Effect):
    """The offer was published more than this number of days ago."""
    type: Literal["posted_older_than_days"]
    days: int = Field(gt=0)


CodeCriterion = Annotated[CompanyTier | PostedOlderThan, Field(discriminator="type")]
CODE_TYPES = ("company_tier", "posted_older_than_days")

class Company(BaseModel):
    """One company of companies (criteria.toml): a target whose career site is read (registry)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    tier: str | None = Field(default=None, min_length=1)    # used by "company_tier" code criteria
    aliases: list[Annotated[str, Field(min_length=1)]] = []  # other names of the same company, searched once
    context: str = ""                                       # a few words for the page judge (shared names)
    address: list[Annotated[str, Field(min_length=1)]] = []  # postal address, one line each (cover letter)
    # Words for the company in the cover letter, by letter language ({"fr": "votre banque"})
    employer_phrase: dict[Annotated[str, Field(min_length=1)], Annotated[str, Field(min_length=1)]] = {}


class RssFeed(BaseModel):
    """One RSS feed of job offers. triage: the domain triage runs on its new offers (False for a feed
    that only lists jobs of the kept domains, e.g. an IT job board: the criteria decide alone)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1)         # stored as the source of its offers
    url: str = Field(pattern=r"^https?://\S+$")
    triage: bool


Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Signals(BaseModel):
    """[signals] of criteria.toml: words or phrases that raise (positive: in the title or the ad) or lower
    (negative: in the title only) the fit of the role, found in code (whole words, any case and accents;
    matching/compare.py)."""
    model_config = ConfigDict(extra="forbid")
    positive: list[Phrase] = []
    negative: list[Phrase] = []


class Role(BaseModel):
    """One role of [roles]: its name and a few words that describe it (for the extraction of step 2)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1)
    description: str = ""


class Roles(BaseModel):
    """[roles] of criteria.toml: the roles looked for first (target), accepted (secondary) and never (excluded).
    Their names are sent with the public ad to the extraction of the requirements, which gives the class of
    the role (matching/requirements.py: role_class)."""
    model_config = ConfigDict(extra="forbid")
    target: list[Role] = []
    secondary: list[Role] = []
    excluded: list[Role] = []


class Settings(BaseModel):
    """profile, criteria, code_criteria, kept_domains, rss_feeds, companies, signals and roles of criteria.toml,
    validated together."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    profile: str = Field(min_length=1, max_length=MAX_PROFILE_CHARS)
    criteria: list[Criterion] = Field(min_length=1)
    code_criteria: list[CodeCriterion] = []
    kept_domains: list[str] = Field(min_length=1)
    rss_feeds: list[RssFeed] = []
    companies: dict[Annotated[str, Field(min_length=1)], Company] = {}
    signals: Signals = Signals()
    roles: Roles = Roles()

    def company(self, name: str) -> Company:
        """Settings of a company by its name (empty when it is not in companies)."""
        return self.companies.get(name) or Company()

    def tier_names(self, tier: str) -> list[str]:
        """Names and aliases of the companies of a tier."""
        return [n for name, c in self.companies.items() if c.tier == tier for n in (name, *c.aliases)]

    @field_validator("companies")
    @classmethod
    def one_name_per_company(cls, companies: dict[str, Company]) -> dict[str, Company]:
        seen: dict[str, str] = {}
        for name, company in companies.items():
            for other in (name, *company.aliases):
                key = other.strip().casefold()
                if key in seen and seen[key] != name:
                    raise ValueError(f"{other!r} names two companies: {seen[key]!r} and {name!r}")
                seen[key] = name
        return companies

    @model_validator(mode="after")
    def tiers_exist(self):
        tiers = {c.tier for c in self.companies.values() if c.tier}
        for criterion in self.code_criteria:
            if isinstance(criterion, CompanyTier) and criterion.tier not in tiers:
                raise ValueError(f'code_criteria: no company of companies has the tier {criterion.tier!r} '
                                 f'(tiers: {", ".join(sorted(tiers)) or "none"})')
        return self

    @field_validator("rss_feeds")
    @classmethod
    def distinct_feed_names(cls, feeds: list[RssFeed]) -> list[RssFeed]:
        names = [f.name.casefold() for f in feeds]
        if len(set(names)) != len(names):
            raise ValueError("two feeds have the same name")
        if "career_site" in names:
            raise ValueError('"career_site" is the source name of career-site offers')
        return feeds

    @field_validator("kept_domains")
    @classmethod
    def known_domains(cls, domains: list[str]) -> list[str]:
        unknown = [d for d in domains if d not in DOMAINS]
        if unknown:
            raise ValueError(f"unknown domains {unknown} (known: {', '.join(DOMAINS)})")
        return list(dict.fromkeys(domains))

    @property
    def questions_id(self) -> str:
        """Short fingerprint of the questions: stored answers are reused only for the same questions."""
        return hashlib.sha256("\n".join(c.ask for c in self.criteria).encode()).hexdigest()[:12]

    @field_validator("criteria")
    @classmethod
    def distinct_questions(cls, criteria: list[Criterion]) -> list[Criterion]:
        asks = [c.ask.strip().casefold() for c in criteria]
        repeated = sorted({c.ask.strip() for c in criteria if asks.count(c.ask.strip().casefold()) > 1})
        if repeated:
            raise ValueError(f"the same question is asked twice: {repeated}")
        return criteria


def _where(location: tuple, raw: dict, file_name: str) -> str:
    """'criteria[3] ("Is it an internship?")' for an error location such as ('criteria', 3, 'points')."""
    if not location:
        return file_name
    name = str(location[0])
    if location[0] == "companies" and len(location) >= 2:
        return f"{name}[{location[1]!r}]"
    if location[0] in ("signals", "roles") and len(location) >= 2:      # a table of lists: "signals.positive[0]"
        index = location[2] if len(location) >= 3 and isinstance(location[2], int) else None
        return f"{name}.{location[1]}" + (f"[{index}]" if index is not None else "")
    if len(location) < 2 or not isinstance(location[1], int):
        return name
    index = location[1]
    try:
        item = raw[location[0]][index]
    except (IndexError, KeyError, TypeError):
        item = None
    label = item.get("ask") or item.get("type") or item.get("name") if isinstance(item, dict) else None
    return f"{name}[{index}]" + (f" ({str(label)[:60]!r})" if label else "")


def load_settings(profile, criteria, code_criteria, kept_domains, rss_feeds=(), companies=None,
                  file_name: str = "criteria.toml", signals=None, roles=None) -> Settings:
    """Validate the settings; raise SystemExit with one clear line per problem."""
    raw = {"profile": profile, "criteria": criteria, "code_criteria": code_criteria, "kept_domains": kept_domains,
           "rss_feeds": list(rss_feeds) if isinstance(rss_feeds, (list, tuple)) else rss_feeds,
           "companies": {} if companies is None else companies, "signals": signals or {}, "roles": roles or {}}
    try:
        return TypeAdapter(Settings).validate_python(raw)
    except ValidationError as error:
        lines = []
        for problem in error.errors():
            location = problem["loc"]
            # The union of code criteria adds the "type" tag to the location: not useful to the user
            nested = location[:1] in (("signals",), ("roles",)) and len(location) >= 3 and isinstance(location[2], int)
            field = [str(part) for part in location[3 if nested else 2:] if part not in CODE_TYPES]
            message = problem["msg"].removeprefix("Value error, ")
            kind = problem["type"]
            if kind == "extra_forbidden":
                message = "unknown key (typo?)"
            elif kind == "missing":
                message = "missing key"
            elif kind in ("union_tag_invalid", "union_tag_not_found"):
                message = f'missing or unknown "type" (known: {", ".join(CODE_TYPES)})'
            lines.append(f"- {_where(location, raw, file_name)}{' ' + '.'.join(field) if field else ''}: {message}")
        raise SystemExit(f"Invalid {file_name}:\n" + "\n".join(lines)) from None


# ---------- score of one offer, from the answers of the LLM (checked here) and the code criteria ----------

AnswerValue = Literal["yes", "no", "unknown"]
MIN_QUOTE_CHARS = 3         # shorter quotes ("a", "IT") would be found in almost any text
MAX_QUOTE_CHARS = 300       # a quote is a short piece of evidence, not a copy of the ad


class Answer(BaseModel):
    """One answer of the LLM, as received (untrusted): checked by check_answers()."""
    id: str                 # "c1", "c2"... in the order of criteria
    answer: AnswerValue
    quote: str = ""


class CheckedAnswer(BaseModel):
    """The answer to one criterion after the checks of the code."""
    ask: str
    answer: AnswerValue     # "yes" only with a quote found in the text (or a valid absence)
    quote: str              # the quote of the LLM, kept even when it was not found (to inspect)
    quote_found: bool
    note: str = ""          # why the code turned a "yes" into "unknown" (shown in the run journal)


class Verdict(BaseModel):
    status: Literal["new", "rejected"]  # "new": kept
    score: int
    reasons: list[str]      # criteria that counted, with points and evidence; or "rejected: <criterion> | <evidence>"


def criterion_id(index: int) -> str:
    return f"c{index + 1}"


# Before quotes are compared: Markdown emphasis and code marks dropped, typographic apostrophes and
# quotation marks made plain (French guillemets without their inner spaces). No fuzzy match: what is
# left must be the same, word for word.
_QUOTE_MARKS = str.maketrans({"*": None, "_": None, "`": None, "’": "'", "‘": "'", "ʼ": "'",
                              "«": '"', "»": '"', "“": '"', "”": '"', "„": '"'})


def _normal(text: str) -> str:
    """Text compared for quotes: Unicode compatibility form, Markdown marks dropped, apostrophes and
    quotation marks unified, case folded, whitespace collapsed."""
    text = re.sub(r"\s*»", "»", re.sub(r"«\s*", "«", unicodedata.normalize("NFKC", text or "")))
    return " ".join(text.translate(_QUOTE_MARKS).casefold().split())


def quote_in(quote: str, text: str) -> bool:
    """True when the quote appears in the text (case and whitespace ignored), within the size limits."""
    quote = _normal(quote)
    return MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS and quote in _normal(text)


# Numbers of years in a quote: digits or words (EN, FR, DE, IT), alone or in a range ("5 to 8", "8-12",
# "3+"), a few words before a word for years. General vocabulary, never a word of one site.
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
    "douze": 12, "quinze": 15, "vingt": 20,
    "ein": 1, "eine": 1, "einem": 1, "zwei": 2, "drei": 3, "vier": 4, "funf": 5, "sechs": 6, "sieben": 7, "acht": 8,
    "neun": 9, "zehn": 10, "zwolf": 12,
    "uno": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10,
}
_YEAR_WORD = re.compile(r"^(?:years?|yrs?|ans|annees?|jahren?|jahre|anni|anno)$")
# "5+ of hands-on experience" (the word for years left out by the ad): a number a few words before a word
# for experience counts too
_EXPERIENCE_WORD = re.compile(r"^(?:experiences?|erfahrung|berufserfahrung|esperienza|esperienze)$")
_NUMBER = re.compile(r"^(\d{1,2})\+?$")
YEARS_LOOK_BACK = 5         # words before a word for years where its numbers are read


def _words(text: str) -> list[str]:
    return re.findall(r"\d{1,2}\+?|[a-z]+", fold(text))


def _number(word: str) -> int | None:
    found = _NUMBER.match(word)
    return int(found.group(1)) if found else NUMBER_WORDS.get(word)


def years_in(quote: str) -> list[int]:
    """The numbers of years a quote states ("5 to 8 years" -> [5, 8], "au moins cinq ans" -> [5],
    "5+ of hands-on experience" -> [5], "several years" -> [])."""
    words, found = _words(quote), []
    for index, word in enumerate(words):
        if _YEAR_WORD.match(word) or _EXPERIENCE_WORD.match(word):
            found += [n for w in words[max(0, index - YEARS_LOOK_BACK):index] if (n := _number(w)) is not None]
    return found


_YEARS_ASKED = re.compile(r"(?:at least|minimum(?: of)?|au moins|minimum de|mindestens|almeno)\s+(\w+)\+?\s+"
                          r"(?:years?|ans|annees?|jahren?|jahre|anni)\b|\b(\d{1,2})\+\s+(?:years?|ans|jahre)\b")


def years_asked(question: str) -> int | None:
    """The number of years a question asks for ("at least 4 years", "au moins 4 ans", "4+ years")."""
    found = _YEARS_ASKED.search(fold(question))
    return _number(found.group(1) or found.group(2)) if found else None


def check_answers(settings: Settings, answers: list[Answer], text: str, detail_read: bool) -> list[CheckedAnswer]:
    """One checked answer per criterion, in the order of criteria.

    Unknown ids are ignored, the first answer per id wins, a criterion without answer is unknown.
    A "yes" needs a quote found in the text, else it becomes unknown. An "absence" criterion is a
    "yes" without quote only when the full ad was read (detail_read: the page was opened and not
    truncated); a quote it gives must be found too.
    """
    by_id: dict[str, Answer] = {}
    for answer in answers:
        by_id.setdefault(answer.id, answer)
    checked = []
    for index, criterion in enumerate(settings.criteria):
        raw = by_id.get(criterion_id(index))
        value, quote = (raw.answer, raw.quote.strip()) if raw else ("unknown", "")
        found = bool(quote) and quote_in(quote, text)
        note = ""
        if value == "yes":
            if criterion.absence:
                valid = detail_read and (found or not quote)
            else:
                valid = found
            if not valid:
                value = "unknown"
        if value == "yes" and criterion.years and not any(n >= criterion.years for n in years_in(quote)):
            value = "unknown"           # a number of years asked, none as large in the quote
            note = f"{criterion.short}: yes turned to unknown, no {criterion.years}+ years in {quote[:80]!r}"
        checked.append(CheckedAnswer(ask=criterion.ask, answer=value, quote=quote[:MAX_QUOTE_CHARS],
                                     quote_found=found, note=note))
    return checked


def names_in(text: str, names: list[str]) -> str | None:
    """First name found as a whole name in the text (case-insensitive), or None."""
    return next((name for name in names
                 if name.strip() and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text or "", re.IGNORECASE)),
                None)


class _Match(BaseModel):
    """A criterion whose "yes" holds, with what is shown to the user."""
    label: str
    evidence: str
    reject: bool
    points: int
    group: str | None
    absence: bool = False


def _code_matches(settings: Settings, company: str, posted: date | None, today: date) -> list[_Match]:
    matches = []
    for criterion in settings.code_criteria:
        if isinstance(criterion, CompanyTier):
            name = names_in(company, settings.tier_names(criterion.tier))
            label, evidence = f"{criterion.tier} company", name
        else:
            older = posted is not None and (today - posted).days > criterion.days
            label = f"posted over {criterion.days} days ago"
            evidence = posted.isoformat() if older else None
        if evidence:
            matches.append(_Match(label=label, evidence=evidence, reject=bool(criterion.reject),
                                  points=criterion.points or 0, group=criterion.group))
    return matches


def _cut(quote: str) -> str:
    quote = " ".join(quote.split())
    return quote if len(quote) <= MAX_EVIDENCE_CHARS else quote[:MAX_EVIDENCE_CHARS - 1].rstrip() + "…"


def judge(settings: Settings, checked: list[CheckedAnswer], company: str, posted: date | None,
          today: date) -> Verdict:
    """Any reject criterion answered yes rejects the offer. Otherwise score = sum of the points of the
    "yes" criteria, only the best one per group. An absence is contradicted (and dropped) by another
    "yes" of its group: "no experience asked" cannot hold next to "exactly 3 years asked"."""
    matches = [_Match(label=c.short, evidence=_cut(answer.quote) or "absent from the ad", reject=bool(c.reject),
                      points=c.points or 0, group=c.group, absence=c.absence)
               for c, answer in zip(settings.criteria, checked) if answer.answer == "yes"]
    matches += _code_matches(settings, company, posted, today)
    rejected = [m for m in matches if m.reject]
    if rejected:
        return Verdict(status="rejected", score=0,
                       reasons=[f"rejected: {m.label} | {m.evidence!r}" for m in rejected])
    counted = [m for m in matches if m.group is None]
    for group in dict.fromkeys(m.group for m in matches if m.group is not None):
        members = [m for m in matches if m.group == group]
        if any(not m.absence for m in members):
            members = [m for m in members if not m.absence]
        counted.append(max(members, key=lambda m: m.points))
    counted.sort(key=matches.index)         # in the order of the settings
    return Verdict(status="new", score=sum(m.points for m in counted),
                   reasons=[f"{m.label} ({m.points:+d}): {m.evidence!r}" for m in counted])
