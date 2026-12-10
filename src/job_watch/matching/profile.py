"""The candidate profile (config.PROFILE_PATH, Markdown): personal data, read only at run time.

The only reader of the file. It checks the matching chain first: the profile is never read while
a cloud model could receive it. Also read here by the code, never by the LLM:
- the numbered lines of the profile (L1, L2..., each with the title of its section): the LLM answers
  with line ids, the code reads the lines itself, so a proof cannot be paraphrased;
- the level of a line for a requirement ([Pro], [Projet], [Labo], [Cours], [En cours], and the marks
  "(ancien)": practised years ago, "(léger)": used only a little);
- the level of a language (CEFR, and the usual words);
- the facts of the summary section ("0. Résumé"): lines "- Key : value" of known keys (FACT_KEYS: total
  experience, experience after the degree, highest degree, its year, work permit, nationalities, country of
  residence (optional), student, driving licences), each with a fixed format; job-watch doctor names a line that cannot be read;
- the languages listed in the languages section ("Langues"), as ISO codes (LANGUAGE_CODES), for the
  languages an ad requires.
Format of the profile: sections "## N. Title" (see examples/profile_example.md of the package,
copied by job-watch init to data/personal/profile.md of the job-watch folder).
"""
import hashlib
import re

from pydantic import BaseModel

from job_watch import config, paths
from job_watch.llm import local_models
from job_watch.offers.criteria import _normal
from job_watch.text import fold

LEVELS = ("Pro", "Projet", "Labo", "Cours", "En cours")
# Levels that cap a must requirement at "partial": theory only, still learning
WEAK_LEVELS = ("Cours", "En cours")
_OLD = "(ancien)"
_LIGHT = "(léger)"
_SEGMENT = re.compile(r"(.*?)\[(pro|projet|labo|cours|en cours)\]((?:\s*\((?:ancien|léger)\))*)")
# Words of a requirement label that do not name the skill itself
_STOP_WORDS = {"experience", "knowledge", "skills", "skill", "years", "year", "with", "and", "in", "of", "the",
               "or", "de", "et", "en", "des", "la", "le", "du", "un", "une", "strong", "good", "basic"}

# Language levels: CEFR A1 < A2 < B1 < B2 < C1 < C2, a native language above C2
CEFR = ("A1", "A2", "B1", "B2", "C1", "C2")
NATIVE = 7
_LANGUAGE_WORDS = {"langue maternelle": NATIVE, "maternelle": NATIVE, "native": NATIVE, "mother tongue": NATIVE,
                   "muttersprache": NATIVE, "bilingue": NATIVE, "bilingual": NATIVE,
                   "courant": 5, "fluent": 5, "fluently": 5, "fließend": 5, "verhandlungssicher": 5,
                   "intermédiaire": 3, "intermediate": 3,
                   "notions": 2, "basic": 2, "grundkenntnisse": 2,
                   "débutant": 1, "beginner": 1}


def read_profile() -> str:
    """Text of the profile; stops the program if MATCH_CHAIN holds a cloud model or the file is missing."""
    local_models(config.MATCH_CHAIN)
    if not config.PROFILE_PATH.is_file():
        raise SystemExit(f"Missing profile: {paths.shown(config.PROFILE_PATH)}. Run `job-watch init` to get an example "
                         f"to fill in (it never overwrites a file).")
    return config.PROFILE_PATH.read_text(encoding="utf-8")


def profile_id(profile: str) -> str:
    """Fingerprint of the profile: stored answers given on another profile are asked again."""
    return hashlib.sha256(profile.encode()).hexdigest()[:12]


def section_key(title: str) -> str:
    """Name of a section to compare: number, accents and case dropped ("0. Résumé" -> "resume")."""
    title = re.sub(r"^\s*\d+[.)]?\s*", "", title)
    return fold(title, spaces=True)


class ProfileLine(BaseModel):
    id: str             # "L12"
    section: str        # title of its section, as written ("2. Expérience professionnelle")
    text: str


