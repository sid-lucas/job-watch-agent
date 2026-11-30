"""Step 3, brick 2: the texts of the letter, written by simulated models and checked by the code.

Two calls: the public texts (company paragraph, growth sentence, reference) from the ad only, and the
contribution from the profile on local models only."""
import json
import re

import pytest

from job_watch import config, llm
from job_watch.application import letter_checks as checks, letter_public, letter_texts
from job_watch.application.letter_lang import letter_language
from job_watch.application.letter_public import COMPANY, GROWTH
from job_watch.application.letter_texts import CONTRIBUTION, write_texts
from job_watch.matching.compare import Matched
from job_watch.matching.profile import ProfileLine, profile_lines, read_profile

FR = letter_language("fr")
PROFILE = read_profile()                                    # fictitious (conftest)
LINES = {line.id: line for line in profile_lines(PROFILE)}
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
CONTRIBUTION_TEXT = ("Depuis 2025, je suis analyste SOC junior dans une banque. Je trie les alertes dans le SIEM "
                     "Splunk et je rédige des règles de détection. J'écris aussi des scripts d'automatisation en "
                     "Python pour gagner du temps sur les tâches répétitives. Ce travail m'a appris à rester calme "
                     "face au volume d'alertes et à documenter chaque décision. Je peux donc contribuer rapidement "
                     "à la surveillance et à l'amélioration de vos règles.")
GROWTH_TEXT = "J'aimerais apprendre à construire une plateforme cloud sur AWS en participant à votre projet."
LOCAL_ONLY = [("ollama", "qwen3:8b", True)]


