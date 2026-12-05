"""Application documents for one stored offer (step 3): the CV and the cover letter, local models only.

The offer needs its stored requirements and its matching (job-watch match). Everything that
reads personal data runs on local models (MATCH_CHAIN, LETTER_LOCAL_CHAIN); a cloud model in one of
them stops the program before anything.
- CV: the local model chooses projects and skills of data/personal/catalog.md by id; the code
  inserts their exact text into data/personal/templates/CV.typ and keeps it on one page.
- Letter: the code fills the address, date, title, reference. The company paragraph and the growth
  sentence are written from the ad only (public data: LETTER_PUBLIC_CHAIN, cloud first). The
  contribution, on LETTER_LOCAL_CHAIN (local only): the "lettre" sentences of the catalog chosen and
  ranked by the model, inserted exactly, then one bridge sentence it writes. Each written text is
  checked by the code and asked again with the reasons when refused; a text still refused is a
  visible hole "[À RÉDIGER : ...]". One page.
Output: data/personal/applications/<date>_<company>_<title>/ (CV.typ, CV.pdf, LETTER.typ, LETTER.pdf, notes.md).

    job-watch generate --offer-id 42 --dry-run                  # choices and texts only, nothing written
    job-watch generate --offer-id 42                            # CV and letter
    job-watch generate --offer-id 42 --cv-only
    job-watch generate --offer-id 42 --letter-only
    job-watch generate --offer-id 42 --local-model gemma4:12b   # another local model, this run only
"""
import argparse
from pathlib import Path

from job_watch import checks, config, stopping
from job_watch.application.catalog import read_catalog, read_cv_template, read_letter_template
from job_watch.application.cv import make_cv
from job_watch.application.letter import make_letter
from job_watch.application.letter_lang import letter_language
from job_watch.application.letter_texts import check_catalog
from job_watch.llm import installed_local_model, local_models
from job_watch.matching.compare import stored_results
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import stored_requirements
from job_watch.offers import storage


def log(line: str) -> None:
    print(f"      {line}", flush=True)


def run_cv(offer, results, catalog, dry_run: bool) -> str:
    """Make and show the CV; the failure, or empty."""
    print("\n  CV")
    result = make_cv(offer, results, catalog, read_cv_template(), dry_run=dry_run, log=log)
    s = result.selection
    print(f"    projects: {', '.join(p.id for p in s.projects) or '-'}")
    for category in catalog.categories():
        items = [sk.id for sk in s.skills if sk.category == category]
        if items:
            print(f"    {category}: {', '.join(items)}")
    for line in s.ignored:
        print(f"    ignored: {line}")
    for line in s.changes:
        print(f"    completed by the code: {line}")
    for line in result.removed:
        print(f"    taken out to fit one page: {line}")
    if result.failure:
        print(f"    CV FAILED: {result.failure}")
    elif not dry_run:
        print(f"    {result.pages} page(s): {result.folder / 'CV.pdf'}")
    return result.failure


def run_letter(offer, results, catalog, dry_run: bool) -> tuple[str, int]:
    """Make and show the letter; (the failure or empty, number of holes)."""
    print("\n  Letter")
    language = letter_language()
    result = make_letter(offer, results, catalog, read_letter_template(), language, dry_run=dry_run, log=log)
    texts = result.texts
    print(f"    reference: {texts.reference or '- (' + (texts.reference_note or 'none') + ')'}")
    print(f"    sentences chosen: {', '.join(e.id for e in texts.chosen) or '-'}")
    for note in texts.choice_notes:
        print(f"      {note}")
    for step in result.steps:
        print(f"    to fit one page: {step}")
    for attempt in texts.attempts:
        print(f"    {attempt.part} call {attempt.number} ({attempt.model}):")
        for check in attempt.checks:
            print(f"      {check.tag:24} {'ok' if not check.problems else 'REFUSED'}")
            print(f"        sources: {' | '.join(check.sources) or '-'}")
            for problem in check.problems:
                print(f"        - {problem}")
    for tag, text in texts.texts.items():
        print(f"\n    {tag}:\n      {text}")
    if texts.chosen:
        print(f"\n    CONTRIBUTION_PARAGRAPH (sentences of the catalog, then the bridge):\n      {texts.contribution()}")
    for check in texts.holes:
        print(f"\n    {tag_mark(check.tag, language)} (last refused version):\n      {check.text or '(empty)'}")
    print(f"\n    {result.calls} call(s) in all")
    if result.failure:
        print(f"    LETTER FAILED: {result.failure}")
    elif not dry_run:
        print(f"    {result.pages} page(s): {result.folder / letter_pdf(language)}")
    return result.failure, len(texts.holes)