def profile_lines(profile: str) -> list[ProfileLine]:
    """Every line of the profile with content, numbered, with the title of its section. Section
    headings ("## N. Title") and table separators are not lines; sub-headings ("### ...") are."""
    found, section = [], ""
    for raw in profile.splitlines():
        text = raw.strip()
        heading = re.match(r"(#+)\s*(.*)", text)
        if not text or (heading and len(heading.group(1)) <= 2):
            if heading and len(heading.group(1)) == 2:
                section = heading.group(2).strip()
            continue
        if re.fullmatch(r"\|?[\s:|-]+\|?", text):
            continue
        found.append(ProfileLine(id=f"L{len(found) + 1}", section=section, text=text))
    return found


def numbered(lines: list[ProfileLine]) -> str:
    """The profile as sent to the local model: one line per id, with its section."""
    return "\n".join(f"{line.id} [{line.section}] {line.text}" for line in lines)


class Level(BaseModel):
    level: str | None = None        # one of LEVELS, None when unknown
    old: bool = False               # "(ancien)": practised several years ago
    light: bool = False             # "(léger)": used only a little
    untagged: bool = False          # the line has no level tag at all
    others: list[str] = []          # the tags of a line with several, none naming the requirement

    @property
    def faint(self) -> bool:
        """Old or light: treated alike (a must is capped at partial)."""
        return self.old or self.light

    def text(self) -> str:
        marks = [f"[{self.level}]" if self.level else "", _OLD if self.old else "", _LIGHT if self.light else ""]
        return " ".join(filter(None, marks)) or "-"

    def rank(self) -> tuple[bool, float]:
        """Higher is stronger: neither old nor light first, then Pro > Projet > Labo > unknown > Cours > En cours."""
        order = {"Pro": 5, "Projet": 4, "Labo": 3, None: 2.5, "Cours": 2, "En cours": 1}
        return not self.faint, order[self.level]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]{2,}", _normal(text)) if w not in _STOP_WORDS}


def _tag(found: str) -> str:
    """The name of a level tag found in a normalized line ("en cours" -> "En cours")."""
    return next(name for name in LEVELS if name.casefold() == found)


def line_level(text: str, names: list[str]) -> Level:
    """Level of a line of the profile for a requirement named by `names` (label, option). A line with
    one level tag: that tag. With several ("Python [Pro], Java [Cours] (ancien)"): the tag of the
    part that names the requirement; none named: unknown, with the tags of the line (others). No tag at
    all: untagged. "(ancien)" and "(léger)" count right after their tag only."""
    normal = _normal(text)
    segments = [(m.group(1), m.group(2), m.group(3) or "") for m in _SEGMENT.finditer(normal)]
    if not segments:
        return Level(old=_OLD in normal, light=_LIGHT in normal, untagged=True)
    if len(segments) > 1:
        wanted = set().union(*(_words(name) for name in names)) if names else set()
        overlap = [(len(wanted & _words(part)), number) for number, (part, _, _) in enumerate(segments)]
        best, number = max(overlap, key=lambda item: (item[0], -item[1]))
        if not best:
            return Level(others=list(dict.fromkeys(_tag(tag) for _, tag, _ in segments)))
        segments = [segments[number]]
    _, tag, marks = segments[0]
    return Level(level=_tag(tag), old=_OLD in marks,
                 light=_LIGHT in marks)


def language_level(text: str) -> int | None:
    """Level of a language, 1 (A1) to 6 (C2), 7 for a native language; None when not stated.
    A table row of the Langues section is read in its level column (the second one)."""
    cells = [cell.strip() for cell in text.strip().strip("|").split("|")]
    if len(cells) >= 2 and text.strip().startswith("|"):
        text = cells[1]
    normal = _normal(text)
    code = re.search(r"\b([abc][12])\b", normal)
    if code:
        return CEFR.index(code.group(1).upper()) + 1
    words = [(len(word), value) for word, value in _LANGUAGE_WORDS.items() if re.search(rf"\b{word}\b", normal)]
    return max(words)[1] if words else None