def public_answer(company=COMPANY_TEXT, growth=GROWTH_TEXT, reference=("Réf. SOC-2026-14", "SOC-2026-14")):
    return {"reference": {"quote": reference[0], "value": reference[1]},
            "company_paragraph": {"ad_quotes": ["Vous surveillez les alertes de notre SIEM et améliorez les règles de détection",
                                                "Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                  "research_quotes": [], "text": company},
            "growth_sentence": {"ad_quotes": ["Vous participerez à la mise en place de notre plateforme cloud sur AWS"],
                                "text": growth}}


def local_answer(text=CONTRIBUTION_TEXT, lines=("L10", "L11", "L12", "L13"), requirements=("r1", "r2")):
    return {"requirements": list(requirements), "profile_lines": list(lines), "text": text}


def _fake(module, monkeypatch, answers):
    calls, queue = [], list(answers)
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None, num_ctx=None, **sampling):
        calls.append({"messages": messages, "chain": chain, "schema": schema, "sampling": sampling,
                      "num_ctx": num_ctx, "max_tokens": max_tokens})
        return json.dumps(queue.pop(0), ensure_ascii=False), "ollama:fake"
    monkeypatch.setattr(module, "local_call", local)
    return calls


def fake_public(monkeypatch, *answers):
    """The public texts on a local-only LETTER_PUBLIC_CHAIN, answered by these."""
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", LOCAL_ONLY)
    return _fake(letter_public, monkeypatch, answers)


def fake_local(monkeypatch, *answers):
    return _fake(letter_texts, monkeypatch, answers)


def fake_models(monkeypatch, public=None, local=None):
    """Both calls answered; one good answer each by default."""
    return fake_public(monkeypatch, *(public or [public_answer()])), fake_local(monkeypatch, *(local or [local_answer()]))


def write(**kwargs):
    return write_texts(OFFER, RESULTS, PROFILE, FR, **kwargs)


def problems_of(result, tag, attempt=0):
    return {c.tag: c.problems for c in [a for a in result.attempts if tag in [c.tag for c in a.checks]][attempt].checks}[tag]


# ---------- good answers ----------

def test_good_answers_are_accepted_one_call_each(monkeypatch):
    public, local = fake_models(monkeypatch)
    result = write()
    assert result.failure == "" and result.calls == 2 and len(public) == 1 and len(local) == 1
    assert result.texts == {COMPANY: COMPANY_TEXT, GROWTH: GROWTH_TEXT, CONTRIBUTION: CONTRIBUTION_TEXT}
    assert result.reference == "SOC-2026-14" and [a.part for a in result.attempts] == ["public", "local"]
    assert local[0]["chain"] is config.LETTER_LOCAL_CHAIN and local[0]["schema"] is letter_texts.ContributionText
    assert public[0]["chain"] == LOCAL_ONLY and public[0]["schema"] is letter_public.PublicDraft
    assert public[0]["sampling"] == {} and local[0]["sampling"] == {}       # first call: default sampling


def test_the_prompts(monkeypatch):
    public, local = fake_models(monkeypatch)
    write()
    system, user = public[0]["messages"][0][1], public[0]["messages"][1][1]
    assert "40 to 60 words" in system and "in French" in system and "Clinique Exemple" in system
    assert "Never write administrative facts" in system
    assert user == letter_public.public_prompt(AD, []) and "<company_research>\n\n</company_research>" in user
    system, user = local[0]["messages"][0][1], local[0]["messages"][1][1]
    assert "70 to 100 words" in system and "Never write administrative facts" in system
    assert "never in the text" in system and "Write a degree exactly as here" in system
    requirements = user.split("<requirements>")[1].split("</requirements>")[0]
    assert "r1 SIEM | profile: L11" in requirements and "r2 Python | profile: L13" in requirements
    assert "Kubernetes" not in requirements and "AWS" not in requirements        # missing, nice: never shown
    assert "<degrees>\nBachelor en informatique, orientation sécurité\nCFC d'informaticien\n</degrees>" in user
    assert "<job>\nAnalyste SOC @ Banque Fictive\n</job>" in user


def test_nothing_personal_reaches_the_cloud(monkeypatch):
    """The public call goes to a (fake) cloud model: no line of the profile, no line id, no verdict,
    no name of the candidate in what is sent."""
    sent = []

    class FakeCloud:
        def invoke(self, messages):
            sent.append("\n".join(text for _, text in messages))
            return letter_public.PublicDraft.model_validate(public_answer())

    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(letter_public, "structured_llm", lambda *a, **k: FakeCloud())
    monkeypatch.setattr(letter_public, "local_call", lambda *a, **k: pytest.fail("public local fallback used"))
    local = fake_local(monkeypatch, local_answer())
    result = write()
    assert result.failure == "" and len(sent) == 1 and AD.split(".")[0] in sent[0]
    cloud = sent[0]
    for line in LINES.values():
        text = line.text.strip("-| #")
        assert len(text) < 12 or text not in cloud, f"profile line {line.id} sent to the cloud"
    assert not re.search(r"(?<!\w)L\d+(?!\w)", cloud) and not re.search(r"(?<!\w)r\d+ ", cloud)
    assert not any(word in cloud for word in ("covered", "partial", "| profile:", "Camille", "Exemple Camille"))
    assert LINES["L10"].text in local[0]["messages"][1][1]                         # the local call has the profile


def test_the_public_prompt_can_only_receive_the_ad():
    import inspect
    assert list(inspect.signature(letter_public.public_prompt).parameters) == ["ad", "research"]
    assert list(inspect.signature(letter_public.public_texts).parameters) == ["ad", "research", "language", "budgets", "log"]


def test_research_quotes_are_checked_against_the_research_block(monkeypatch):
    good = public_answer()
    good["company_paragraph"]["research_quotes"] = ["fondée en 1890"]
    public, _ = fake_models(monkeypatch, public=[good])
    result = write(research=["La Banque Fictive a été fondée en 1890 à Genève."])
    assert result.failure == "" and result.calls == 2
    assert "<company_research>\nLa Banque Fictive a été fondée en 1890" in public[0]["messages"][1][1]


def test_the_examples_of_the_language_pass_the_checks():
    for example in FR.public_examples:
        found = letter_public.check(example.answer, [COMPANY, GROWTH], example.ad, [], FR, config.LETTER_WORDS)
        assert [c.problems for c in found] == [[], []], [c.problems for c in found]
        ref = example.answer["reference"]
        assert checks.reference_problem(ref["value"], ref["quote"], example.ad) == ""
    for example in FR.local_examples:
        lines = {}
        for row in example.profile.splitlines():
            line_id, rest = row.split(" ", 1)
            section, text = rest[1:].split("] ", 1)
            lines[line_id] = ProfileLine(id=line_id, section=section, text=text)
        requirements = {row.split()[0]: Matched(label=row.split()[1], kind="must", category="skill", verdict="covered")
                        for row in example.requirements.splitlines()}
        found = letter_texts.check_contribution(example.answer, requirements, lines, FR, config.LETTER_WORDS)
        assert found.problems == [], found.problems


# ---------- refused, then asked again ----------

def test_a_refused_text_is_asked_again_with_its_reasons_another_temperature_and_seed(monkeypatch):
    invented = CONTRIBUTION_TEXT.replace("le SIEM Splunk", "le SIEM Splunk et sur Kubernetes")
    _, local = fake_models(monkeypatch, local=[local_answer(invented), local_answer(invented), local_answer()])
    result = write()
    assert result.failure == "" and len(local) == 3 and result.texts[CONTRIBUTION] == CONTRIBUTION_TEXT
    reason = "'Kubernetes' is not in the profile lines cited: remove it or cite a line that names it"
    assert problems_of(result, CONTRIBUTION) == [reason]
    for call in local[1:]:
        retry = call["messages"][-1][1]
        assert invented in retry and reason in retry and "a new wording, not the same text" in retry
        assert call["messages"][2] == ("assistant", json.dumps(local_answer(invented), ensure_ascii=False))
    assert [c["sampling"] for c in local] == [{}, {"temperature": 0.5, "seed": config.OLLAMA_SEED + 1},
                                              {"temperature": 0.5, "seed": config.OLLAMA_SEED + 2}]


def test_accepted_public_text_is_kept_while_the_other_is_asked_again(monkeypatch):
    invented = GROWTH_TEXT.replace("sur AWS", "sur AWS et GCP")
    other_company = COMPANY_TEXT.replace("Votre annonce", "Cette annonce")
    public, _ = fake_models(monkeypatch, public=[public_answer(growth=invented), public_answer(company=other_company)])
    result = write()
    assert result.failure == "" and len(public) == 2 and result.texts[COMPANY] == COMPANY_TEXT
    assert public[1]["sampling"] == {"temperature": 0.5, "seed": config.OLLAMA_SEED + 1}
    assert [c.tag for c in result.attempts[1].checks] == [GROWTH]


def test_still_refused_is_a_hole_with_its_last_version(monkeypatch):
    text = COMPANY_TEXT.replace("ajoute un projet concret", "ajoute un projet concret avec PyTorch et S3")
    fake_models(monkeypatch, public=[public_answer(company=text)] * 3)
    result = write()
    assert result.failure == "" and result.calls == 4 and [h.tag for h in result.holes] == [COMPANY]
    assert any("'PyTorch' is not in the quotes given" in p for p in result.holes[0].problems)
    assert any("'S3' is not in" in p for p in result.holes[0].problems)
    assert COMPANY not in result.texts and result.holes[0].text == text and set(result.texts) == {GROWTH, CONTRIBUTION}


# ---------- what the check against invention looks at ----------

def test_named_tools_only_with_plurals_and_equivalences():
    assert checks.technical_terms("L'IA, le CV, PyTorch, AWS, OWASP, S3, EC2 et GitLab dès le 1er mars, en 2026.", []) == \
        ["PyTorch", "AWS", "OWASP", "S3", "EC2", "GitLab"]
    # generic words are not checked: security, network, detection, privacy, real time
    assert checks.technical_terms("la sécurité réseau, la détection, la vie privée, le temps réel", config.LETTER_TECH_TERMS) == []
    eq = FR.equivalent_terms
    assert checks.invented_terms("des LLMs", ["un LLM local"], [], eq) == []
    assert checks.invented_terms("du ML", ["apprentissage automatique"], [], eq) == []
    assert checks.invented_terms("du machine learning", ["ML"], ["machine learning"], eq) == []
    assert checks.invented_terms("en Python et Kubernetes", ["python"], config.LETTER_TECH_TERMS, eq) == ["Kubernetes"]


def test_ids_in_a_text_are_refused_and_never_taken_for_tools(monkeypatch):
    with_ids = CONTRIBUTION_TEXT.replace("des règles de détection.", "des règles de détection (L12, r1).")
    fake_models(monkeypatch, local=[local_answer(with_ids), local_answer()])
    result = write()
    assert problems_of(result, CONTRIBUTION) == ["ids in the text (L12, r1): ids go in the source fields only, "
                                                 "never in the text"]
    assert checks.technical_terms("voir L12 et r1", []) == []


def test_a_forbidden_phrase_and_a_junior_claim_are_refused(monkeypatch):
    flattering = COMPANY_TEXT.replace("Dans une banque", "Passionné de sécurité, je sais que dans une banque")
    claim = CONTRIBUTION_TEXT.replace("Je peux donc", "Mon expertise en statistiques m'aide. Je peux donc")
    fake_models(monkeypatch, public=[public_answer(company=flattering), public_answer()],
                local=[local_answer(claim), local_answer()])
    result = write()
    assert any("forbidden phrase 'passionné'" in p for p in problems_of(result, COMPANY))
    assert any("claim 'expertise'" in p for p in problems_of(result, CONTRIBUTION))
    assert result.failure == "" and not result.holes


@pytest.mark.parametrize("count, refused", [(69, False), (65, False), (64, True), (105, False), (106, True)])
def test_budgets_accept_five_words_on_either_side(count, refused):
    words = (CONTRIBUTION_TEXT + " " + CONTRIBUTION_TEXT).split()[:count]
    text = " ".join(words)
    assert checks.word_count(text) == count
    assert bool(checks.length_problems(text, (70, 100))) is refused


def test_the_growth_text_is_one_sentence(monkeypatch):
    fake_models(monkeypatch, public=[public_answer(growth=GROWTH_TEXT + " Le cloud sur AWS m'intéresse."), public_answer()])
    assert any("2 sentences, exactly one expected" in p for p in problems_of(write(), GROWTH))


# ---------- restraint, element by element ----------

def test_mastery_is_refused_only_on_a_weak_element_of_the_line():
    line = [LINES["L25"]]                       # Python [Pro], Bash [Projet], Java [Cours] (ancien)
    mastery = letter_texts.mastery_problems
    assert mastery("Je maîtrise Python et Bash.", line, FR.mastery_words) == []
    assert mastery("Je maîtrise Java.", line, FR.mastery_words) == [
        "'maîtrise' about java, shown as [Cours] (ancien) in L25: say it modestly (a course, first steps, used a little)"]
    assert mastery("Je maîtrise Python. J'ai suivi un cours de Java.", line, FR.mastery_words) == []
    assert mastery("J'ai une solide expérience de Docker.", [LINES["L17"]], FR.mastery_words) != []
    assert mastery("J'ai une solide expérience de Wazuh.", [LINES["L17"]], FR.mastery_words) == []


def test_mastery_on_a_weak_line_cited_refuses_the_contribution(monkeypatch):
    text = CONTRIBUTION_TEXT.replace("Je peux donc", "Je maîtrise aussi Docker. Je peux donc")
    fake_models(monkeypatch, local=[local_answer(text, lines=("L10", "L11", "L12", "L13", "L17")), local_answer()])
    assert any("'maîtrise' about docker" in p for p in problems_of(write(), CONTRIBUTION))


# ---------- sources and reference ----------

def test_quotes_and_ids_that_do_not_exist_are_refused(monkeypatch):
    bad_public = public_answer()
    bad_public["company_paragraph"]["ad_quotes"].append("une culture d'excellence")
    fake_models(monkeypatch, public=[bad_public, public_answer()],
                local=[local_answer(lines=("L10", "L11", "L12", "L13", "L99"), requirements=("r1", "r7")), local_answer()])
    result = write()
    assert problems_of(result, COMPANY) == ["quote not found in the ad: \"une culture d'excellence\""]
    assert problems_of(result, CONTRIBUTION) == ["'r7' is not a requirement id", "'L99' is not a profile line id"]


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


# ---------- failures and guard ----------

def test_failures(monkeypatch):
    def failing(*args, **kwargs):
        raise llm.LocalCallFailed("timeout")
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", LOCAL_ONLY)
    monkeypatch.setattr(letter_public, "local_call", failing)
    monkeypatch.setattr(letter_texts, "local_call", lambda *a, **k: pytest.fail("contribution asked after a failure"))
    assert write().failure == "public call 1 failed (timeout)"
    assert write_texts({**OFFER, "description": ""}, RESULTS, PROFILE, FR).failure == "no ad text stored for this offer"
    assert "nothing to write about" in write_texts(OFFER, RESULTS[3:], PROFILE, FR).failure


def test_every_cloud_model_failing_falls_back_to_the_local_ones(monkeypatch):
    class Failing:
        def invoke(self, messages):
            raise RuntimeError("503")
    monkeypatch.setattr(letter_public, "structured_llm", lambda *a, **k: Failing())
    calls = _fake(letter_public, monkeypatch, [public_answer()])
    fake_local(monkeypatch, local_answer())
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True), ("ollama", "qwen3:8b", True)])
    assert write().failure == "" and calls[0]["chain"] == [("ollama", "qwen3:8b", True)]
    monkeypatch.setattr(config, "LETTER_PUBLIC_CHAIN", [("gemini", "gemini-fake", True)])
    assert write().failure == "public call 1 failed (no local fallback in LETTER_PUBLIC_CHAIN)"


