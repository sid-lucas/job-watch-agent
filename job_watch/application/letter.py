"""Step 3, brick 2: the cover letter of one offer, from the Typst template of the letter language.

Local only, as the CV: every model call goes through llm.local_call on MATCH_CHAIN, and the template
is read by catalog.read_letter_template, which checks that chain first.

Tags filled by the code, without any model (this module, so far):
- {{DATE}}: today, in the format of the language;
- {{JOB_TITLE}}: the title of the offer;
- {{JOB_REFERENCE}}: the reference of the ad in the pattern of the language, empty when none;
- {{EMPLOYER_PHRASE}}: "employer_phrase" of the company in COMPANIES, else the default of the language;
- {{MOBILITY_CLAUSE}}: LETTER_MOBILITY_TEXT of the language when the place of the offer is known and
  none of LETTER_NO_MOBILITY_PLACES (case and accents ignored, whole words); else empty;
- {{RECIPIENT_LINES}}: the company, its "address" lines in COMPANIES, then the contact of the ad;
- {{SALUTATION}}: "<civility> <last name>" only when the ad writes the civility of the contact
  (Mme, M., Madame, Monsieur...): never guessed from a first name; else the default of the language.
Every value is plain text made safe for Typst (document.typst_text): text from the web cannot run
Typst code nor change the layout.
"""
from datetime import date
import re
import unicodedata

from pydantic import BaseModel

from job_watch import config
from job_watch.application.document import typst_lines, typst_text
from job_watch.application.letter_lang import LetterLanguage
from job_watch.offers.criteria import Company

CODE_TAGS = ("RECIPIENT_LINES", "DATE", "JOB_TITLE", "JOB_REFERENCE", "SALUTATION", "EMPLOYER_PHRASE",
             "MOBILITY_CLAUSE")
MODEL_TAGS = ("COMPANY_PARAGRAPH", "CONTRIBUTION_PARAGRAPH", "GROWTH_SENTENCE")
LETTER_TAGS = CODE_TAGS + MODEL_TAGS

# Civility as an ad writes it (French, English, German, Italian), folded -> "f" or "m"
_CIVILITIES = {"madame": "f", "mme": "f", "mrs": "f", "ms": "f", "miss": "f", "frau": "f", "signora": "f",
               "monsieur": "m", "m": "m", "mr": "m", "herr": "m", "signor": "m", "sig": "m"}


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).casefold().split())


class Contact(BaseModel):
    """The person named by the ad to write to (checked against the ad before it gets here)."""
    name: str                   # as written in the ad ("Anne Dupont")
    last_name: str = ""         # for the salutation ("Dupont")
    civility: str = ""          # as written in the ad ("Mme", "Monsieur"), empty when the ad writes none
    function: str = ""          # as written in the ad ("Responsable RH")


def gender(civility: str) -> str | None:
    """"f" or "m" from a civility written in the ad ("Mme", "M.", "Herr"); None for anything else."""
    return _CIVILITIES.get(_fold(civility).strip(" ."))


def salutation(contact: Contact | None, language: LetterLanguage) -> str:
    """"Madame Dupont" when the ad gives the civility and the last name of the contact, else the default."""
    if contact and contact.last_name.strip() and gender(contact.civility):
        return f"{language.civilities[gender(contact.civility)]} {contact.last_name.strip()}"
    return language.default_salutation


def company_settings(name: str) -> Company:
    """The COMPANIES entry of the company of the offer, by name or alias (case and accents ignored)."""
    wanted = _fold(name)
    for key, company in config.SETTINGS.companies.items():
        if wanted in {_fold(n) for n in (key, *company.aliases)}:
            return company
    return Company()


def recipient_lines(offer: dict, contact: Contact | None, language: LetterLanguage) -> list[str]:
    """The company, its address lines (COMPANIES), then the contact of the ad and its function."""
    lines = [offer["company"], *company_settings(offer["company"]).address]
    if contact and contact.name.strip():
        kind = gender(contact.civility)
        lines.append(f"{language.civilities[kind]} {contact.name.strip()}" if kind else contact.name.strip())
        if contact.function.strip():
            lines.append(contact.function.strip())
    return lines


def employer_phrase(offer: dict, language: LetterLanguage) -> str:
    return company_settings(offer["company"]).employer_phrase.get(language.code) or language.default_employer_phrase


def _place_known(location: str | None) -> bool:
    return bool(location and location.strip() and _fold(location) != "unknown")


def mobility_clause(location: str | None, language: LetterLanguage) -> str:
    """The mobility sentence of the language when the place of the offer is known and is none of
    LETTER_NO_MOBILITY_PLACES; empty when it is unknown, one of them, or nothing is configured."""
    places, text = config.LETTER_NO_MOBILITY_PLACES, config.LETTER_MOBILITY_TEXT.get(language.code, "")
    if not places or not text or not _place_known(location):
        return ""
    folded = _fold(location)
    near = any(re.search(rf"(?<!\w){re.escape(_fold(place))}(?!\w)", folded) for place in places)
    return "" if near else text


def reference_text(reference: str, language: LetterLanguage) -> str:
    return language.reference_pattern.format(reference=reference.strip()) if reference.strip() else ""


def code_values(offer: dict, language: LetterLanguage, today: date | None = None, contact: Contact | None = None,
                reference: str = "") -> dict[str, str]:
    """The tags filled by the code, as Typst text."""
    return {"RECIPIENT_LINES": typst_lines(recipient_lines(offer, contact, language)),
            "DATE": typst_text(language.format_date(today or date.today())),
            "JOB_TITLE": typst_text(offer["title"]),
            "JOB_REFERENCE": typst_text(reference_text(reference, language)),
            "SALUTATION": typst_text(salutation(contact, language)),
            "EMPLOYER_PHRASE": typst_text(employer_phrase(offer, language)),
            "MOBILITY_CLAUSE": typst_text(mobility_clause(offer.get("location"), language))}
