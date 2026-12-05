"""Step 3, brick 2: the cover letter of one offer, from the Typst template of the letter language.

Local only, as the CV: every model call goes through llm.local_call on MATCH_CHAIN, and the template
is read by catalog.read_letter_template, which checks that chain first.

Tags filled by the code, without any model (this module, so far):
- {{RECIPIENT_LINES}}: the company, then its "address" lines in companies when given;
- {{DATE}}: today, in the format of the language;
- {{JOB_TITLE}}: the title of the offer;
- {{JOB_REFERENCE}}: the reference of the ad in the pattern of the language, empty when none;
- {{EMPLOYER_PHRASE}}: "employer_phrase" of the company in companies, else the default of the language.
The salutation is written in the template, always neutral; no contact of the ad is used.
Every value is plain text made safe for Typst (document.typst_text): text from the web cannot run
Typst code nor change the layout.

Tags written by the models, checked by the code (letter_texts.py): {{COMPANY_PARAGRAPH}} and
{{GROWTH_SENTENCE}} from the ad only (cloud allowed); {{CONTRIBUTION_PARAGRAPH}}: the "lettre"
sentences of the catalog chosen by the local model, their exact text, then one bridge sentence it
writes. A text still refused is a hole: the mark of the language ("[À RÉDIGER : ...]"), bold and red,
in its place (for the contribution, the bridge sentence only); the PDF is produced and notes.md gives
the reasons and the last refused version. One page: while the PDF has more than LETTER_MAX_PAGES
pages, the chosen sentence ranked last is taken out (down to LETTER_MIN_SENTENCES), then the public
texts are asked again with budgets times LETTER_SHRINK, LETTER_PAGE_RETRIES times at most; then the
letter fails and its files are removed.
Output: LETTER.typ, LETTER.pdf (names of the template) and a "Letter" section of notes.md, in the
folder of the offer shared with the CV.
"""
from collections.abc import Callable
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from job_watch import config
from job_watch.application import document
from job_watch.application.document import (Compiler, DocumentError, copy_assets, fill_tags, output_folder, page_count,
                                             staged, typst_lines, typst_text, update_notes)
from job_watch.application.letter_lang import LetterLanguage, letter_template_path
from job_watch.application.catalog import Catalog
from job_watch.text import fold
from job_watch.application.letter_public import public_texts
from job_watch.application.letter_texts import (BRIDGE, COMPANY, CONTRIBUTION, GROWTH, Contribution, LetterTexts,
                                                ad_text, combine, contribution, ready, without_last_sentence)
from job_watch.matching.compare import Matched
from job_watch.offers.criteria import Company

CODE_TAGS = ("RECIPIENT_LINES", "DATE", "JOB_TITLE", "JOB_REFERENCE", "EMPLOYER_PHRASE")
MODEL_TAGS = ("COMPANY_PARAGRAPH", "CONTRIBUTION_PARAGRAPH", "GROWTH_SENTENCE")
LETTER_TAGS = CODE_TAGS + MODEL_TAGS


def company_settings(name: str) -> Company:
    """The companies entry of the company of the offer, by name or alias (case and accents ignored)."""
    wanted = fold(name, spaces=True)
    for key, company in config.SETTINGS.companies.items():
        if wanted in {fold(n, spaces=True) for n in (key, *company.aliases)}:
            return company
    return Company()


def recipient_lines(offer: dict) -> list[str]:
    """The company, then its address lines (companies) when given."""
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


# ---------- the whole letter ----------

def hole(tag: str, language: LetterLanguage) -> str:
    """The visible mark of a text to write by hand: bold and red, in the language of the letter."""
    mark = typst_text(language.missing_text.format(name=language.text_names[tag]))
    return f'#text(fill: red, weight: "bold")[{mark}]'


def contribution_value(texts: LetterTexts, language: LetterLanguage) -> str:
    """The sentences chosen (their exact text), then the bridge sentence or its mark."""
    bridge = typst_text(texts.texts[BRIDGE]) if BRIDGE in texts.texts else hole(BRIDGE, language)
    return " ".join([*(typst_text(e.letter) for e in texts.chosen), bridge])


def render(template: str, offer: dict, texts: LetterTexts, language: LetterLanguage, today: date | None = None) -> str:
    """The template with every tag filled: code values, accepted texts, a mark for each hole."""
    written = {tag: typst_text(texts.texts[tag]) if tag in texts.texts else hole(tag, language)
               for tag in (COMPANY, GROWTH)}
    written[CONTRIBUTION] = contribution_value(texts, language)
    return fill_tags(template, {**code_values(offer, language, today, texts.reference), **written}, "letter")