def test_an_answer_outside_the_schema_is_asked_again(monkeypatch):
    fake_models(monkeypatch, local=[{"text": "Madame, Monsieur"}, local_answer()])
    result = write()
    assert problems_of(result, CONTRIBUTION) == ["answer outside the schema"] and result.failure == ""


@pytest.mark.parametrize("chain", [[("ollama", "qwen3:8b", True), ("gemini", "gemini-3.1-flash-lite", True)],
                                   [("gemini", "gemini-3.1-flash-lite", False), ("ollama", "qwen3:8b", True)]])
def test_a_cloud_model_in_the_letter_local_chain_stops_before_any_call(monkeypatch, chain):
    monkeypatch.setattr(config, "LETTER_LOCAL_CHAIN", chain)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a client was built"))
    monkeypatch.setattr(letter_public, "public_texts", lambda *a, **k: pytest.fail("the public call was made"))
    monkeypatch.setattr(letter_texts, "public_texts", lambda *a, **k: pytest.fail("the public call was made"))
    with pytest.raises(llm.CloudModelRefused, match="LETTER_LOCAL_CHAIN may only hold local models"):
        write()


# ---------- context of the local call ----------

def test_the_contribution_has_its_own_context_size(monkeypatch):
    public, local = fake_models(monkeypatch)
    write()
    assert local[0]["num_ctx"] == config.LETTER_LOCAL_NUM_CTX == 8192
    assert local[0]["max_tokens"] == config.LETTER_LOCAL_MAX_TOKENS
    # the local fallback of the public texts: the same context, without reasoning, so the smaller cap
    assert public[0]["num_ctx"] == config.LETTER_LOCAL_NUM_CTX and public[0]["max_tokens"] == 800


