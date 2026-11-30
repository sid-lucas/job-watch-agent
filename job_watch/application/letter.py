"""Step 3, brick 2: the cover letter of one offer, from the Typst template of the letter language.

Local only, as the CV: every model call goes through llm.local_call on MATCH_CHAIN, and the template
is read by catalog.read_letter_template, which checks that chain first.

Tags filled by the code, without any model (this module, so far):
- {{RECIPIENT_LINES}}: the company, then its "address" lines in COMPANIES when given;
- {{DATE}}: today, in the format of the language;
- {{JOB_TITLE}}: the title of the offer;
- {{JOB_REFERENCE}}: the reference of the ad in the pattern of the language, empty when none;
- {{EMPLOYER_PHRASE}}: "employer_phrase" of the company in COMPANIES, else the default of the language.
The salutation is written in the template, always neutral; no contact of the ad is used.
Every value is plain text made safe for Typst (document.typst_text): text from the web cannot run
Typst code nor change the layout.
"""
from datetime import date
import unicodedata

from job_watch import config
from job_watch.application.document import typst_lines, typst_text
from job_watch.application.letter_lang import LetterLanguage
from job_watch.offers.criteria import Company

CODE_TAGS = ("RECIPIENT_LINES", "DATE", "JOB_TITLE", "JOB_REFERENCE", "EMPLOYER_PHRASE")
MODEL_TAGS = ("COMPANY_PARAGRAPH", "CONTRIBUTION_PARAGRAPH", "GROWTH_SENTENCE")
LETTER_TAGS = CODE_TAGS + MODEL_TAGS


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).casefold().split())


def company_settings(name: str) -> Company:
    """The COMPANIES entry of the company of the offer, by name or alias (case and accents ignored)."""
    wanted = _fold(name)
    for key, company in config.SETTINGS.companies.items():
        if wanted in {_fold(n) for n in (key, *company.aliases)}:
            return company
    return Company()


def recipient_lines(offer: dict) -> list[str]:
    """The company, then its address lines (COMPANIES) when given."""
    return [offer["company"], *company_settings(offer["company"]).address]


def employer_phrase(offer: dict, language: LetterLanguage) -> str:
    return company_settings(offer["company"]).employer_phrase.get(language.code) or language.default_employer_phrase


def reference_text(reference: str, language: LetterLanguage) -> str:
    return language.reference_pattern.format(reference=reference.strip()) if reference.strip() else ""


def code_values(offer: dict, language: LetterLanguage, today: date | None = None, reference: str = "") -> dict[str, str]:
    """The tags filled by the code, as Typst text."""
    return {"RECIPIENT_LINES": typst_lines(recipient_lines(offer)),
            "DATE": typst_text(language.format_date(today or date.today())),
            "JOB_TITLE": typst_text(offer["title"]),
            "JOB_REFERENCE": typst_text(reference_text(reference, language)),
            "EMPLOYER_PHRASE": typst_text(employer_phrase(offer, language))}
