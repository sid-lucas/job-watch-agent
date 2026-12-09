"""Pre-filter of a listed offer by the code, before any LLM call (settings.toml, [collect]): its location
names another country than the ones of the user, or its title holds a seniority word or another word to
exclude (a doctoral position, an open application...). An empty list in the settings: no filter.
Once the ad text is read (a career-site page, an RSS description), an ad written in a language the user does not
accept is set aside too (ad_language_reason; only German is recognised: is_german_ad).

Country: the location shown in the list is searched for country names (ISO 3166-1, in LANGUAGES), country
codes (ISO alpha-2 and alpha-3, written in capitals) and first-level subdivisions (ISO 3166-2: states,
provinces, cantons; their name, or their code in capitals). A word that may mean several places counts
for each of them ("GE": Georgia, or the canton of Geneva). The offer is set aside only when the location
names a place, and every place it names is outside the countries of the user. A location absent,
unknown or ambiguous ("2 Locations", "Remote", a city alone) is kept: the criteria judge it.
A subdivision name shared by several countries ("Central", "Western") is no clue and is not searched.
"""
import gettext
import re
import unicodedata
from functools import cache

import pycountry

LANGUAGES = ("de", "fr", "it", "es", "pt", "nl")      # besides the English names of ISO 3166
PREFILTERED = "filtered out:"                     # start of the reasons of the pre-filter
COUNTRY = f"{PREFILTERED} country"
SENIORITY = f"{PREFILTERED} seniority"
TITLE_WORDS = f"{PREFILTERED} title words"
AD_LANGUAGE = f"{PREFILTERED} ad language"
# Common German words that are not French or English words (is_german_ad, since 3.0; restored in 3.7.0)
GERMAN_STOPWORDS = {
    "und", "der", "die", "das", "wir", "mit", "für", "bei", "sowie", "deine",
    "dich", "dein", "bist", "oder", "ist", "von", "zu", "auf", "ein", "eine",
}


def fold(text: str) -> str:
    """Lower case, without accents, single spaces."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def country_code(name: str) -> str:
    """ISO alpha-2 code of a country named in the settings (name, official name, ISO code), "" when unknown."""
    try:
        return pycountry.countries.lookup(name.strip()).alpha_2
    except LookupError:
        return ""


def _translations() -> list:
    found = []
    for language in LANGUAGES:
        try:
            found.append(gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=[language]))
        except OSError:
            pass
    return found


@cache
def _places() -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]], re.Pattern]:
    """(folded name -> countries, code in capitals -> countries, pattern of the names)."""
    names: dict[str, set[str]] = {}
    codes: dict[str, set[str]] = {}
    translations = _translations()
    for country in pycountry.countries:
        english = [getattr(country, field, "") for field in ("name", "official_name", "common_name")]
        for text in [*english, *(t.gettext(e) for t in translations for e in english if e)]:
            if text:
                names.setdefault(fold(text), set()).add(country.alpha_2)
        for code in (country.alpha_2, country.alpha_3):
            codes.setdefault(code, set()).add(country.alpha_2)
    subdivision_names: dict[str, set[str]] = {}
    for subdivision in pycountry.subdivisions:
        if getattr(subdivision, "parent_code", None):
            continue                                        # first level only
        codes.setdefault(subdivision.code.partition("-")[2], set()).add(subdivision.country_code)
        for text in re.split(r"\s*/\s*", subdivision.name):
            if len(fold(text)) > 2:
                subdivision_names.setdefault(fold(text), set()).add(subdivision.country_code)
    for name, countries in subdivision_names.items():
        if len(countries) == 1 and name not in names:       # shared by several countries: no clue
            names[name] = countries
    alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    pattern = re.compile(rf"(?<![a-z0-9])(?:{alternatives})(?![a-z0-9])")
    return ({k: frozenset(v) for k, v in names.items()}, {k: frozenset(v) for k, v in codes.items()}, pattern)


def places_named(location: str) -> list[frozenset[str]]:
    """The places a location names, each as the countries it may be in (ISO alpha-2 codes)."""
    names, codes, pattern = _places()
    found = [names[match.group(0)] for match in pattern.finditer(fold(location))]
    found += [codes[token] for token in re.findall(r"(?<![A-Za-z])[A-Z]{2,3}(?![A-Za-z])", location) if token in codes]
    return found


def _countries_named(location: str) -> set[str]:
    """The countries a location names by their own name or ISO code (not by a subdivision)."""
    found = {pycountry.countries.get(alpha_2=code) for code in
             re.findall(r"(?<![A-Za-z])[A-Z]{2}(?![A-Za-z])", location)}
    found |= {pycountry.countries.get(alpha_3=code)
              for code in re.findall(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])", location)}
    return {country.alpha_2 for country in found if country}


def other_country(location: str, countries: list[str]) -> str:
    """The country another than the ones given that the location names (its ISO name), "" when the offer is
    kept: no filter, nothing recognised, or one place that may be in a country given."""
    wanted = {country_code(name) for name in countries} - {""}
    if not wanted or not location:
        return ""
    places = places_named(location)
    if not places or any(place & wanted for place in places):
        return ""
    # The country most places may be in, a country named or coded itself first ("US, CA": the United States,
    # not El Salvador, which has a subdivision "US" too)
    itself = _countries_named(location)
    named = max(sorted(set().union(*places)),
                key=lambda code: (sum(code in place for place in places), code in itself))
    return pycountry.countries.get(alpha_2=named).name


def words_found(text: str, words: list[str]) -> list[str]:
    """The words (or phrases) that the text holds as whole words, any case and accents, in the order given."""
    folded = fold(text)
    return [word for word in words if re.search(rf"(?<![a-z0-9]){re.escape(fold(word))}(?![a-z0-9])", folded)]


def seniority_word(title: str, words: list[str]) -> str:
    """The first of the words (or phrases) that the title holds as a whole word, any case and accents, ""
    when none."""
    return next(iter(words_found(title, words)), "")


def is_german_ad(text: str, threshold: float = 0.08) -> bool:
    """Return True when the text is mostly written in German."""
    words = re.findall(r"\b\w+\b", text.lower())
    if not words:
        return False
    hits = sum(word in GERMAN_STOPWORDS for word in words)
    return hits / len(words) > threshold


def ad_language_reason(text: str, accepted: list[str]) -> str:
    """Why an ad is set aside for its language ("filtered out: ad language (de)"), "" when it is kept: no text,
    no list of accepted languages (no filter), or not written in a language recognised and not accepted."""
    if text and accepted and "de" not in accepted and is_german_ad(text):
        return f"{AD_LANGUAGE} (de)"
    return ""


def prefilter_reason(title: str, location: str, countries: list[str], words: list[str],
                     excluded: list[str] = ()) -> str:
    """Why the code sets a listed offer aside before any LLM call ("filtered out: country (United States)"),
    "" when it is kept. words: seniority words; excluded: other words or phrases of the title to exclude."""
    if country := other_country(location, countries):
        return f"{COUNTRY} ({country})"
    if word := seniority_word(title, words):
        return f"{SENIORITY} ({word})"
    if word := seniority_word(title, list(excluded)):
        return f"{TITLE_WORDS} ({word})"
    return ""