# Names of a language (FR, EN, DE, IT; accents and case dropped) -> its ISO 639-1 code; and the code -> its
# English name, as said to the user ("German required")
LANGUAGE_CODES = {name: code for code, names in {
    "fr": ("francais", "french", "franzosisch", "francese"), "en": ("anglais", "english", "englisch", "inglese"),
    "de": ("allemand", "german", "deutsch", "tedesco", "suisse allemand", "schweizerdeutsch", "swiss german"),
    "it": ("italien", "italian", "italienisch", "italiano"), "es": ("espagnol", "spanish", "spanisch", "spagnolo"),
    "pt": ("portugais", "portuguese", "portugiesisch", "portoghese"), "nl": ("neerlandais", "dutch", "niederlandisch"),
    "rm": ("romanche", "romansh", "romanisch"), "ar": ("arabe", "arabic", "arabisch"),
    "zh": ("chinois", "chinese", "chinesisch", "mandarin"), "ru": ("russe", "russian", "russisch"),
    "ja": ("japonais", "japanese", "japanisch"), "pl": ("polonais", "polish", "polnisch"),
    "tr": ("turc", "turkish", "turkisch")}.items() for name in names}
LANGUAGE_NAMES = {"fr": "French", "en": "English", "de": "German", "it": "Italian", "es": "Spanish", "pt": "Portuguese",
                  "nl": "Dutch", "rm": "Romansh", "ar": "Arabic", "zh": "Chinese", "ru": "Russian", "ja": "Japanese",
                  "pl": "Polish", "tr": "Turkish"}
LANGUAGE_SECTIONS = ("langues", "languages", "sprachen", "lingue")


def language_code(name: str) -> str:
    """The ISO code of a language named in a line or a label ("Anglais", "German"), "" when unknown."""
    return LANGUAGE_CODES.get(fold(re.sub(r"\(.*?\)", " ", name), spaces=True).strip(), "")


def profile_languages(profile: str) -> list[str] | None:
    """The ISO codes of the languages listed in the languages section of the profile, at any level (the
    first cell of a table row, or the start of a line: "Anglais : C1"); None without such a section."""
    lines = [line for line in profile_lines(profile) if section_key(line.section) in LANGUAGE_SECTIONS]
    if not lines:
        return None
    found = []
    for line in lines:
        text = line.text.strip()
        first = text.strip("|").split("|")[0] if text.startswith("|") else re.split(r"[:–—(-]", text.lstrip("-*• "))[0]
        code = language_code(first)
        if code and code not in found:
            found.append(code)
    return found


def language_name(level: int | None) -> str:
    return "-" if level is None else "native" if level == NATIVE else CEFR[level - 1]


# Facts of the summary ("0. Résumé"): lines "- Key : value", read by the code only (never by a model), for
# the conditions of an ad that the code checks itself. Other lines of the summary are free text.
DEGREES = ("secondaire", "bachelor", "master", "doctorat")             # lowest first
WORK_PERMITS = ("nationalité suisse", "permis C", "permis B", "permis G", "permis L", "aucune")
YES_NO = {"oui": True, "non": False}
# field -> the key as written in the profile
FACT_KEYS = {"total_years": "Expérience totale", "years_after_degree": "Expérience après diplôme",
             "degree": "Diplôme le plus élevé", "degree_year": "Année du diplôme",
             "work_permit": "Autorisation de travail", "nationalities": "Nationalités",
             "residence": "Pays de résidence", "student": "Étudiant", "driving_licences": "Permis de conduire"}
OPTIONAL_FACTS = ("residence",)          # not named by job-watch doctor when missing
_YEARS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:ans?|years?)\b")
_LICENCE = re.compile(r"[a-z][a-z0-9]{0,2}")
_NAME = re.compile(r"[^\W\d_][^\W\d_' -]*")


class Facts(BaseModel):
    """The facts given in the summary; None when a fact is not given or not readable."""
    total_years: float | None = None
    years_after_degree: float | None = None
    degree: str | None = None               # one of DEGREES
    degree_year: int | None = None
    work_permit: str | None = None          # one of WORK_PERMITS
    nationalities: list[str] | None = None  # lower case, accents kept
    residence: list[str] | None = None      # countries of residence, lower case, accents kept (optional)
    student: bool | None = None
    driving_licences: list[str] | None = None   # categories ("B", "A1"), empty for "aucun"
    languages: list[str] | None = None      # ISO codes of the languages section, None without it


