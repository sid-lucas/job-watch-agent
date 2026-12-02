"""Step 3, brick 2: the texts of the letter, from simulated models, checked by the code.

Two parts: the public texts (company paragraph, growth sentence, reference) from the ad only, and the
contribution on local models only: "lettre" sentences of the catalog chosen by the model and inserted
exactly, then one bridge sentence it writes."""
import json
import re

import pytest

from job_watch import config, llm
from job_watch.application import letter_checks as checks, letter_public, letter_texts
from job_watch.application.catalog import parse_catalog, read_catalog
from job_watch.application.letter_lang import letter_language
from job_watch.application.letter_public import COMPANY, GROWTH
from job_watch.application.letter_texts import BRIDGE, write_texts
from job_watch.matching.compare import Matched
from job_watch.matching.profile import profile_lines, read_profile

FR = letter_language("fr")
CATALOG = read_catalog()                                    # fictitious (conftest): 4 "lettre" sentences
PROFILE = read_profile()                                    # fictitious (conftest)
LINES = {line.id: line for line in profile_lines(PROFILE)}
SENTENCES = {e.id: e.letter for e in CATALOG.letter_entries()}
AD = ("Banque Fictive, Genève. Analyste SOC (80-100 %). Vous surveillez les alertes de notre SIEM et améliorez "
      "les règles de détection. Vous automatisez les tâches répétitives en Python. Vous participerez à la mise en "
      "place de notre plateforme cloud sur AWS. Profil : expérience d'un SIEM (Splunk), Python, anglais courant, "
      "Kubernetes. Réf. SOC-2026-14")
OFFER = {"id": 7, "company": "Banque Fictive", "title": "Analyste SOC", "description": AD}
RESULTS = [Matched(label="SIEM", kind="must", category="tool", verdict="covered", line=LINES["L11"]),
           Matched(label="Python", kind="must", category="skill", verdict="covered", line=LINES["L13"]),
           Matched(label="Detection rules", kind="must", category="skill", verdict="covered", line=LINES["L12"]),
           Matched(label="Kubernetes", kind="must", category="tool", verdict="missing"),
           Matched(label="AWS", kind="nice", category="tool", verdict="partial", line=LINES["L24"])]

COMPANY_TEXT = ("Votre annonce décrit un travail que je connais et que je veux approfondir : surveiller les alertes "
                "d'un SIEM et améliorer les règles de détection. La mise en place d'une plateforme cloud sur AWS "
                "ajoute un projet concret à ce travail quotidien. Dans une banque, la sécurité protège directement "
                "les clients, et cela donne du sens à ce rôle.")
GROWTH_TEXT = "J'aimerais apprendre à construire une plateforme cloud sur AWS en participant à votre projet."
BRIDGE_TEXT = ("Cette pratique du SIEM et de l'automatisation en Python me permettrait de contribuer rapidement à "
               "la surveillance de vos alertes.")
LOCAL_ONLY = [("ollama", "qwen3:8b", True)]


