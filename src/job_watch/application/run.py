"""The CV and the letter of one stored offer, for the terminal app: the same steps as job-watch generate
(local models only for what reads personal data; the public texts of the letter on the public chain),
without its printing. The app never holds the profile or the catalog: they are read here."""
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from job_watch import config
from job_watch.application.catalog import read_catalog, read_cv_template, read_letter_template
from job_watch.application.cv import make_cv
from job_watch.application.letter import make_letter
from job_watch.application.letter_lang import letter_language
from job_watch.application.letter_texts import check_catalog
from job_watch.llm import local_models
from job_watch.matching.compare import stored_results
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import stored_requirements
from job_watch.offers import storage

What = Literal["cv", "letter", "both"]


class Generation(BaseModel):
    folder: str = ""                        # the output folder (data/personal/applications/...)
    cv_failure: str = ""
    letter_failure: str = ""
    holes: int = 0                          # letter texts left to write by hand
    failure: str = ""                       # nothing could start (no matching, no catalog...)


def generate(offer_id: int, what: What, log: Callable[[str], None] | None = None,
             on_stage: Callable[[str], None] | None = None) -> Generation:
    """Write the CV, the letter or both for a stored offer that is matched (its stored requirements and
    answers usable). SystemExit of the checks (a cloud model in a local chain, a catalog too short...)
    becomes the failure. on_stage: told "CV" then "letter" as each one starts."""
    stage = on_stage or (lambda name: None)
    try:
        profile = read_profile()
        catalog = read_catalog()
        if what != "cv":
            local_models(config.LETTER_LOCAL_CHAIN)
            check_catalog(catalog)
        offer = storage.offer_by_id(offer_id)
        if offer is None:
            return Generation(failure="this offer is no longer stored")
        requirements = stored_requirements(offer)
        results, why = stored_results(offer, requirements, profile) if requirements else (None, "not matched yet")
        if results is None:
            return Generation(failure=f"Match first ({why})")
        found = Generation()
        if what != "letter":
            stage("CV")
            cv = make_cv(offer, results, catalog, read_cv_template(), dry_run=False, log=log)
            found.cv_failure, found.folder = cv.failure, str(cv.folder or "")
        if what != "cv":
            stage("letter")
            letter = make_letter(offer, results, catalog, read_letter_template(), letter_language(), dry_run=False,
                                 log=log)
            found.letter_failure, found.holes = letter.failure, len(letter.texts.holes)
            found.folder = found.folder or str(letter.folder or "")
        return found
    except SystemExit as stop:
        return Generation(failure=str(stop))