def _choice(value: str, choices: tuple[str, ...]) -> str | None:
    """The choice a value names (case and accents ignored, a note in parentheses allowed), else None."""
    base = fold(re.sub(r"\(.*?\)", " ", value), spaces=True)
    return next((choice for choice in choices if fold(choice, spaces=True) == base), None)


def _fact(field: str, value: str):
    """The value of one fact, or a ValueError with what is expected."""
    folded = fold(value, spaces=True)
    if field in ("total_years", "years_after_degree"):
        number = _YEARS.search(folded)
        if not number:
            raise ValueError("expected a number of years (\"2 ans\", \"1,5 an\")")
        return float(number.group(1).replace(",", "."))
    if field == "degree":
        found = _choice(value, DEGREES)
        if found is None:
            raise ValueError(f"expected {', '.join(DEGREES[:-1])} or {DEGREES[-1]}")
        return found
    if field == "degree_year":
        if not re.fullmatch(r"(19|20)\d\d", folded):
            raise ValueError("expected a year (\"2025\")")
        return int(folded)
    if field == "work_permit":
        found = _choice(value, WORK_PERMITS)
        if found is None:
            raise ValueError(f"expected {', '.join(WORK_PERMITS[:-1])} or {WORK_PERMITS[-1]}")
        return found
    if field == "student":
        if folded not in YES_NO:
            raise ValueError("expected oui or non")
        return YES_NO[folded]
    names = [name.strip() for name in folded.split(",")]
    if field == "driving_licences":
        if folded == "aucun":
            return []
        if not all(_LICENCE.fullmatch(name) for name in names):
            raise ValueError("expected categories separated by commas (\"B\", \"A1, B\") or aucun")
        return [name.upper() for name in names]
    names = [" ".join(name.split()).casefold() for name in value.split(",")]        # nationalities, residence
    if not all(_NAME.fullmatch(name) for name in names):
        example = '"Suisse", "Suisse, France"' if field == "residence" else '"suisse", "suisse, française"'
        raise ValueError(f"expected names separated by commas ({example})")
    return names


def read_facts(profile: str) -> tuple[Facts, list[str]]:
    """The facts of the summary, and one problem per line of a known key that cannot be read (its id, its
    text, what is expected) or that repeats a key. A line of another key is free text."""
    fields = {fold(key, spaces=True): field for field, key in FACT_KEYS.items()}
    found, problems = {}, []
    for line in profile_lines(profile):
        if section_key(line.section) != "resume" or ":" not in line.text:
            continue
        key, value = line.text.split(":", 1)
        field = fields.get(fold(key.strip(" -*•_"), spaces=True))
        if field is None:
            continue
        if field in found:
            problems.append(f'{line.id} "{line.text}": {FACT_KEYS[field]} given twice, the first one is kept')
            continue
        try:
            found[field] = _fact(field, value.strip(" *_"))
        except ValueError as error:
            problems.append(f'{line.id} "{line.text}": {error}')
    return Facts(**found, languages=profile_languages(profile)), problems


def missing_facts(facts: Facts) -> list[str]:
    """The keys of the facts not given (or not readable), as written in the profile; optional ones apart."""
    return [key for field, key in FACT_KEYS.items() if getattr(facts, field) is None and field not in OPTIONAL_FACTS]


def check_profile() -> tuple[str, list[str], list[str]] | None:
    """For job-watch doctor: (the profile file as shown, the lines of facts that cannot be read, the facts
    not given); None when the file is missing. Stops the program if MATCH_CHAIN holds a cloud model."""
    local_models(config.MATCH_CHAIN)
    if not config.PROFILE_PATH.is_file():
        return None
    facts, problems = read_facts(config.PROFILE_PATH.read_text(encoding="utf-8"))
    return paths.shown(config.PROFILE_PATH), problems, missing_facts(facts)


def total_years(profile: str) -> float | None:
    """Total experience in years: the fact "Expérience totale" of the summary; None when absent."""
    return read_facts(profile)[0].total_years
