"""Step 3, brick 2: the cover letter, tags filled by the code (no LLM, no Typst)."""
from datetime import date

import pytest

from job_watch import config, llm
from job_watch.application import catalog as catalog_module, letter, letter_lang
from job_watch.application.catalog import read_letter_template
from job_watch.application.document import DocumentError, fill_tags, typst_text
from job_watch.offers.criteria import load_settings

FR = letter_lang.letter_language("fr")
OFFER = {"id": 7, "company": "Banque Fictive", "title": "SOC Analyst (80-100%)", "location": "Lausanne, Suisse"}


@pytest.fixture
def companies(monkeypatch):
    """A fictitious companies setting with an address and an employer phrase."""
    settings = load_settings("Fictitious profile.", [{"ask": "Is it in IT?", "points": 1}], [], ["Technology/IT"],
                             companies={"Banque Fictive": {"aliases": ["BF SA"], "address": ["Rue Exemple 1", "1204 Genève"],
                                                           "employer_phrase": {"fr": "votre banque"}}})
    monkeypatch.setattr(config, "SETTINGS", settings)


# ---------- language ----------

def test_the_language_comes_from_the_config_and_an_unsupported_one_stops_the_program(monkeypatch):
    assert letter_lang.letter_language() is FR and FR.template == "LETTER.typ"
    monkeypatch.setattr(config, "LETTER_LANGUAGE", "en")
    with pytest.raises(SystemExit, match="LETTER_LANGUAGE 'en' is not supported \\(supported: fr\\)"):
        letter_lang.letter_language()
    with pytest.raises(SystemExit, match="not supported"):
        read_letter_template()


def test_the_date_is_written_in_the_language():
    assert FR.format_date(date(2026, 11, 30)) == "30 novembre 2026"
    assert FR.format_date(date(2026, 12, 1)) == "1er décembre 2026"
    assert FR.format_date(date(2027, 8, 15)) == "15 août 2027"


def test_the_template_follows_the_language_and_the_match_chain_guard(monkeypatch):
    assert "{{EMPLOYER_PHRASE}}" in read_letter_template()             # fictitious LETTER.typ (conftest)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True), ("gemini", "g", False)])
    monkeypatch.setattr(catalog_module.Path, "read_text", lambda *a, **k: pytest.fail("the template was read"))
    with pytest.raises(SystemExit, match="only hold local models"):
        read_letter_template()


# ---------- recipient ----------

def test_recipient_lines_are_the_company_and_its_address(companies):
    assert letter.recipient_lines(OFFER) == ["Banque Fictive", "Rue Exemple 1", "1204 Genève"]
    assert letter.recipient_lines({**OFFER, "company": "BF SA"}) == ["BF SA", "Rue Exemple 1", "1204 Genève"]
    assert letter.recipient_lines({**OFFER, "company": "Other SA"}) == ["Other SA"]


# ---------- employer, reference ----------

def test_employer_phrase_from_companies_else_the_default_of_the_language(companies):
    assert letter.employer_phrase(OFFER, FR) == "votre banque"
    assert letter.employer_phrase({**OFFER, "company": "Other SA"}, FR) == "votre entreprise"


def test_reference_is_empty_when_the_ad_has_none():
    assert letter.reference_text("", FR) == "" and letter.reference_text(" 12345 ", FR) == " (réf. 12345)"


# ---------- values as Typst text ----------

def test_text_from_the_web_cannot_run_typst_code():
    assert typst_text('#read("/etc/passwd")') == '\\#read("\\/etc\\/passwd")'
    assert typst_text("C# *urgent* <x> @y [z] $1 ~ 80-100%") == "C\\# \\*urgent\\* \\<x\\> \\@y \\[z\\] \\$1 \\~ 80\\-100%"
    assert typst_text("1. Analyst") == "1\\. Analyst"
    assert typst_text(" et suite ") == " et suite " and typst_text("") == ""


def test_the_code_tags_of_the_fictitious_template(companies):
    values = letter.code_values(OFFER, FR, date(2026, 12, 1), "SOC-42")
    assert values["DATE"] == "1er décembre 2026" and values["JOB_REFERENCE"] == " (réf. SOC\\-42)"
    assert values["RECIPIENT_LINES"] == "Banque Fictive \\\nRue Exemple 1 \\\n1204 Genève"
    paragraphs = {tag: f"<{tag}>" for tag in letter.MODEL_TAGS}
    text = fill_tags(read_letter_template(), {**values, **paragraphs}, "letter")
    assert "Madame, Monsieur," in text
    assert "pour le poste «SOC Analyst (80\\-100%)» (réf. SOC\\-42) au sein de votre banque." in text
    assert "Je rejoindrais volontiers votre banque." in text
    assert "{{" not in text.split("#set page")[1]                   # every tag filled, comment lines kept


def test_every_letter_tag_is_needed():
    with pytest.raises(DocumentError, match=r"missing in the template: \{\{JOB_TITLE\}\}"):
        fill_tags("{{DATE}}", {"DATE": "x", "JOB_TITLE": "y"}, "letter")


# ---------- settings ----------

@pytest.mark.parametrize("companies, message", [
    ({"X": {"address": "Rue 1"}}, "companies\\['X'\\] address"),
    ({"X": {"employer_phrase": "votre banque"}}, "companies\\['X'\\] employer_phrase")])
def test_letter_settings_are_checked_at_startup(companies, message):
    with pytest.raises(SystemExit, match=message):
        load_settings("Fictitious profile.", [{"ask": "Is it in IT?", "points": 1}], [], ["Technology/IT"],
                      companies=companies)


def test_no_model_is_called_for_the_code_tags(monkeypatch, companies):
    monkeypatch.setattr(llm, "local_call", lambda *a, **k: pytest.fail("a model was called"))
    assert letter.code_values(OFFER, FR, date(2026, 12, 1))["JOB_REFERENCE"] == ""


@pytest.mark.parametrize("reference, sentence", [
    ("SOC-42", "Je vous adresse ma candidature pour le poste «SOC Analyst (80\\-100%)» (réf. SOC\\-42) au sein de "
               "votre banque."),
    ("", "Je vous adresse ma candidature pour le poste «SOC Analyst (80\\-100%)» au sein de votre banque.")])
def test_the_application_sentence_has_the_right_spaces(companies, reference, sentence):
    paragraphs = {tag: f"<{tag}>" for tag in letter.MODEL_TAGS}
    text = fill_tags(read_letter_template(), {**letter.code_values(OFFER, FR, date(2026, 12, 1), reference),
                                              **paragraphs}, "letter")
    line = next(line for line in text.splitlines() if line.startswith("Je vous adresse"))
    assert line == sentence and "  " not in line and "»(" not in line and "»au" not in line