def shrink(budgets: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """Word budgets times LETTER_SHRINK (at least 5 words, the minimum never above the maximum)."""
    smaller = {}
    for tag, (low, high) in budgets.items():
        high = max(5, round(high * config.LETTER_SHRINK))
        smaller[tag] = (min(max(1, round(low * config.LETTER_SHRINK)), high), high)
    return smaller


class LetterResult(BaseModel):
    texts: LetterTexts = LetterTexts()
    steps: list[str] = []           # what was done to fit one page, in order, with the pages before it
    pages: int | None = None
    folder: Path | None = None
    failure: str = ""

    @property
    def calls(self) -> int:
        return self.texts.calls


def letter_compiler(typ: Path, pdf: Path) -> None:
    document.typst_compile(typ, pdf, config.TEMPLATES_DIR)


def make_letter(offer: dict, results: list[Matched], catalog: Catalog, template: str, language: LetterLanguage,
                dry_run: bool = False, compile_pdf: Compiler = letter_compiler,
                log: Callable[[str], None] = lambda line: None, today: date | None = None,
                research: list[str] | None = None) -> LetterResult:
    """Write the public texts (the ad only), choose the sentences and write the bridge (local), then
    (unless dry_run) fill the template, compile and keep the letter on one page."""
    try:
        fill_tags(template, {tag: "" for tag in LETTER_TAGS}, "letter")     # the template, before any call
    except DocumentError as error:
        return LetterResult(failure=str(error))
    problem = ready(offer, results, catalog)
    if problem:
        return LetterResult(failure=problem)
    budgets, research = dict(config.LETTER_WORDS), research or []
    public = public_texts(ad_text(offer), research, language, budgets, log)
    part = contribution(offer, results, catalog, language, log) if not public.failure else Contribution()
    attempts = [*public.attempts, *part.attempts]
    result = LetterResult(texts=combine(public, part, attempts))
    if result.texts.failure or dry_run:
        return result.model_copy(update={"failure": result.texts.failure})
    path, shorter = letter_template_path(language), 0
    try:
        folder = output_folder(offer, today)
    except DocumentError as error:
        return result.model_copy(update={"failure": str(error)})
    with staged(folder) as work:                            # in place of the folder only once finished
        while True:
            try:
                copy_assets(work, path)
                typ, pdf = work / path.name, work / path.with_suffix(".pdf").name
                typ.write_text(render(template, offer, result.texts, language, today), encoding="utf-8")
                compile_pdf(typ, pdf)
                pages = page_count(pdf)
            except DocumentError as error:
                return result.model_copy(update={"failure": str(error)})
            result = result.model_copy(update={"pages": pages, "folder": folder})
            if pages <= config.LETTER_MAX_PAGES:
                update_notes(work, notes(offer, result, language))
                return result
            if len(part.chosen) > config.LETTER_MIN_SENTENCES:
                step = f"sentence {part.chosen[-1].id} taken out ({pages} pages)"
                before = len(part.attempts)
                part = without_last_sentence(offer, results, part, language, log)
                attempts += part.attempts[before:]
            elif shorter < config.LETTER_PAGE_RETRIES:
                shorter += 1
                budgets = shrink(budgets)
                step = (f"public texts asked again, shorter: " + ", ".join(f"{tag} {low}-{high}" for tag, (low, high)
                                                                          in budgets.items()) + f" ({pages} pages)")
                public = public_texts(ad_text(offer), research, language, budgets, log)
                attempts += public.attempts
            else:
                break
            log(step)
            result = result.model_copy(update={"texts": combine(public, part, attempts), "steps": [*result.steps, step]})
            if result.texts.failure:
                return result.model_copy(update={"failure": result.texts.failure})
        for name in (path.name, path.with_suffix(".pdf").name):
            (work / name).unlink(missing_ok=True)                 # never a letter longer than one page
        result = result.model_copy(update={"failure": f"still {result.pages} pages with {len(part.chosen)} sentences "
                                                      f"and {config.LETTER_PAGE_RETRIES} shorter versions of the public texts"})
        update_notes(work, notes(offer, result, language))
    return result


# ---------- notes.md ----------

def notes(offer: dict, result: LetterResult, language: LetterLanguage) -> str:
    texts = result.texts
    lines = [f"# Letter: {offer['title']} @ {offer['company']}", "", f"Models: {', '.join(texts.models) or '-'}",
             f"Calls: {result.calls}", f"Pages: {result.pages}",
             f"Reference: {texts.reference or '- (' + (texts.reference_note or 'none') + ')'}"]
    if result.failure:
        lines += ["", f"FAILED: {result.failure}"]
    if texts.holes:
        lines += ["", f"INCOMPLETE: {len(texts.holes)} text(s) to write, marked "
                      f"{language.missing_text.format(name='...')!r} in the PDF"]
    last = {c.tag: c for attempt in texts.attempts for c in attempt.checks}
    lines += ["", "## Texts"]
    for tag in (COMPANY, GROWTH):
        check = last.get(tag)
        lines += ["", f"### {tag}: {'accepted' if tag in texts.texts else 'TO WRITE'}",
                  f"Sources: {', '.join(check.sources) if check else '-'}"]
        if tag in texts.texts:
            lines += ["", texts.texts[tag]]
    lines += ["", f"### {CONTRIBUTION}", "Sentences of the catalog (exact text, ranked):",
              *[f"- {e.id}: {e.letter}" for e in texts.chosen],
              f"Bridge sentence: {texts.texts[BRIDGE] if BRIDGE in texts.texts else 'TO WRITE'}"]
    if texts.choice_notes:
        lines += ["", "Choice:", *[f"- {note}" for note in texts.choice_notes]]
    if texts.holes:
        lines += ["", "## Holes (texts to write)"]
        for check in texts.holes:
            lines += ["", f"### {check.tag}", "Refused because:", *[f"- {p}" for p in check.problems],
                      "", "Last refused version:", "", check.text or "(empty)"]
    if result.steps:
        lines += ["", "## To fit one page", *[f"- {step}" for step in result.steps]]
    lines += ["", "## Checks"]
    for attempt in texts.attempts:
        lines += ["", f"Call {attempt.number} {attempt.part} ({attempt.model}), last version:"]
        lines += [f"- {c.tag}: " + ("ok" if not c.problems else "refused: " + "; ".join(c.problems))
                  for c in attempt.checks]
    return "\n".join(lines) + "\n"
