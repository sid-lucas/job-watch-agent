"""Step 3, brick 2: the texts of the letter written by a simulated local model, checked by the code."""
import json

import pytest

from job_watch import config, llm
from job_watch.application import letter_checks as checks, letter_texts
from job_watch.application.catalog import read_catalog
from job_watch.application.letter_lang import letter_language
from job_watch.application.letter_texts import COMPANY, CONTRIBUTION, GROWTH, write_texts
from job_watch.matching.compare import Matched
from job_watch.matching.profile import profile_lines, read_profile

FR = letter_language("fr")
CATALOG = read_catalog()                                    # fictitious (conftest)
PROFILE = read_profile()                                    # fictitious (conftest)
LINES = {line.id: line for line in profile_lines(PROFILE)}
AD = ("Banque Fictive, Genève. Analyste SOC (80-100 %). Vous surveillez les alertes de notre SIEM et améliorez "
      "les règles de détection. Vous automatisez les tâches répétitives en Python. Vous participerez à la mise en "
      "place de notre plateforme cloud sur AWS. Profil : expérience d'un SIEM (Splunk), Python, anglais courant, "
      "Kubernetes. Réf. SOC-2026-14")
OFFER = {"id": 7, "company": "Banque Fictive", "title": "Analyste SOC", "description": AD}
RESULTS = [Matched(label="SIEM", kind="must", category="tool", verdict="covered", line=LINES["L11"]),
           Matched(label="Python", kind="must", category="skill", verdict="covered", line=LINES["L13"]),
           Matched(label="Kubernetes", kind="must", category="tool", verdict="missing"),
           Matched(label="AWS", kind="nice", category="tool", verdict="partial", line=LINES["L24"])]

COMPANY_TEXT = ("Votre annonce décrit un travail que je connais et que je veux approfondir : surveiller les alertes "
                "d'un SIEM et améliorer les règles de détection. La mise en place d'une plateforme cloud sur AWS "
                "ajoute un projet concret à ce travail quotidien. Dans une banque, la sécurité protège directement "
                "les clients, et cela donne du sens à ce rôle.")
CONTRIBUTION_TEXT = ("Depuis 2025, je suis analyste SOC junior dans une banque. Je trie les alertes dans le SIEM "
                     "Splunk et je rédige des règles de détection. J'écris aussi des scripts d'automatisation en "
                     "Python pour gagner du temps sur les tâches répétitives. Ce travail m'a appris à rester calme "
                     "face au volume d'alertes et à documenter chaque décision. Je peux donc contribuer rapidement "
                     "à la surveillance et à l'amélioration de vos règles.")
GROWTH_TEXT = "J'aimerais apprendre à construire une plateforme cloud sur AWS en participant à votre projet."


