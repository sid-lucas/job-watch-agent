"""Step 3, brick 2: the cover letter, tags filled by the code (no LLM, no Typst)."""
from datetime import date

import pytest

from job_watch import config, llm
from job_watch.application import catalog as catalog_module, letter, letter_lang
from job_watch.application.catalog import read_letter_template
from job_watch.application.document import DocumentError, fill_tags, typst_text
from job_watch.application.letter import Contact
from job_watch.offers.criteria import load_settings

FR = letter_lang.letter_language("fr")
OFFER = {"id": 7, "company": "Banque Fictive", "title": "SOC Analyst (80-100%)", "location": "Lausanne, Suisse"}


@pytest.fixture
def companies(monkeypatch):
    """A fictitious COMPANIES with an address and an employer phrase, the mobility settings."""
    settings = load_settings("Fictitious profile.", [{"ask": "Is it in IT?", "points": 1}], [], ["Technology/IT"],
                             companies={"Banque Fictive": {"aliases": ["BF SA"], "address": ["Rue Exemple 1", "1204 Genève"],
                                                           "employer_phrase": {"fr": "votre banque"}}})
    monkeypatch.setattr(config, "SETTINGS", settings)
    monkeypatch.setattr(config, "LETTER_NO_MOBILITY_PLACES", ["Genève", "Nyon"])
    monkeypatch.setattr(config, "LETTER_MOBILITY_TEXT", {"fr": ", et je suis prêt à m'installer dans la région"})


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
    assert "{{SALUTATION}}" in read_letter_template()                  # fictitious LETTER.typ (conftest)
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True), ("gemini", "g", False)])
    monkeypatch.setattr(catalog_module.Path, "read_text", lambda *a, **k: pytest.fail("the template was read"))
    with pytest.raises(SystemExit, match="only hold local models"):
        read_letter_template()


# ---------- salutation and recipient ----------

def test_no_contact_or_no_civility_gives_the_default_salutation():
    assert letter.salutation(None, FR) == "Madame, Monsieur"
    # a first name never gives a civility
    assert letter.salutation(Contact(name="Anne Dupont", last_name="Dupont"), FR) == "Madame, Monsieur"
    assert letter.salutation(Contact(name="Dupont", last_name="Dupont", civility="Dr"), FR) == "Madame, Monsieur"


@pytest.mark.parametrize("civility, expected", [("Mme", "Madame Dupont"), ("Madame", "Madame Dupont"),
                                                ("M.", "Monsieur Dupont"), ("Monsieur", "Monsieur Dupont"),
                                                ("Herr", "Monsieur Dupont"), ("Ms.", "Madame Dupont")])
def test_the_civility_written_in_the_ad_gives_the_salutation(civility, expected):
    contact = Contact(name="Claude Dupont", last_name="Dupont", civility=civility)
    assert letter.salutation(contact, FR) == expected


def test_recipient_lines_company_address_then_contact(companies):
    contact = Contact(name="Anne Dupont", last_name="Dupont", civility="Mme", function="Responsable RH")
    assert letter.recipient_lines(OFFER, contact, FR) == ["Banque Fictive", "Rue Exemple 1", "1204 Genève",
                                                          "Madame Anne Dupont", "Responsable RH"]
    assert letter.recipient_lines({**OFFER, "company": "BF SA"}, None, FR) == ["BF SA", "Rue Exemple 1", "1204 Genève"]
    assert letter.recipient_lines({**OFFER, "company": "Other SA"}, Contact(name="Anne Dupont"), FR) == \
        ["Other SA", "Anne Dupont"]


# ---------- employer, mobility, reference ----------

def test_employer_phrase_from_companies_else_the_default_of_the_language(companies):
    assert letter.employer_phrase(OFFER, FR) == "votre banque"
    assert letter.employer_phrase({**OFFER, "company": "Other SA"}, FR) == "votre entreprise"