def public_answer(company=COMPANY_TEXT, growth=GROWTH_TEXT, reference=("Réf. SOC-2026-14", "SOC-2026-14")):
    return {"reference": {"quote": reference[0], "value": reference[1]},
            "company_paragraph": {"ad_quotes": ["Vous surveillez les alertes de notre SIEM et améliorez les règles de détection",
                                                "Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                  "research_quotes": [], "text": company},
            "growth_sentence": {"ad_quotes": ["Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                "text": growth}}


def choice(*ids):
    return {"ids": list(ids)}


def bridge(text=BRIDGE_TEXT):
    return {"text": text}


def _fake(module, monkeypatch, answers):
    calls, queue = [], list(answers)
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None, num_ctx=None, **sampling):
        calls.append({"messages": messages, "chain": chain, "schema": schema, "sampling": sampling,
                      "num_ctx": num_ctx, "max_tokens": max_tokens, "think": think})
        return json.dumps(queue.pop(0), ensure_ascii=False), "ollama:fake"
    monkeypatch.setattr(module, "local_call", local)
    return calls


def fake_public(monkeypatch, *answers):
    """The public texts on a local-only LETTER_PUBLIC_CHAIN, answered by these."""
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", LOCAL_ONLY)
    return _fake(letter_public, monkeypatch, answers)


def fake_local(monkeypatch, *answers):
    """The contribution: the choice first, then the bridge sentence(s)."""
    return _fake(letter_texts, monkeypatch, answers)


def fake_models(monkeypatch, public=None, local=None):
    """Both parts answered; good answers by default."""
    return (fake_public(monkeypatch, *(public or [public_answer()])),
            fake_local(monkeypatch, *(local or [choice("soc-job", "log-tool"), bridge()])))


def write(**kwargs):
    return write_texts(OFFER, RESULTS, CATALOG, FR, **kwargs)


def problems_of(result, tag, attempt=0):
    return [c for a in result.attempts for c in a.checks if c.tag == tag][attempt].problems


# ---------- good answers ----------

def test_good_answers_the_sentences_inserted_exactly_in_their_order(monkeypatch):
    public, local = fake_models(monkeypatch, local=[choice("log-tool", "soc-job"), bridge()])
    result = write()
    assert result.failure == "" and len(public) == 1 and len(local) == 2 and result.calls == 3
    assert result.texts == {COMPANY: COMPANY_TEXT, GROWTH: GROWTH_TEXT, BRIDGE: BRIDGE_TEXT}
    assert [e.id for e in result.chosen] == ["log-tool", "soc-job"]
    assert result.contribution() == f"{SENTENCES['log-tool']} {SENTENCES['soc-job']} {BRIDGE_TEXT}"
    assert result.reference == "SOC-2026-14" and [a.part for a in result.attempts] == ["public", "local", "local"]
    assert [c["schema"] for c in local] == [letter_texts.LetterChoice, letter_texts.BridgeText]
    assert all(c["chain"] is config.LETTER_LOCAL_CHAIN for c in local) and public[0]["chain"] == LOCAL_ONLY


def test_the_local_chain_is_gemma4_without_reasoning(monkeypatch):
    assert config.LETTER_LOCAL_CHAIN == [("ollama", "gemma4:12b", True)] and config.LETTER_LOCAL_THINK is False
    _, local = fake_models(monkeypatch)
    write()
    assert all(not c["think"] and c["max_tokens"] == 800 and c["num_ctx"] == 8192 for c in local)


def test_the_prompts(monkeypatch):
    public, local = fake_models(monkeypatch)
    write()
    system, user = public[0]["messages"][0][1], public[0]["messages"][1][1]
    assert "40 to 60 words" in system and "in French" in system and "Clinique Exemple" in system
    assert user == letter_public.public_prompt(AD, []) and "<company_research>\n\n</company_research>" in user
    choice_user = local[0]["messages"][1][1]
    assert "Answer 2 to 3 ids" in local[0]["messages"][0][1]
    assert f"soc-job: {SENTENCES['soc-job']} | keywords: SOC, SIEM, Splunk, alertes, détection | matches:" in choice_user
    assert "- [must] tool: Kubernetes | profile: missing" in choice_user
    bridge_system, bridge_user = local[1]["messages"][0][1], local[1]["messages"][1][1]
    assert "ONE sentence" in bridge_system and "at most 30 words" in bridge_system and '"actuellement"' in bridge_system
    assert "<requirements>\nSIEM\nPython\nDetection rules\n</requirements>" in bridge_user       # missing: never
    assert f"<sentences>\n{SENTENCES['soc-job']}\n{SENTENCES['log-tool']}\n</sentences>" in bridge_user


def test_nothing_personal_reaches_the_cloud(monkeypatch):
    """The public call goes to a (fake) cloud model: no sentence or id of the catalog, no line of the
    profile, no verdict, no name of the candidate in what is sent."""
    sent = []

    class FakeCloud:
        def invoke(self, messages):
            sent.append("\n".join(text for _, text in messages))
            return letter_public.PublicDraft.model_validate(public_answer())

    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(letter_public, "structured_llm", lambda *a, **k: FakeCloud())
    monkeypatch.setattr(letter_public, "local_call", lambda *a, **k: pytest.fail("public local fallback used"))
    local = fake_local(monkeypatch, choice("soc-job", "log-tool"), bridge())
    assert write().failure == "" and len(sent) == 1 and AD.split(".")[0] in sent[0]
    cloud = sent[0]
    for entry_id, sentence in SENTENCES.items():
        assert sentence not in cloud and f"{entry_id}:" not in cloud
    for line in LINES.values():
        text = line.text.strip("-| #")
        assert len(text) < 12 or text not in cloud, f"profile line {line.id} sent to the cloud"
    assert not re.search(r"(?<!\w)L\d+(?!\w)", cloud) and not re.search(r"(?<!\w)r\d+ ", cloud)
    assert not any(word in cloud for word in ("covered", "partial", "| profile:", "Camille"))
    assert SENTENCES["soc-job"] in local[0]["messages"][1][1]             # the local calls have the catalog


def test_the_public_prompt_can_only_receive_the_ad():
    import inspect
    assert list(inspect.signature(letter_public.public_prompt).parameters) == ["ad", "research"]
    assert list(inspect.signature(letter_public.public_texts).parameters) == ["ad", "research", "language", "budgets", "log"]


def test_research_quotes_are_checked_against_the_research_block(monkeypatch):
    good = public_answer()
    good["company_paragraph"]["research_quotes"] = ["fondée en 1890"]
    public, _ = fake_models(monkeypatch, public=[good])
    result = write(research=["La Banque Fictive a été fondée en 1890 à Genève."])
    assert result.failure == "" and "<company_research>\nLa Banque Fictive a été fondée en 1890" in public[0]["messages"][1][1]


def test_the_examples_of_the_language_pass_the_checks():
    for example in FR.public_examples:
        found = letter_public.check(example.answer, [COMPANY, GROWTH], example.ad, [], FR, config.LETTER_WORDS)
        assert [c.problems for c in found] == [[], []], [c.problems for c in found]
        ref = example.answer["reference"]
        assert checks.reference_problem(ref["value"], ref["quote"], example.ad) == ""
    for example in FR.bridge_examples:
        sources = [example.job, *example.requirements.splitlines(), *example.sentences.splitlines()]
        assert letter_texts.check_bridge(example.answer["text"], sources, FR) == []


# ---------- the choice of the sentences ----------

def test_the_choice_is_checked_and_completed_by_the_keyword_hint(monkeypatch):
    fake_models(monkeypatch, local=[choice("soc-job", "nope", "soc-job", "java"), bridge()])
    result = write()
    # unknown, twice and a skill id ignored; one valid id only: the best entry by keywords is added
    assert [e.id for e in result.chosen][0] == "soc-job" and len(result.chosen) == 2
    assert result.choice_notes[:3] == ["nope: not a sentence of the catalog", "soc-job: chosen twice",
                                       "java: not a sentence of the catalog"]
    assert result.choice_notes[3].startswith(f"{result.chosen[1].id}: added by the code to reach 2 sentences (matches:")


def test_at_most_three_sentences(monkeypatch):
    fake_models(monkeypatch, local=[choice("soc-job", "log-tool", "detection-lab", "bachelor"), bridge()])
    result = write()
    assert [e.id for e in result.chosen] == ["soc-job", "log-tool", "detection-lab"]
    assert result.choice_notes == ["bachelor: over LETTER_MAX_SENTENCES (3)"]


def test_too_few_letter_sentences_in_the_catalog_stops_and_says_what_to_fill(monkeypatch):
    small = parse_catalog("## Projets\n### a\n- ligne: - *A*\n- lettre: Une seule phrase.\n")
    fake_public(monkeypatch, public_answer())
    monkeypatch.setattr(letter_texts, "local_call", lambda *a, **k: pytest.fail("a model was called"))
    with pytest.raises(letter_texts.LetterNotReady, match="at least 2 sentences in data/personal/catalog.md, "
                                                          "found 1: add '- lettre: <one sentence>' under projects"):
        write_texts(OFFER, RESULTS, small, FR)


def test_a_failed_choice_fails_the_letter(monkeypatch):
    fake_public(monkeypatch, public_answer())
    def failing(*args, **kwargs):
        raise llm.LocalCallFailed("timeout")
    monkeypatch.setattr(letter_texts, "local_call", failing)
    assert write().failure == "choice of the sentences failed (timeout)"


# ---------- the bridge sentence ----------

@pytest.mark.parametrize("text, problem", [
    ("Je pourrais déployer vos services sur Kubernetes.", "'Kubernetes' is not in the sentences or the requirements"),
    ("Mes 2 années en SOC me permettraient de contribuer.", "a number"),
    ("Avec mon permis de travail, je peux contribuer à vos alertes SIEM.", "administrative fact 'permis'"),
    ("Actuellement en poste, je pourrais contribuer à vos alertes SIEM.", "'actuellement': you do not know"),
    ("Je maîtrise le SIEM et je pourrais contribuer à vos alertes.", "claim 'maîtrise'"),
    ("Mon expertise du SIEM servirait vos alertes.", "claim 'expertise'"),
    ("Je contribuerai à vos alertes SIEM (L11).", "ids in the text (L11)"),
    ("Je contribuerai. Je surveillerai vos alertes SIEM.", "2 sentences, exactly one expected"),
    (" ".join(["mot"] * 31) + ".", "31 words, 30 at most"),
    ("Passionné de SIEM, je contribuerai à vos alertes.", "forbidden phrase 'passionné'")])
def test_the_bridge_sentence_checks(text, problem):
    sources = letter_texts.bridge_sources(OFFER, letter_texts.shown_requirements(RESULTS),
                                          [e for e in CATALOG.letter_entries() if e.id in ("soc-job", "log-tool")])
    assert any(p.startswith(problem) for p in letter_texts.check_bridge(text, sources, FR)), \
        letter_texts.check_bridge(text, sources, FR)


def test_a_refused_bridge_is_asked_again_with_its_reasons_another_temperature_and_seed(monkeypatch):
    invented = "Je pourrais déployer vos services sur Kubernetes."
    _, local = fake_models(monkeypatch, local=[choice("soc-job", "log-tool"), bridge(invented), bridge(invented), bridge()])
    result = write()
    assert result.failure == "" and len(local) == 4 and result.texts[BRIDGE] == BRIDGE_TEXT
    reason = "'Kubernetes' is not in the sentences or the requirements: remove it"
    assert problems_of(result, BRIDGE) == [reason]
    for call in local[2:]:
        retry = call["messages"][-1][1]
        assert invented in retry and reason in retry and "a new wording, not the same text" in retry
    assert [c["sampling"] for c in local] == [{}, {}, {"temperature": 0.5, "seed": config.OLLAMA_SEED + 1},
                                              {"temperature": 0.5, "seed": config.OLLAMA_SEED + 2}]


def test_a_bridge_still_refused_is_a_hole_the_sentences_stay(monkeypatch):
    fake_models(monkeypatch, local=[choice("soc-job", "log-tool"), *[bridge("Actuellement, je contribue.")] * 3])
    result = write()
    assert result.failure == "" and [h.tag for h in result.holes] == [BRIDGE] and BRIDGE not in result.texts
    assert [e.id for e in result.chosen] == ["soc-job", "log-tool"]
    assert result.contribution() == f"{SENTENCES['soc-job']} {SENTENCES['log-tool']}"


def test_dropping_a_sentence_keeps_or_rewrites_the_bridge(monkeypatch):
    fake_models(monkeypatch, local=[choice("soc-job", "log-tool", "detection-lab"), bridge()])
    result = write()
    part = letter_texts.Contribution(chosen=result.chosen, bridge=checks.Written(texts={BRIDGE: BRIDGE_TEXT}))
    kept = letter_texts.without_last_sentence(OFFER, RESULTS, part, FR, lambda line: None)
    assert [e.id for e in kept.chosen] == ["soc-job", "log-tool"] and kept.bridge.texts[BRIDGE] == BRIDGE_TEXT
    # a bridge about the sentence taken out no longer passes: written again
    wazuh = checks.Written(texts={BRIDGE: "Mon travail avec Wazuh et Suricata servirait vos alertes."})
    part = letter_texts.Contribution(chosen=result.chosen, bridge=wazuh)
    local = fake_local(monkeypatch, bridge())
    again = letter_texts.without_last_sentence(OFFER, RESULTS, part, FR, lambda line: None)
    assert len(local) == 1 and again.bridge.texts[BRIDGE] == BRIDGE_TEXT
    assert again.notes == ["detection-lab: taken out to fit one page"]


# ---------- public texts: refused, asked again ----------

def test_accepted_public_text_is_kept_while_the_other_is_asked_again(monkeypatch):
    invented = GROWTH_TEXT.replace("sur AWS", "sur AWS et GCP")
    other_company = COMPANY_TEXT.replace("Votre annonce", "Cette annonce")
    public, _ = fake_models(monkeypatch, public=[public_answer(growth=invented), public_answer(company=other_company)])
    result = write()
    assert result.failure == "" and len(public) == 2 and result.texts[COMPANY] == COMPANY_TEXT
    assert public[1]["sampling"] == {"temperature": 0.5, "seed": config.OLLAMA_SEED + 1}


def test_a_public_text_still_refused_is_a_hole_with_its_last_version(monkeypatch):
    text = COMPANY_TEXT.replace("ajoute un projet concret", "ajoute un projet concret avec PyTorch et S3")
    fake_models(monkeypatch, public=[public_answer(company=text)] * 3)
    result = write()
    assert result.failure == "" and [h.tag for h in result.holes] == [COMPANY] and result.holes[0].text == text
    assert any("'PyTorch' is not in the quotes given" in p for p in result.holes[0].problems)


def test_named_tools_only_with_plurals_and_equivalences():
    assert checks.technical_terms("L'IA, le CV, PyTorch, AWS, OWASP, S3, EC2 et GitLab dès le 1er mars, en 2026.", []) == \
        ["PyTorch", "AWS", "OWASP", "S3", "EC2", "GitLab"]
    assert checks.technical_terms("la sécurité réseau, la détection, la vie privée, le temps réel", config.LETTER_TECH_TERMS) == []
    eq = FR.equivalent_terms
    assert checks.invented_terms("des LLMs", ["un LLM local"], [], eq) == []
    assert checks.invented_terms("du ML", ["apprentissage automatique"], [], eq) == []
    assert checks.invented_terms("en Python et Kubernetes", ["python"], config.LETTER_TECH_TERMS, eq) == ["Kubernetes"]
    assert checks.technical_terms("voir L12 et r1", []) == []


def test_a_forbidden_phrase_is_refused_in_a_public_text(monkeypatch):
    flattering = COMPANY_TEXT.replace("Dans une banque", "Passionné de sécurité, je sais que dans une banque")
    fake_models(monkeypatch, public=[public_answer(company=flattering), public_answer()])
    assert any("forbidden phrase 'passionné'" in p for p in problems_of(write(), COMPANY))


@pytest.mark.parametrize("count, refused", [(35, False), (34, True), (65, False), (66, True)])
def test_budgets_accept_five_words_on_either_side(count, refused):
    text = " ".join(["mot"] * count) + "."
    assert checks.word_count(text) == count and bool(checks.length_problems(text, (40, 60))) is refused


def test_the_growth_text_is_one_sentence(monkeypatch):
    fake_models(monkeypatch, public=[public_answer(growth=GROWTH_TEXT + " Le cloud sur AWS m'intéresse."), public_answer()])
    assert any("2 sentences, exactly one expected" in p for p in problems_of(write(), GROWTH))


def test_quotes_that_do_not_exist_are_refused(monkeypatch):
    bad = public_answer()
    bad["company_paragraph"]["ad_quotes"].append("une culture d'excellence")
    fake_models(monkeypatch, public=[bad, public_answer()])
    assert problems_of(write(), COMPANY) == ["quote not found in the ad: \"une culture d'excellence\""]


@pytest.mark.parametrize("reference, kept, note", [
    (("Réf. SOC-2026-14", "SOC-2026-14"), "SOC-2026-14", ""),
    (("", ""), "", "none given"),
    (("Réf. SOC-2026-99", "SOC-2026-99"), "", "quote not found in the ad"),
    (("Réf. SOC-2026-14", "SOC-2026-15"), "", "is not in its quote"),
    (("Analyste SOC", "Analyste SOC"), "", "does not look like a reference")])
def test_the_reference_is_kept_only_when_checked(monkeypatch, reference, kept, note):
    fake_models(monkeypatch, public=[public_answer(reference=reference)])
    result = write()
    assert result.failure == "" and result.reference == kept and note in result.reference_note


def test_english_in_a_public_text_is_refused_but_not_names(monkeypatch):
    english = COMPANY_TEXT.replace("Dans une banque", "Join our team to build the future. Dans une banque")
    named = COMPANY_TEXT.replace("Dans une banque", "Chez The Fictive Group, dans une banque")
    fake_models(monkeypatch, public=[public_answer(company=english), public_answer(company=named)])
    result = write()
    assert problems_of(result, COMPANY) == ["words of another language (our, team, to, build, the): write everything "
                                            "in the language of the letter; the words of the ad go in the quotes only"]
    assert result.texts[COMPANY] == named and not result.holes


def test_a_public_text_that_talks_about_the_candidate_is_refused(monkeypatch):
    about_me = COMPANY_TEXT.replace("Dans une banque", "Ce poste correspond exactement à mon profil. Dans une banque")
    fake_models(monkeypatch, public=[public_answer(company=about_me), public_answer()])
    problems = problems_of(write(), COMPANY)
    assert any(p.startswith("'mon profil': this text knows nothing of the candidate") for p in problems)


def test_a_sentence_over_35_words_is_refused_in_a_public_text(monkeypatch):
    long = ("Votre annonce décrit un travail concret qui consiste à surveiller les alertes d'un SIEM, à améliorer les "
            "règles de détection, à automatiser les tâches répétitives et à participer à la mise en place d'une "
            "plateforme cloud sur AWS dans une banque. Ce rôle donne du sens au travail.")
    fake_models(monkeypatch, public=[public_answer(company=long), public_answer()])
    first = long.split(". ")[0]
    assert f"sentence of {checks.word_count(first)} words, 35 at most: split it" in problems_of(write(), COMPANY)


# ---------- failures, chains, context ----------

def test_failures(monkeypatch):
    def failing(*args, **kwargs):
        raise llm.LocalCallFailed("timeout")
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", LOCAL_ONLY)
    monkeypatch.setattr(letter_public, "local_call", failing)
    monkeypatch.setattr(letter_texts, "local_call", lambda *a, **k: pytest.fail("contribution asked after a failure"))
    assert write().failure == "public call 1 failed (timeout)"
    assert write_texts({**OFFER, "description": ""}, RESULTS, CATALOG, FR).failure == "no ad text stored for this offer"
    assert "nothing to write about" in write_texts(OFFER, RESULTS[3:], CATALOG, FR).failure


def test_every_cloud_model_failing_falls_back_to_the_local_ones(monkeypatch):
    class Failing:
        def invoke(self, messages):
            raise RuntimeError("503")
    timeouts = []
    def failing_llm(schema, models, timeout, temperature):
        timeouts.append(timeout)
        return Failing()
    monkeypatch.setattr(letter_public, "structured_llm", failing_llm)
    calls = _fake(letter_public, monkeypatch, [public_answer()])
    fake_local(monkeypatch, choice("soc-job", "log-tool"), bridge())
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True), ("ollama", "qwen3:8b", True)])
    assert write().failure == "" and calls[0]["chain"] == [("ollama", "qwen3:8b", True)]
    assert timeouts == [config.LETTER_PUBLIC_TIMEOUT] == [30]
    assert calls[0]["num_ctx"] == config.LETTER_LOCAL_NUM_CTX and calls[0]["max_tokens"] == 800
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True)])
    assert write().failure == "public call 1 failed (no local fallback in LETTER_PUBLIC_CHAIN)"