def answer(company=COMPANY_TEXT, contribution=CONTRIBUTION_TEXT, growth=GROWTH_TEXT, lines=("L10", "L11", "L12", "L13"),
           reference=("Réf. SOC-2026-14", "SOC-2026-14")):
    return {"reference": {"quote": reference[0], "value": reference[1]},
            "company_paragraph": {"ad_quotes": ["Vous surveillez les alertes de notre SIEM et améliorez les règles de détection",
                                                "Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                  "research_quotes": [], "text": company},
            "contribution_paragraph": {"requirements": ["r1", "r2"], "profile_lines": list(lines), "text": contribution},
            "growth_sentence": {"ad_quotes": ["Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                "text": growth}}


def fake_model(monkeypatch, *answers):
    """The local model answers these, one per call; every call is recorded."""
    calls, queue = [], list(answers)
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None):
        calls.append({"messages": messages, "chain": chain, "schema": schema})
        return json.dumps(queue.pop(0), ensure_ascii=False), "ollama:fake"
    monkeypatch.setattr(letter_texts, "local_call", local)
    return calls


def write(**kwargs):
    return write_texts(OFFER, RESULTS, PROFILE, CATALOG, FR, **kwargs)


# ---------- a good answer ----------

def test_a_good_answer_is_accepted_in_one_call(monkeypatch):
    calls = fake_model(monkeypatch, answer())
    result = write()
    assert result.failure == "" and len(calls) == 1 and calls[0]["chain"] is None       # MATCH_CHAIN
    assert result.texts == {COMPANY: COMPANY_TEXT, CONTRIBUTION: CONTRIBUTION_TEXT, GROWTH: GROWTH_TEXT}
    assert result.reference == "SOC-2026-14" and calls[0]["schema"] is letter_texts.LetterDraft


def test_the_prompt_shows_the_sources_but_never_the_missing_requirements(monkeypatch):
    calls = fake_model(monkeypatch, answer())
    write()
    system, user = calls[0]["messages"][0][1], calls[0]["messages"][1][1]
    assert "40 to 60 words" in system and "70 to 100 words" in system and "in French" in system
    assert "Example 1 (fictitious)" in system and "Clinique Exemple" in system
    assert "<company_research>\n\n</company_research>" in user                   # empty for now
    assert "r1 SIEM | profile: L11" in user and "r2 Python | profile: L13" in user
    assert "Kubernetes" not in user.split("<requirements>")[1].split("</requirements>")[0]     # missing: never shown
    assert "AWS" not in user.split("<requirements>")[1].split("</requirements>")[0]            # nice: not shown
    assert "L25 [5. Compétences par domaine]" in user and "Réf. SOC-2026-14" in user


def test_research_quotes_are_checked_against_the_research_block(monkeypatch):
    good = answer()
    good["company_paragraph"]["research_quotes"] = ["fondée en 1890"]
    fake_model(monkeypatch, good, answer())
    result = write(research=["La Banque Fictive a été fondée en 1890 à Genève."])
    assert result.failure == "" and len(result.attempts) == 1
    assert "<company_research>\nLa Banque Fictive a été fondée en 1890" in \
        letter_texts.user_prompt(AD, letter_texts.shown_requirements(RESULTS), list(LINES.values()),
                                 ["La Banque Fictive a été fondée en 1890 à Genève."])


def test_the_examples_of_the_language_pass_the_checks():
    for example in FR.examples:
        ad, lines = example.ad, {}
        for row in example.profile.splitlines():
            line_id, rest = row.split(" ", 1)
            section, text = rest[1:].split("] ", 1)
            lines[line_id] = letter_texts.ProfileLine(id=line_id, section=section, text=text)
        requirements = {row.split()[0]: Matched(label=row.split()[1], kind="must", category="skill", verdict="covered")
                        for row in example.requirements.splitlines()}
        draft = letter_texts.LetterDraft.model_validate(example.answer)
        found = letter_texts.check_draft(draft, list(letter_texts.TEXTS), ad, [], requirements, lines, FR,
                                         config.LETTER_WORDS, letter_texts.known_terms(CATALOG))
        assert [c.problems for c in found] == [[], [], []], [c.problems for c in found]
        assert checks.reference_problem(draft.reference.value, draft.reference.quote, ad) == ""


# ---------- refused, then written again ----------

def test_an_invented_term_is_refused_then_written_again_with_the_reason(monkeypatch):
    invented = CONTRIBUTION_TEXT.replace("Je trie les alertes dans le SIEM Splunk",
                                         "Je trie les alertes dans le SIEM Splunk et je déploie sur Kubernetes")
    other_company = COMPANY_TEXT.replace("Votre annonce", "Cette annonce")
    calls = fake_model(monkeypatch, answer(contribution=invented), answer(company=other_company))
    result = write()
    assert result.failure == "" and len(calls) == 2
    first = {c.tag: c.problems for c in result.attempts[0].checks}
    assert first[COMPANY] == [] and first[GROWTH] == []
    assert first[CONTRIBUTION] == ["'Kubernetes' is not in the profile lines cited: remove it or cite a source that names it"]
    retry = calls[1]["messages"][-1][1]
    assert "'Kubernetes' is not in the profile lines cited" in retry and "Keep these accepted texts" in retry
    assert calls[1]["messages"][2][0] == "assistant"
    assert [c.tag for c in result.attempts[1].checks] == [CONTRIBUTION]           # only the refused text asked
    assert result.texts[COMPANY] == COMPANY_TEXT                                   # the accepted one is kept


def test_a_term_shaped_like_a_tool_must_be_in_the_sources(monkeypatch):
    text = COMPANY_TEXT.replace("ajoute un projet concret", "ajoute un projet concret avec PyTorch et S3")
    fake_model(monkeypatch, answer(company=text), answer(company=text), answer(company=text))
    result = write()
    assert result.failure == "" and result.calls == 3 and [h.tag for h in result.holes] == [COMPANY]
    problems = result.holes[0].problems
    assert any("'PyTorch' is not in the quotes given" in p for p in problems) and any("'S3' is not in" in p for p in problems)
    assert COMPANY not in result.texts and result.holes[0].text == text          # a hole: never kept, last version given
    assert set(result.texts) == {CONTRIBUTION, GROWTH}


def test_shapes_and_exceptions_of_technical_terms():
    found = checks.technical_terms("L'IA, le CV, PyTorch, AWS, OWASP, S3, EC2 et GitLab dès le 1er mars, en 2026.", [])
    assert found == ["PyTorch", "AWS", "OWASP", "S3", "EC2", "GitLab"]
    assert checks.technical_terms("des scripts Python et la détection", ["python", "Détection", "SIEM"]) == \
        ["python", "Détection"]
    assert checks.invented_terms("En PYTHON et en détection.", ["python", "detection"], ["Python", "détection"]) == []


def test_a_forbidden_phrase_is_refused(monkeypatch):
    flattering = COMPANY_TEXT.replace("Dans une banque", "Passionné de sécurité, je sais que dans une banque")
    fake_model(monkeypatch, answer(company=flattering), answer())
    result = write()
    assert any("forbidden phrase 'passionné'" in p for p in result.attempts[0].checks[0].problems)
    assert result.failure == "" and result.texts[COMPANY] == COMPANY_TEXT


@pytest.mark.parametrize("tag, text, problem", [
    (COMPANY, "Votre annonce sur le SIEM et les règles de détection m'intéresse.", "words, 40 to 60 expected"),
    (CONTRIBUTION, CONTRIBUTION_TEXT + " " + CONTRIBUTION_TEXT, "words, 70 to 100 expected"),
    (GROWTH, GROWTH_TEXT + " Le cloud sur AWS m'intéresse.", "2 sentences, exactly one expected"),
    (GROWTH, "J'aimerais apprendre le cloud sur AWS", "1 sentences, exactly one expected (ending with a period)")])
def test_word_budgets_and_one_sentence(monkeypatch, tag, text, problem):
    key = {COMPANY: "company", CONTRIBUTION: "contribution", GROWTH: "growth"}[tag]
    fake_model(monkeypatch, answer(**{key: text}), answer())
    result = write()
    refused = {c.tag: c.problems for c in result.attempts[0].checks}[tag]
    assert any(problem in p for p in refused), refused


def test_smaller_budgets_are_used_by_the_prompt_and_the_checks(monkeypatch):
    calls = fake_model(monkeypatch, answer(), answer(), answer())
    budgets = {COMPANY: (30, 45), CONTRIBUTION: (50, 70), GROWTH: (6, 20)}
    result = write(budgets=budgets)
    assert "30 to 45 words" in calls[0]["messages"][0][1]
    assert any("words, 30 to 45 expected" in p for h in result.holes for p in h.problems)


# ---------- restraint, element by element ----------

def test_mastery_is_refused_only_on_a_weak_element_of_the_line():
    line = [LINES["L25"]]                       # Python [Pro], Bash [Projet], Java [Cours] (ancien)
    assert checks.mastery_problems("Je maîtrise Python et Bash.", line, FR.mastery_words) == []
    refused = checks.mastery_problems("Je maîtrise Java.", line, FR.mastery_words)
    assert refused == ["'maîtrise' about java, shown as [Cours] (ancien) in L25: say it modestly "
                       "(a course, first steps, used a little)"]
    assert checks.mastery_problems("Je maîtrise Python. J'ai suivi un cours de Java.", line, FR.mastery_words) == []
    assert checks.mastery_problems("J'ai une solide expérience de Docker.", [LINES["L17"]], FR.mastery_words) != []
    assert checks.mastery_problems("J'ai une solide expérience de Wazuh.", [LINES["L17"]], FR.mastery_words) == []


def test_mastery_on_a_weak_line_cited_refuses_the_contribution(monkeypatch):
    text = CONTRIBUTION_TEXT.replace("Je peux donc", "Je maîtrise aussi Java. Je peux donc")
    fake_model(monkeypatch, answer(contribution=text, lines=("L10", "L11", "L12", "L13", "L25")), answer())
    result = write()
    refused = {c.tag: c.problems for c in result.attempts[0].checks}[CONTRIBUTION]
    assert any("'maîtrise' about java" in p for p in refused) and result.failure == ""


# ---------- sources and reference ----------

def test_quotes_and_ids_that_do_not_exist_are_refused(monkeypatch):
    bad = answer(lines=("L10", "L11", "L12", "L13", "L99"))
    bad["company_paragraph"]["ad_quotes"].append("une culture d'excellence")
    bad["contribution_paragraph"]["requirements"] = ["r1", "r7"]
    fake_model(monkeypatch, bad, answer())
    result = write()
    problems = {c.tag: c.problems for c in result.attempts[0].checks}
    assert problems[COMPANY] == ["quote not found in the ad: \"une culture d'excellence\""]
    assert problems[CONTRIBUTION] == ["'r7' is not a requirement id", "'L99' is not a profile line id"]


@pytest.mark.parametrize("reference, kept, note", [
    (("Réf. SOC-2026-14", "SOC-2026-14"), "SOC-2026-14", ""),
    (("", ""), "", "none given"),
    (("Réf. SOC-2026-99", "SOC-2026-99"), "", "quote not found in the ad"),
    (("Réf. SOC-2026-14", "SOC-2026-15"), "", "is not in its quote"),
    (("Analyste SOC", "Analyste SOC"), "", "does not look like a reference")])
def test_the_reference_is_kept_only_when_checked(monkeypatch, reference, kept, note):
    fake_model(monkeypatch, answer(reference=reference))
    result = write()
    assert result.failure == "" and result.reference == kept and note in result.reference_note


# ---------- failures ----------

def test_a_failed_call_or_no_ad_text_fails_the_letter(monkeypatch):
    def failing(*args, **kwargs):
        raise llm.LocalCallFailed("timeout")
    monkeypatch.setattr(letter_texts, "local_call", failing)
    assert write().failure == "call 1 failed (timeout)"
    assert write_texts({**OFFER, "description": ""}, RESULTS, PROFILE, CATALOG, FR).failure == \
        "no ad text stored for this offer"
    assert "nothing to write about" in write_texts(OFFER, RESULTS[2:], PROFILE, CATALOG, FR).failure


def test_an_answer_outside_the_schema_is_asked_again(monkeypatch):
    fake_model(monkeypatch, {"text": "Madame, Monsieur"}, answer())
    result = write()
    assert result.attempts[0].checks[0].problems == ["answer outside the schema"] and result.failure == ""


def test_the_texts_stop_before_any_call_with_a_cloud_model_in_the_match_chain(monkeypatch):
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a client was built"))
    for chain in ([("ollama", "qwen3:8b", True), ("gemini", "gemini-3.1-flash-lite", True)],
                  [("gemini", "gemini-3.1-flash-lite", False), ("ollama", "qwen3:8b", True)]):
        monkeypatch.setattr(config, "MATCH_CHAIN", chain)
        with pytest.raises(llm.CloudModelRefused):
            write()