@pytest.mark.parametrize("location, expected", [
    ("Lausanne, Suisse", ", et je suis prêt à m'installer dans la région"),
    ("GENEVE", ""), ("Nyon / Genève", ""),                # case and accents ignored, any listed place
    ("Genèveville", ", et je suis prêt à m'installer dans la région"),     # whole words only
    (None, ""), ("", ""), ("unknown", "")])                # unknown place: nothing to say
def test_mobility_clause(companies, location, expected):
    assert letter.mobility_clause(location, FR) == expected


def test_no_mobility_settings_give_no_clause(monkeypatch):
    monkeypatch.setattr(config, "LETTER_NO_MOBILITY_PLACES", [])
    monkeypatch.setattr(config, "LETTER_MOBILITY_TEXT", {"fr": ", et je suis prêt à m'installer"})
    assert letter.mobility_clause("Zurich", FR) == ""


def test_reference_is_empty_when_the_ad_has_none():
    assert letter.reference_text("", FR) == "" and letter.reference_text(" 12345 ", FR) == "(réf. 12345)"


# ---------- values as Typst text ----------

def test_text_from_the_web_cannot_run_typst_code():
    assert typst_text('#read("/etc/passwd")') == '\\#read("\\/etc\\/passwd")'
    assert typst_text("C# *urgent* <x> @y [z] $1 ~ 80-100%") == "C\\# \\*urgent\\* \\<x\\> \\@y \\[z\\] \\$1 \\~ 80\\-100%"
    assert typst_text("1. Analyst") == "1\\. Analyst"
    assert typst_text(", et je suis prêt") == ", et je suis prêt" and typst_text("") == ""


def test_the_code_tags_of_the_fictitious_template(companies):
    contact = Contact(name="Anne Dupont", last_name="Dupont", civility="Mme", function="Responsable RH")
    values = letter.code_values(OFFER, FR, date(2026, 12, 1), contact, "SOC-42")
    assert values["DATE"] == "1er décembre 2026" and values["JOB_REFERENCE"] == "(réf. SOC\\-42)"
    assert values["RECIPIENT_LINES"] == ("Banque Fictive \\\nRue Exemple 1 \\\n1204 Genève \\\nMadame Anne Dupont \\\n"
                                         "Responsable RH")
    paragraphs = {tag: f"<{tag}>" for tag in letter.MODEL_TAGS}
    text = fill_tags(read_letter_template(), {**values, **paragraphs}, "letter")
    assert "Madame Dupont," in text and "*Candidature : SOC Analyst (80\\-100%)* (réf. SOC\\-42)" in text
    assert "Je rejoindrais volontiers votre banque, et je suis prêt à m'installer dans la région." in text
    assert "{{" not in text.split("#set page")[1]                   # every tag filled, comment lines kept


def test_every_letter_tag_is_needed():
    with pytest.raises(DocumentError, match=r"missing in the template: \{\{SALUTATION\}\}"):
        fill_tags("{{DATE}}", {"DATE": "x", "SALUTATION": "y"}, "letter")


# ---------- settings ----------

@pytest.mark.parametrize("companies, letter_settings, message", [
    ({"X": {"address": "Rue 1"}}, {}, "COMPANIES\\['X'\\] address"),
    ({"X": {"employer_phrase": "votre banque"}}, {}, "COMPANIES\\['X'\\] employer_phrase"),
    ({}, {"letter_no_mobility_places": "Genève"}, "LETTER_NO_MOBILITY_PLACES"),
    ({}, {"letter_mobility_text": ", prêt"}, "LETTER_MOBILITY_TEXT")])
def test_letter_settings_are_checked_at_startup(companies, letter_settings, message):
    with pytest.raises(SystemExit, match=message):
        load_settings("Fictitious profile.", [{"ask": "Is it in IT?", "points": 1}], [], ["Technology/IT"],
                      companies=companies, **letter_settings)


def test_no_model_is_called_for_the_code_tags(monkeypatch, companies):
    monkeypatch.setattr(llm, "local_call", lambda *a, **k: pytest.fail("a model was called"))
    assert letter.code_values(OFFER, FR, date(2026, 12, 1))["SALUTATION"] == "Madame, Monsieur"
