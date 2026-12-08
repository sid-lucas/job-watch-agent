"""Pre-filter of the listed offers by the code (offers/prefilter.py), before any LLM call: country of the
location, seniority word or another word to exclude in the title. Fakes only: no browser, no LLM."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from job_watch import config
from job_watch.list_agent import collect
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers.career_sites import source_counts
from job_watch.offers.prefilter import other_country, prefilter_reason, seniority_word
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