def test_the_longest_ad_fits_in_the_context_of_the_public_fallback():
    """The ad is cut at LETTER_AD_MAX_CHARS: rules, example, the longest ad and the cap fit in the context."""
    estimate = letter_texts.tokens
    system = letter_public.system_prompt(FR, config.LETTER_WORDS)
    user = letter_public.public_prompt("x" * config.LETTER_AD_MAX_CHARS, [])
    assert estimate(system) + estimate(user) + config.LETTER_LOCAL_MAX_TOKENS_NO_THINK <= config.LETTER_LOCAL_NUM_CTX


def test_the_fictitious_contribution_prompt_fits_in_the_context():
    use = letter_texts.context_use(OFFER, letter_texts.shown_requirements(RESULTS), list(LINES.values()), FR,
                                   config.LETTER_WORDS)
    assert letter_texts.context_problem(use) == "" and sum(use.values()) <= config.LETTER_LOCAL_NUM_CTX
    assert set(use) == {"rules and example", "profile", "requirements", "degrees", "job", "generated (max)"}


def test_a_prompt_too_big_is_never_sent_and_says_what_is_too_big(monkeypatch):
    monkeypatch.setattr(config, "LETTER_LOCAL_NUM_CTX", 3500)
    fake_public(monkeypatch, public_answer())
    monkeypatch.setattr(letter_texts, "local_call", lambda *a, **k: pytest.fail("a prompt too big was sent"))
    result = write()
    assert result.failure.startswith("the contribution prompt does not fit in LETTER_LOCAL_NUM_CTX (3500 tokens): ~")
    assert "generated (max) ~3000, rules and example ~" in result.failure and "profile ~" in result.failure