def tag_mark(tag: str, language) -> str:
    return language.missing_text.format(name=language.text_names[tag])


def letter_pdf(language) -> str:
    return Path(language.template).with_suffix(".pdf").name


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch generate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offer-id", type=int, required=True, help="stored offer (id shown by job-watch match)")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--cv-only", action="store_true", help="the CV only")
    only.add_argument("--letter-only", action="store_true", help="the letter only")
    parser.add_argument("--dry-run", action="store_true", help="show the choices, texts and checks; write nothing")
    parser.add_argument("--local-model", metavar="NAME",
                        help="a model installed on the local Ollama server, for the CV and the letter "
                             "contribution, this run only (e.g. gemma4:12b)")
    parser.add_argument("--db", type=Path, help=f"database file (default: {config.DB_PATH})")
    args = parser.parse_args(argv)
    if args.db:
        config.DB_PATH = args.db
    saved = config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN
    try:
        if args.local_model:
            # Checked first: a cloud model of Ollama, or a model not installed, stops here
            chain = [("ollama", installed_local_model(args.local_model), True)]
            config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN = chain, chain
        run(args)
    finally:
        config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN = saved         # never kept after this run


def local_names(chain) -> str:
    """Names of the enabled models of a chain."""
    return ", ".join(model for _, model, enabled in chain if enabled)


def run(args) -> None:
    what = "cv" if args.cv_only else "letter" if args.letter_only else "both"
    checks.require("generate", what=what, compile_pdf=not args.dry_run)    # Ollama, its models, Typst
    profile = read_profile()                    # stops here if MATCH_CHAIN holds a cloud model
    catalog = None
    if not args.cv_only:
        local_models(config.LETTER_LOCAL_CHAIN)  # the contribution of the letter: local models only
        letter_language()                       # an unsupported LETTER_LANGUAGE stops here, before any call
        catalog = read_catalog()
        check_catalog(catalog)                  # too few "lettre" sentences: stops and says what to fill
    offer = storage.offer_by_id(args.offer_id)
    if offer is None:
        raise SystemExit(f"No offer with id {args.offer_id} in {config.DB_PATH}")
    requirements = stored_requirements(offer)
    if not requirements:
        raise SystemExit(f"No stored requirements for offer {offer['id']}: run first "
                         f"job-watch match --offer-id {offer['id']}")
    results, why = stored_results(offer, requirements, profile)
    if results is None:
        raise SystemExit(f"No usable matching for offer {offer['id']} ({why}): run first "
                         f"job-watch match --offer-id {offer['id']}")
    print(f"#{offer['id']}  {offer['title']} @ {offer['company']}{'  (dry run: nothing written)' if args.dry_run else ''}")
    used = [f"CV: {local_names(config.MATCH_CHAIN)}"] if not args.letter_only else []
    used += [f"letter contribution: {local_names(config.LETTER_LOCAL_CHAIN)} (context {config.LETTER_LOCAL_NUM_CTX}), "
             f"letter public texts: {local_names(config.LETTER_PUBLIC_CHAIN)}"] if not args.cv_only else []
    print("models" + (f" (--local-model {args.local_model})" if args.local_model else "") + ": " + " | ".join(used))
    failures, holes, done = [], 0, ""
    with stopping.ctrl_c():
        try:
            if not args.letter_only:
                failure = run_cv(offer, results, catalog or read_catalog(), args.dry_run)
                failures += [f"CV: {failure}"] if failure else []
                done = "the CV is written and kept; " if not failure and not args.dry_run else ""
            if not args.cv_only:
                failure, holes = run_letter(offer, results, catalog, args.dry_run)
                failures += [f"letter: {failure}"] if failure else []
        except stopping.Cancelled:
            print(f"\nStopped now (Ctrl+C): {done}the document in progress was not written "
                  "(its folder stays as it was). Run the command again to write it.")
            raise SystemExit(130) from None

    print()
    if holes and not any(f.startswith("letter") for f in failures):
        print(f"LETTER INCOMPLETE: {holes} text(s) to write by hand"
              + ("" if args.dry_run else " (marked in red in the PDF, reasons and last versions in notes.md)"))
    if failures:
        raise SystemExit("FAILED: " + "; ".join(failures))
    print("dry run: nothing written" if args.dry_run else "done")

