"""Everything of the cover letter that depends on its language, one entry per language in LANGUAGES.

The logic of the letter (application/letter.py) never names a language: adding English is adding an
entry here ("en": template "LETTER_en.typ", English months, "Dear Sir or Madam"...), nothing else.
The language used is config.LETTER_LANGUAGE; another value than a key of LANGUAGES stops the program.
The instructions and examples of the prompt come with the paragraphs written by the model.
"""
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from job_watch import config


class LetterLanguage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    code: str
    template: str                           # file name of the template in config.TEMPLATES_DIR
    months: tuple[str, ...] = Field(min_length=12, max_length=12)
    date_pattern: str                       # {day} {month} {year}
    first_day: str                          # how the first day of a month is written ("1er")
    default_salutation: str                 # when the ad names no contact with a civility; no final comma
    civilities: dict[str, str]              # "f" / "m" -> word before the last name ("Madame")
    default_employer_phrase: str            # when COMPANIES gives none for the company
    reference_pattern: str                  # around the reference of the ad: {reference}
    # Checks of the paragraphs written by the model (whole words, case and accents ignored)
    forbidden_phrases: tuple[str, ...]      # empty formulas, flattery, negative wording on what is missing
    mastery_words: tuple[str, ...]          # refused when a paragraph relies on a weak line of the profile

    def format_date(self, day: date) -> str:
        number = self.first_day if day.day == 1 else str(day.day)
        return self.date_pattern.format(day=number, month=self.months[day.month - 1], year=day.year)


LANGUAGES = {
    "fr": LetterLanguage(
        code="fr",
        template="LETTER.typ",
        months=("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                "novembre", "décembre"),
        date_pattern="{day} {month} {year}",
        first_day="1er",
        default_salutation="Madame, Monsieur",
        civilities={"f": "Madame", "m": "Monsieur"},
        default_employer_phrase="votre entreprise",
        reference_pattern="(réf. {reference})",
        forbidden_phrases=("je n'ai pas", "je n'ai aucune", "malgré mon manque", "malgré mon peu", "bien que je n'aie",
                           "passionné", "passionnée", "passion", "dynamique", "n'hésitez pas", "je me permets",
                           "prestigieuse", "prestigieux", "leader", "motivé et rigoureux"),
        mastery_words=("maîtrise", "maîtriser", "maîtrisé", "maîtrisée", "expert", "experte", "expertise",
                       "solide expérience", "solides connaissances", "excellente connaissance", "parfaitement",
                       "chevronné", "confirmé", "confirmée"),
    ),
}


def letter_language(code: str | None = None) -> LetterLanguage:
    """The entry of config.LETTER_LANGUAGE (or `code`); an unsupported language stops the program."""
    code = config.LETTER_LANGUAGE if code is None else code
    if code not in LANGUAGES:
        raise SystemExit(f"LETTER_LANGUAGE {code!r} is not supported (supported: {', '.join(LANGUAGES)}); "
                         f"a language is added in job_watch/application/letter_lang.py")
    return LANGUAGES[code]


def letter_template_path(language: LetterLanguage) -> Path:
    """The template of the language, in the templates folder (personal data: read by catalog.py)."""
    return config.TEMPLATES_DIR / language.template