# ---------- part of the profile sent, generation caps ----------

def test_only_part_of_the_profile_is_sent_with_its_ids(monkeypatch):
    _, local = fake_models(monkeypatch)
    logged = []
    write(log=logged.append)
    profile = local[0]["messages"][1][1].split("<profile>\n")[1].split("\n</profile>")[0]
    sent = [row.split(" ", 1)[0] for row in profile.splitlines()]
    # linked by the matching (L11, L12, L13, L24 for the nice AWS) with the job they are under (L10),
    # the education section (L7-L9) and the projects section (L16-L19); never the rest (Résumé, languages...)
    assert sent == ["L7", "L8", "L9", "L10", "L11", "L12", "L13", "L16", "L17", "L18", "L19", "L24"]
    assert "L3 [" not in profile and "nationalité" not in profile and "Langue maternelle" not in profile
    assert any(line.startswith("profile lines sent: 12 of 30 (~") for line in logged)


def test_unlinked_projects_are_left_out_first_when_too_big_then_a_failure_with_each_size(monkeypatch):
    lines = list(LINES.values())
    full = letter_texts.context_use(OFFER, letter_texts.shown_requirements(RESULTS),
                                    letter_texts.sent_lines(RESULTS, lines), FR, config.LETTER_WORDS, lines)
    monkeypatch.setattr(config, "LETTER_LOCAL_NUM_CTX", sum(full.values()) - 1)          # one token too many
    _, local = fake_models(monkeypatch)
    logged = []
    assert write(log=logged.append).failure == ""
    profile = local[0]["messages"][1][1].split("<profile>\n")[1]
    assert "L16 [" not in profile and "L18 [" not in profile and "L19 [" not in profile      # projects not linked
    assert "too big for the context: the projects not linked to a requirement are left out" in logged
    monkeypatch.setattr(config, "LETTER_LOCAL_NUM_CTX", 3000)
    fake_models(monkeypatch)
    failure = write().failure
    assert failure.startswith("the contribution prompt does not fit") and "profile ~" in failure and "degrees ~" in failure


