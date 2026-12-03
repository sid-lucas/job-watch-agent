"""Everything of the cover letter that depends on its language, one entry per language in LANGUAGES.

The logic of the letter (application/letter.py) never names a language: adding English is adding an
entry here ("en": template "LETTER_en.typ", English months...), nothing else. The salutation is
written in the template itself (always neutral: "Madame, Monsieur,").
The language used is config.LETTER_LANGUAGE; another value than a key of LANGUAGES stops the program.
The rules of the prompts are in English (letter_public.py, letter_texts.py); what depends on the
language is here: the language to write in, style notes, fictitious examples (checked by the tests
against the same checks as the real texts), the words the checks look for.
"""
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from job_watch import config


class PublicExample(BaseModel):
    """A fictitious example of the public prompt (the ad only): the ad and the answer expected."""
    ad: str
    answer: dict


class BridgeExample(BaseModel):
    """A fictitious example of the bridge sentence: the sentences chosen, the job, the answer expected."""
    job: str
    requirements: str
    sentences: str
    answer: dict


class LetterLanguage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    code: str
    template: str                           # file name of the template in config.TEMPLATES_DIR
    months: tuple[str, ...] = Field(min_length=12, max_length=12)
    date_pattern: str                       # {day} {month} {year}
    first_day: str                          # how the first day of a month is written ("1er")
    default_employer_phrase: str            # when companies gives none for the company
    reference_pattern: str                  # around the reference of the ad, with its leading space: {reference}
    # A text still refused after the new calls: this mark, bold and red, in its place ({name})
    missing_text: str
    text_names: dict[str, str]              # tag -> name of the text in the mark
    # Prompts of the texts written by the models
    writing_language: str                   # "French"
    style: str                              # style notes for that language
    public_examples: tuple[PublicExample, ...]
    bridge_examples: tuple[BridgeExample, ...]
    # Checks of the texts written by the models (whole words, case and accents ignored)
    forbidden_phrases: tuple[str, ...]      # empty formulas, flattery, negative wording on what is missing
    mastery_words: tuple[str, ...]          # refused in the bridge sentence (it states no level)
    contribution_forbidden: tuple[str, ...]  # claims refused in the bridge sentence (the candidate is junior)
    # Bridge sentence: administrative facts (they are in the fixed part of the letter) and words of a
    # current situation the model cannot know, refused by the code
    administrative_words: tuple[str, ...]
    bridge_forbidden: tuple[str, ...]
    # Public texts (the ad only): the model knows nothing of the candidate, so these never talk about
    # the candidate; they are written in the language of the letter, the quotes stay in the sources
    public_forbidden: tuple[str, ...]
    foreign_words: tuple[str, ...]          # common words of other languages, refused when written in lowercase
    # Terms counted as the same tool or technology by the check against invention
    equivalent_terms: tuple[tuple[str, ...], ...]

    def format_date(self, day: date) -> str:
        number = self.first_day if day.day == 1 else str(day.day)
        return self.date_pattern.format(day=number, month=self.months[day.month - 1], year=day.year)


_FR_AD = ("Clinique Exemple, Sion. Ingénieur système junior (80-100 %). Vous administrez nos serveurs Linux et "
          "automatisez les déploiements avec Ansible. Vous participez au projet de migration vers le cloud. "
          "Profil : formation en informatique, Linux, scripts Bash ou Python ; des notions de cloud sont un atout. "
          "Réf. IS-2031")

LANGUAGES = {
    "fr": LetterLanguage(
        code="fr",
        template="LETTER.typ",
        months=("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                "novembre", "décembre"),
        date_pattern="{day} {month} {year}",
        first_day="1er",
        default_employer_phrase="votre entreprise",
        reference_pattern=" (réf. {reference})",
        missing_text="[À RÉDIGER : {name}]",
        text_names={"COMPANY_PARAGRAPH": "paragraphe entreprise", "BRIDGE_SENTENCE": "phrase de liaison",
                    "GROWTH_SENTENCE": "phrase envie d'apprendre"},
        writing_language="French",
        style=("natural French at C1 level, simple sentences, first person (je), vouvoiement for the company "
               "(vous, votre). Concrete facts, no flattery, no empty formulas, no negative wording about what "
               "the candidate lacks. Plain text: no Markdown, no lists, no line breaks."),
        public_examples=(PublicExample(
            ad=_FR_AD,
            answer={
                "reference": {"quote": "Réf. IS-2031", "value": "IS-2031"},
                "company_paragraph": {
                    "ad_quotes": ["Vous administrez nos serveurs Linux et automatisez les déploiements avec Ansible",
                                  "Vous participez au projet de migration vers le cloud"],
                    "research_quotes": [],
                    "text": ("Votre annonce décrit un poste concret : administrer des serveurs Linux, automatiser "
                             "les déploiements avec Ansible et participer au projet de migration vers le cloud. Ce "
                             "mélange d'exploitation et de projet correspond au travail que je recherche. Dans une "
                             "clinique, des systèmes fiables comptent chaque jour, et cette responsabilité me motive.")},
                "growth_sentence": {
                    "ad_quotes": ["automatisez les déploiements avec Ansible",
                                  "Vous participez au projet de migration vers le cloud"],
                    "text": ("J'aimerais apprendre Ansible et progresser sur le cloud en participant à votre projet "
                             "de migration.")},
            }),),
        bridge_examples=(BridgeExample(
            job="Ingénieur système junior (80-100 %) @ Clinique Exemple",
            requirements="Linux\nScripting (Bash | Python)",
            sentences=("Depuis 2024, j'administre des serveurs Linux comme technicien système.\n"
                       "J'écris des scripts de sauvegarde en Bash pour automatiser les tâches répétitives."),
            answer={"text": ("Cette pratique de l'exploitation Linux et de l'automatisation me permettrait de "
                             "prendre en charge rapidement une partie de vos serveurs.")}),),
        forbidden_phrases=("je n'ai pas", "je n'ai aucune", "malgré mon manque", "malgré mon peu", "bien que je n'aie",
                           "passionné", "passionnée", "passion", "dynamique", "n'hésitez pas", "je me permets",
                           "prestigieuse", "prestigieux", "leader", "motivé et rigoureux"),
        mastery_words=("maîtrise", "maîtriser", "maîtrisé", "maîtrisée", "expert", "experte", "expertise",
                       "spécialiste", "solide expérience", "solides connaissances", "excellente connaissance",
                       "parfaitement", "chevronné", "confirmé", "confirmée"),
        contribution_forbidden=("expertise", "expert", "experte", "spécialiste"),
        administrative_words=("permis", "nationalité", "nationalite", "autorisation de travail", "disponible",
                              "disponibilité", "taux", "salaire", "prétentions", "temps partiel", "plein temps"),
        bridge_forbidden=("actuellement", "en ce moment", "aujourd'hui"),
        public_forbidden=("mes compétences", "mon expérience", "mon profil", "correspond exactement",
                          "mes connaissances", "mon parcours", "mes acquis"),
        # Common English words that are not French words too ("on", "a", "an", "as", "in" are left out)
        foreign_words=("the", "and", "of", "to", "with", "where", "for", "is", "are", "our", "your", "we", "you",
                       "will", "this", "that", "from", "by", "build", "join", "help", "about", "which", "who",
                       "their", "have", "has", "be", "team", "work", "skills", "experience", "looking", "what",
                       "how", "it", "at"),
        equivalent_terms=(("IA", "AI", "intelligence artificielle", "artificial intelligence"),
                          ("ML", "machine learning", "apprentissage automatique"),
                          ("LLM", "large language model", "grand modèle de langage")),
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