def test_an_answer_outside_the_schema_is_asked_again(monkeypatch):
    fake_models(monkeypatch, local=[choice("soc-job", "log-tool"), {"words": "x"}, bridge()])
    result = write()
    assert problems_of(result, BRIDGE) == ["answer outside the schema"] and result.failure == ""


@pytest.mark.parametrize("chain", [[("ollama", "gemma4:12b", True), ("gemini", "gemini-3.1-flash-lite", True)],
                                   [("gemini", "gemini-3.1-flash-lite", False), ("ollama", "gemma4:12b", True)]])
def test_a_cloud_model_in_the_letter_local_chain_stops_before_any_call(monkeypatch, chain):
    monkeypatch.setattr(config, "LETTER_LOCAL_CHAIN", chain)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a client was built"))
    monkeypatch.setattr(letter_texts, "public_texts", lambda *a, **k: pytest.fail("the public call was made"))
    with pytest.raises(llm.CloudModelRefused, match="LETTER_LOCAL_CHAIN may only hold local models"):
        write()


def test_the_longest_ad_fits_in_the_context_of_the_public_fallback():
    estimate = lambda text: -(-len(text) // 3)          # noqa: E731  (3 characters per token: safe for French)
    system = letter_public.system_prompt(FR, config.LETTER_WORDS)
    user = letter_public.public_prompt("x" * config.LETTER_AD_MAX_CHARS, [])
    assert estimate(system) + estimate(user) + config.LETTER_LOCAL_MAX_TOKENS_NO_THINK <= config.LETTER_LOCAL_NUM_CTX


def test_the_public_chain_starts_with_the_model_that_answers_then_the_larger_ones():
    names = [model for _, model, _ in config.LETTER_PUBLIC_CHAIN]
    assert names[:4] == ["gemini-3-flash-preview", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen"]
    assert set(names[4:6]) == {"gemini-3.1-flash-lite", "gemini-3.5-flash-lite"} and config.LETTER_PUBLIC_CHAIN[-1][0] == "ollama"


# ---------- the catalog ----------

def test_letter_sentences_in_the_catalog():
    found = parse_catalog("## Projets\n### a\n- ligne: - *A*\n- lettre: Phrase A.\n- mots-clés: x\n### b\n- ligne: - *B*\n"
                          "## Letter\n### job\n- letter: Phrase du poste.\n- keywords: SOC\n")
    assert [(e.id, e.letter, e.keywords) for e in found.letter_entries()] == [("a", "Phrase A.", ["x"]),
                                                                            ("job", "Phrase du poste.", ["SOC"])]
    assert [p.id for p in found.projects] == ["a", "b"] and found.projects[1].letter == ""
    with pytest.raises(checks_catalog_error(), match="job \\(line 2\\): missing letter"):
        parse_catalog("## Lettre\n### job\n- mots-clés: SOC\n## Projets\n### a\n- ligne: - x\n")
    with pytest.raises(checks_catalog_error(), match="'lettre' is for projects"):
        parse_catalog("## Projets\n### a\n- ligne: - x\n## Compétences\n### s\n- catégorie: A\n- élément: B\n- lettre: x\n")
    with pytest.raises(checks_catalog_error(), match="used twice"):
        parse_catalog("## Projets\n### a\n- ligne: - x\n## Lettre\n### a\n- lettre: y\n")


def checks_catalog_error():
    from job_watch.application.catalog import CatalogError
    return CatalogError