def test_the_generation_cap_follows_the_reasoning(monkeypatch):
    _, local = fake_models(monkeypatch)
    write()
    assert config.MATCH_THINK and local[0]["max_tokens"] == config.LETTER_LOCAL_MAX_TOKENS == 3000
    monkeypatch.setattr(config, "MATCH_THINK", False)
    _, local = fake_models(monkeypatch)
    logged = []
    write(log=logged.append)
    assert local[0]["max_tokens"] == config.LETTER_LOCAL_MAX_TOKENS_NO_THINK == 800
    assert any("+ 800 generated at most" in line for line in logged)                     # the size check uses it too


def test_the_fallback_without_reasoning_gets_the_smaller_cap(monkeypatch):
    fake_public(monkeypatch, public_answer())
    calls = []
    def local(messages, max_tokens, timeout, think=False, **kwargs):
        calls.append((think, max_tokens))
        if think:
            raise llm.LocalCallFailed("too long")
        return json.dumps(local_answer(), ensure_ascii=False), "ollama:fake"
    monkeypatch.setattr(letter_texts, "local_call", local)
    assert write().failure == "" and calls == [(True, 3000), (False, 800)]


def test_the_public_chain_starts_with_the_larger_models():
    names = [model for _, model, _ in config.LETTER_PUBLIC_CHAIN]
    assert names[:4] == ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-4-hydrogen"]
    assert set(names[4:6]) == {"gemini-3.1-flash-lite", "gemini-3.5-flash-lite"} and config.LETTER_PUBLIC_CHAIN[-1][0] == "ollama"


# ---------- public texts: French, about the job, short sentences ----------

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
    assert any(p.startswith("'correspond exactement'") for p in problems)


def test_a_sentence_over_35_words_is_refused_in_a_public_text(monkeypatch):
    long = ("Votre annonce décrit un travail concret qui consiste à surveiller les alertes d'un SIEM, à améliorer les "
            "règles de détection, à automatiser les tâches répétitives et à participer à la mise en place d'une "
            "plateforme cloud sur AWS dans une banque. Ce rôle donne du sens au travail.")
    fake_models(monkeypatch, public=[public_answer(company=long), public_answer()])
    first = long.split(". ")[0]
    assert checks.word_count(first) > 35
    assert f"sentence of {checks.word_count(first)} words, 35 at most: split it" in problems_of(write(), COMPANY)
