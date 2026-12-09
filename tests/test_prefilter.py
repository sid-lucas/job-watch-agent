"""Pre-filter of the listed offers by the code (offers/prefilter.py), before any LLM call: country of the
location, seniority word or another word to exclude in the title. Fakes only: no browser, no LLM."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from job_watch import config
from job_watch.list_agent import collect
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers.career_sites import source_counts
from job_watch.offers.prefilter import (ad_language_reason, is_german_ad, other_country, prefilter_reason, seniority_word,
                                       words_found)
from job_watch.user_settings import CollectSettings

SWITZERLAND = ["Switzerland"]


@pytest.mark.parametrize("location", [
    "US, CA, Santa Clara", "Santa Clara, California, United States", "Remote - USA", "Bengaluru, IN",
    "München, Deutschland", "Lyon, France", "London, United Kingdom", "Taipei, Taiwan", "Austin, TX",
    "Paris; Berlin, Germany",
])
def test_a_location_that_names_only_other_countries_is_filtered_out(location):
    assert other_country(location, SWITZERLAND)


@pytest.mark.parametrize("location", [
    "", "unknown", "2 Locations", "Remote", "Hybrid", "Bangalore", "Zürich, Switzerland", "Zurich, CH",
    "Genève, GE",                                   # GE: Georgia, or the canton of Geneva: may be Switzerland
    "Lausanne, Suisse", "Lugano, Svizzera", "Basel, Schweiz", "Zurich, Switzerland; Munich, Germany",
    "Remote (Western Europe)",                      # a subdivision name of several countries: no clue
])
def test_a_location_absent_unknown_ambiguous_or_in_the_countries_is_kept(location):
    assert other_country(location, SWITZERLAND) == ""


def test_any_country_of_the_settings_and_no_filter_with_an_empty_list():
    assert other_country("Lyon, France", ["France", "BE"]) == ""
    assert other_country("Zürich, Schweiz", ["France", "BE"]) == "Switzerland"
    assert other_country("US, CA, Santa Clara", []) == ""


WORDS = ["Senior", "Sr", "Staff", "Principal", "Lead", "Head", "Director", "Manager", "Distinguished"]


@pytest.mark.parametrize("title, word", [
    ("Senior Security Engineer", "Senior"), ("Sr. SOC Analyst", "Sr"), ("STAFF ENGINEER", "Staff"),
    ("Engineering Manager, Cloud", "Manager"), ("Head of IT", "Head"), ("Team Lead - Pentest", "Lead"),
    ("Security Analyst", ""), ("Leadership Programme Intern", ""), ("Seniority-free Graduate", ""),
])
def test_a_seniority_word_is_a_whole_word_of_any_case(title, word):
    assert seniority_word(title, WORDS) == word
    assert seniority_word(title, []) == ""


def test_the_reason_names_the_filter_and_what_it_found():
    assert prefilter_reason("Senior Analyst", "Austin, TX, United States", SWITZERLAND, WORDS) == \
        "filtered out: country (United States)"
    assert prefilter_reason("Senior Analyst", "Zürich", SWITZERLAND, WORDS) == "filtered out: seniority (Senior)"
    assert prefilter_reason("Analyst", "Zürich", SWITZERLAND, WORDS) == ""


def test_the_settings_check_the_countries_and_default_to_no_filter():
    assert CollectSettings() == CollectSettings(countries=[], seniority_words=[], max_pages=10)
    assert CollectSettings(countries=["CH", "France"]).countries == ["CH", "France"]
    for wrong in ({"countries": ["Narnia"]}, {"seniority_words": [" "]}, {"max_pages": 0}):
        with pytest.raises(ValidationError):
            CollectSettings(**wrong)


def offer(key: str, title: str, location: str) -> CheckedOffer:
    return CheckedOffer(title=title, location=location, link="", reference="", verified=False, key=key)


def test_the_pre_filter_sets_offers_aside_before_the_triage_and_the_criteria(monkeypatch):
    listed = [offer("a", "Security Analyst", "Zürich, Switzerland"), offer("b", "SOC Analyst", "US, CA, Santa Clara"),
              offer("c", "Senior Pentester", "Geneva"), offer("d", "Known Analyst", "Austin, TX"),
              offer("e", "PhD Position in Cryptography", "Lausanne")]
    triaged, screened, lines = [], [], []
    monkeypatch.setattr(config, "COLLECT_COUNTRIES", SWITZERLAND)
    monkeypatch.setattr(config, "SENIORITY_WORDS", WORDS)
    monkeypatch.setattr(config, "EXCLUDE_TITLE_WORDS", EXCLUDED)
    monkeypatch.setattr(collect.agent_run, "run_list_agent", lambda url, company, on_update=None: SimpleNamespace(
        stop="finish: last_page_reached", trail=[], observations=[], seconds=1.0))
    monkeypatch.setattr(collect, "extract_observations", lambda company, observations, log=None: SimpleNamespace(
        offers=listed, failed_chunks=0, stated=None))
    monkeypatch.setattr(collect, "known_keys", lambda conn, company: {"d"})
    monkeypatch.setattr(collect, "triage_offers", lambda inputs, log=None: triaged.extend(i.title for i in inputs) or [
        SimpleNamespace(domain="Technology/IT", reason="", model="gemini:x", deferred=False) for _ in inputs])
    monkeypatch.setattr(collect, "screen_listings",
                        lambda offers, company, log=None: [screened.append(o.title) or True for o in offers])
    result = collect.collect_company("Bank", "https://bank.example/jobs", None, log=lines.append)
    assert triaged == screened == ["Security Analyst"]                         # no LLM call for b, c and e
    assert ("pre-filter: 1 filtered out (country), 1 filtered out (seniority), 1 filtered out (title words)"
            in lines)
    assert listed[4].rejected_by == ["filtered out: title words (PhD)"]
    assert [o.title for o in result.new_kept] == ["Security Analyst"]
    assert listed[3].rejected_by == []                                         # known: left as it was
    assert listed[1].rejected_by == ["filtered out: country (United States)"]
    assert source_counts(result, 1)["filtered"] == {"country": 1, "seniority": 1, "title words": 1, "domain": 0,
                                                    "criteria": 0}


EXCLUDED = ["PhD", "Ph.D", "Doctoral", "Postdoc", "Post-doc", "Doktorandin", "Candidature spontanée",
            "Spontaneous Application", "Roster", "Surprise us"]


@pytest.mark.parametrize("title, word", [
    ("PhD Position in Cryptography", "PhD"), ("phd student (100%)", "PhD"), ("Ph.D. candidate, security", "Ph.D"),
    ("Post-doc in Machine Learning", "Post-doc"), ("POSTDOC - Systems", "Postdoc"),
    ("Doktorandin Informatik (m/w/d)", "Doktorandin"), ("Candidature spontanée", "Candidature spontanée"),
    ("Candidature Spontanee - Genève", "Candidature spontanée"), ("Spontaneous  application", "Spontaneous Application"),
    ("Talent Roster – IT", "Roster"), ("Surprise us!", "Surprise us"),
    ("Prosterity Analyst", ""), ("Rostering Coordinator", ""), ("Doctoral", "Doctoral"), ("Postdoctoral fellow", ""),
    ("Spontaneous developer", ""), ("IT Intern (6 months)", ""), ("Cybersecurity Internship", ""),
    ("Graduate Engineer", "")])
def test_title_words_to_exclude_match_whole_words_and_phrases_in_any_case(title, word):
    assert prefilter_reason(title, "Geneva", SWITZERLAND, [], EXCLUDED) == (
        f"filtered out: title words ({word})" if word else "")


def test_a_seniority_word_is_named_first_and_no_list_means_no_filter():
    assert prefilter_reason("Senior PhD Researcher", "", [], ["Senior"], ["PhD"]) == "filtered out: seniority (Senior)"
    assert prefilter_reason("PhD Researcher", "", [], [], []) == ""
    with pytest.raises(ValidationError):
        CollectSettings(exclude_title_words=["PhD", " "])
    assert CollectSettings(exclude_title_words=[" Roster "]).exclude_title_words == ["Roster"]


# ---------- words of a title, language of the ad (3.7.0) ----------

def test_words_found_are_whole_words_or_phrases_in_the_order_given():
    title = "IT-Mitarbeiter:in Security (m/w/d), Junior"
    assert words_found(title, ["junior", "(m/w/d)", "Mitarbeiter:in", "senior", "IT"]) == [
        "junior", "(m/w/d)", "Mitarbeiter:in", "IT"]
    assert words_found("Seniority matters", ["senior"]) == []                      # never inside a word
    assert prefilter_reason("Analyst (m/w/d)", "Zurich", SWITZERLAND, [], ["(m/w/d)", "Mitarbeiter:in"]) == \
        "filtered out: title words ((m/w/d))"
    assert prefilter_reason("Mitarbeiter:in IT", "Zurich", SWITZERLAND, [], ["(m/w/d)", "Mitarbeiter:in"]) == \
        "filtered out: title words (Mitarbeiter:in)"


GERMAN = ("Wir suchen eine engagierte Person für unser Team in Zürich. Du bist verantwortlich für die Sicherheit "
          "der Systeme und arbeitest mit den Kollegen von der Entwicklung und dem Betrieb zusammen.")
ENGLISH = ("We are looking for a motivated person to join our team in Zurich. You are responsible for the security "
           "of the systems and work with the colleagues of development and operations.")
FRENCH = ("Nous recherchons une personne motivée pour rejoindre notre équipe à Genève. Vous êtes responsable de la "
          "sécurité des systèmes et travaillez avec les collègues du développement.")


def test_an_ad_in_german_is_recognised_by_its_common_words():
    assert is_german_ad(GERMAN) and not is_german_ad(ENGLISH) and not is_german_ad(FRENCH)
    assert not is_german_ad("") and not is_german_ad(ENGLISH + " Deutsch von Vorteil.")   # one German line


def test_an_ad_language_not_accepted_is_set_aside_by_the_settings():
    assert ad_language_reason(GERMAN, ["fr", "en"]) == "filtered out: ad language (de)"
    assert ad_language_reason(GERMAN, ["fr", "en", "de"]) == ""                   # German accepted
    assert ad_language_reason(GERMAN, []) == ""                                   # an empty list: no filter
    assert ad_language_reason(ENGLISH, ["fr", "en"]) == ad_language_reason("", ["fr", "en"]) == ""
    assert CollectSettings().ad_languages == ["fr", "en"]
    assert CollectSettings(ad_languages=[" FR", "de"]).ad_languages == ["fr", "de"]
    with pytest.raises(ValidationError, match="not a language code"):
        CollectSettings(ad_languages=["french"])


def test_a_german_ad_is_never_sent_to_a_model_and_its_verdict_sets_it_aside(monkeypatch):
    from job_watch.offers import scoring
    from job_watch.offers.ask_criteria import OfferInput
    monkeypatch.setattr(config, "AD_LANGUAGES", ["fr", "en"])
    monkeypatch.setattr(scoring, "answer_offer", lambda *a, **k: pytest.fail("no LLM call"))
    query = OfferInput(company="Example Bank", title="Security Engineer", location="Zurich", ad=GERMAN)
    lines = []
    asked = scoring.ask(query, full_ad=True, log=lines.append)
    assert asked.criteria_answers == [] and asked.criteria_model == "" and asked.full_ad
    assert lines == ["criteria: 'Security Engineer' filtered out: ad language (de), not asked"]
    found = scoring.verdict(query, asked, "Technology/IT")
    assert (found.status, found.score, found.reasons) == ("rejected", 0, ["rejected: filtered out: ad language (de)"])
    assert scoring.verdict(query, None, "Technology/IT").status == "rejected"      # stored before 3.7.0 too
    monkeypatch.setattr(config, "AD_LANGUAGES", [])
    assert scoring.verdict(query, None, "Technology/IT") is None                  # no filter: asked as before
