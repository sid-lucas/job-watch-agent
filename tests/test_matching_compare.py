"""Matching brick 2: requirements compared with the fictitious profile (examples/profile_example.md).

No LLM: fake local models. Rules of the code (quotes, levels, options, years), storage in
matching.db only, and the guarantee that the profile and the matching answers never reach a cloud model.
"""
import ast
import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessageChunk
from langchain_core.runnables import RunnableLambda

from job_watch import config, llm
from job_watch.matching import compare, store
from job_watch.matching.profile import (Level, language_level, language_name, line_level, numbered, profile_lines,
                                        read_profile, section_key, total_years)
from job_watch.matching.requirements import Requirement, Requirements

PROFILE = read_profile()            # the fictitious profile (conftest)
ROOT = Path(__file__).resolve().parents[1]     # the checkout
SRC = ROOT / "src"


def req(label, kind="must", category="skill", options=(), min_years=None, quote="the ad"):
    return Requirement(quote=quote, kind=kind, category=category, label=label, options=list(options),
                       min_years=min_years, level="")


def answer(verdict, lines=(), reason="r"):
    return {"reason": reason, "profile_lines": list(lines), "verdict": verdict}


def judge(requirements, answers):
    return compare.judge_all(requirements, answers, PROFILE)


# ---------- reading the profile in code ----------

def test_numbered_lines_with_their_section():
    lines = {line.id: line for line in profile_lines(PROFILE)}
    assert (lines["L1"].section, lines["L1"].text) == ("0. Résumé", "- Expérience totale : 2 ans (dont 1 an en sécurité)")
    assert lines["L34"].section == "6. Langues" and "Anglais" in lines["L34"].text
    assert not any(line.text.startswith("## ") or set(line.text) <= set("|-: ") for line in lines.values())
    assert numbered(list(lines.values())).splitlines()[15] == ("L16 [2. Expérience professionnelle] - Tri des alertes "
                                                              "dans le SIEM [Pro] : Splunk [Pro]")
    assert section_key("0. Résumé") == "resume" and section_key("2. Expérience professionnelle") == "experience professionnelle"


def test_level_of_a_line_for_a_requirement():
    assert line_level("- Scripts d'automatisation en Python [Pro]", ["Python"]).level == "Pro"
    several = "- Développement : Python [Pro], Bash [Projet], Java [Cours] (ancien)"
    assert line_level(several, ["Python"]) == Level(level="Pro", old=False)       # "(ancien)" is Java's
    assert line_level(several, ["Java"]) == Level(level="Cours", old=True)
    assert line_level(several, ["Kubernetes"]) == Level(others=["Pro", "Projet", "Cours"])   # none named
    assert line_level("- Support Windows et Active Directory [Pro] (ancien)", ["Linux"]) == Level(level="Pro", old=True)
    assert line_level("- Sécurité défensive : SIEM [Pro], réponse à incident [Labo]", ["Incident response",
                                                                                    "réponse incident"]).level == "Labo"
    assert line_level("| Bachelor en informatique | Haute école |", ["Bachelor"]) == Level(untagged=True)


def test_language_levels():
    assert [language_level(t) for t in ("C1", "fluent", "courant", "notions", "débutant", "B2")] == [5, 5, 5, 2, 1, 4]
    assert language_level("| Français | Langue maternelle | |") == 7
    assert language_level("| Anglais | C1 | Certificat fictif C1 (2024) |") == 5
    assert language_level("| Allemand | A2 | Cours de l'école |") == 2
    assert language_level("") is None and language_name(7) == "native" and language_name(4) == "B2"


def test_total_experience_from_the_summary():
    assert total_years(PROFILE) == 2
    assert total_years("## 1. Formation\n- Expérience totale : 9 ans") is None      # not in the summary


# ---------- rules of the code ----------

def test_the_code_reads_the_lines_the_model_names():
    results = judge([req("Kubernetes"), req("Rust"), req("Python")], {
        "r1": answer("covered", ["L99"]),                     # no such line
        "r2": answer("missing"),
        "r3": answer("covered", ["L18", "L30"])})
    assert [m.verdict for m in results] == ["unknown", "missing", "covered"]
    assert results[0].notes == ["line ids not in the profile: L99", "no line of the profile: unknown"]
    assert results[2].line.id == "L18" and results[2].level.level == "Pro"
    [result] = judge([req("Python")], {"r1": answer("covered", ["l18"])})          # case of the id ignored
    assert result.line.id == "L18"


def test_each_category_accepts_only_its_sections():
    results = judge([req("French", category="language"), req("Bachelor", category="education"),
                     req("SOC experience", category="experience", min_years=1),
                     req("Model benchmarking"), req("Security+", category="certification")], {
        "r1": answer("covered", ["L3"]),                      # "nationalité suisse" does not prove French
        "r2": answer("covered", ["L13"]),
        "r3": answer("covered", ["L25"]),                     # a CTF is not years of work
        "r4": answer("covered", ["L27"]),                     # other categories: any section
        "r5": answer("covered", ["L2"])})
    assert [m.verdict for m in results] == ["unknown", "covered", "unknown", "covered", "covered"]
    assert results[0].notes == ["L3 (0. Résumé) cannot prove a language: covered -> unknown"]
    [kept] = judge([req("SOC experience", category="experience", min_years=1)], {"r1": answer("covered", ["L25", "L15"])})
    assert (kept.verdict, kept.line.id) == ("covered", "L15")                # the accepted line is used


def test_languages_are_compared_by_level():
    def language(label, level, line):
        [result] = judge([req(label, category="language") .model_copy(update={"level": level})],
                         {"r1": answer("covered", [line])})
        return result.verdict
    assert language("English", "C1", "L34") == "covered"
    assert language("English", "C2", "L34") == "partial"                   # one level below
    assert language("German", "B2", "L35") == "missing"                    # A2 for B2
    assert language("French", "C2", "L33") == "covered"                    # native above C2
    assert language("German", "", "L35") == "covered"                      # no level asked: the model's verdict
    [result] = judge([req("German", category="language").model_copy(update={"level": "notions"})],
                     {"r1": answer("missing", ["L35"])})
    assert result.verdict == "covered"                                     # the code reads the level, not the model


def test_weak_or_old_levels_cap_a_must_requirement_at_partial():
    results = judge([req("Java"), req("Java", kind="nice"), req("Azure"), req("Active Directory")], {
        "r1": answer("covered", ["L30"]), "r2": answer("covered", ["L30"]), "r3": answer("covered", ["L29"]),
        "r4": answer("covered", ["L20"])})
    assert [m.verdict for m in results] == ["partial", "covered", "partial", "partial"]
    assert results[0].notes == ["level [Cours] (ancien): covered -> partial"]


def test_the_strongest_accepted_line_gives_the_level():
    [result] = judge([req("Python")], {"r1": answer("covered", ["L30", "L24", "L18"])})
    assert result.level.level == "Pro" and result.line.id == "L30"


def test_a_requirement_with_options_is_covered_when_one_option_is():
    requirement = req("SIEM", category="tool", options=["QRadar", "Splunk", "Sentinel"])
    assert compare.answer_ids([req("Python"), requirement]) == [["r1"], ["r2_o1", "r2_o2", "r2_o3"]]
    [result] = judge([requirement], {"r1_o1": answer("missing"), "r1_o2": answer("covered", ["L16"]),
                                     "r1_o3": answer("unknown")})
    assert (result.verdict, result.option, result.level.level) == ("covered", "Splunk", "Pro")


def test_min_years_above_the_total_experience_caps_at_partial():
    results = judge([req("SOC experience", category="experience", min_years=3),
                     req("SOC experience", category="experience", min_years=1)],
                    {"r1": answer("covered", ["L15"]), "r2": answer("covered", ["L15"])})
    assert [m.verdict for m in results] == ["partial", "covered"]
    assert results[0].notes == ["total experience 2 years < 3: covered -> partial"]


def test_an_answer_outside_the_schema_is_unknown():
    [result] = judge([req("Python")], {"r1": {"verdict": "yes"}})
    assert result.verdict == "unknown"
    [result] = judge([req("Python")], {})
    assert result.verdict == "unknown"


def test_the_schema_has_one_required_field_per_requirement_or_option():
    schema = compare.schema_for([req("Python"), req("Cloud", options=["AWS", "Azure"])]).model_json_schema()
    assert schema["required"] == ["r1", "r2_o1", "r2_o2"]


def test_the_profile_is_sent_numbered():
    prompt = compare.user_prompt([req("Python")], PROFILE)
    assert "L18 [2. Expérience professionnelle] - Scripts d'automatisation en Python [Pro]" in prompt


def test_professional_experience_is_not_covered_by_projects():
    def experience(label, quote, lines):
        [result] = judge([req(label, category="experience", quote=quote)], {"r1": answer("covered", lines)})
        return result
    projects = experience("Production software experience", "Experience delivering production software", ["L24"])
    assert projects.verdict == "partial"
    assert projects.notes == ["professional experience asked, shown only by projects or courses: covered -> partial"]
    assert experience("Production frontend experience", "built things", ["L22"]).verdict == "partial"   # label
    assert experience("Production software experience", "production software", ["L18"]).verdict == "covered"  # [Pro]
    assert experience("Professional SOC work", "in a SOC", ["L15"]).verdict == "covered"    # section, no level
    assert experience("Log analysis", "Experience analysing logs", ["L24"]).verdict == "covered"   # no context
    assert experience("Berufserfahrung im Support", "Berufserfahrung im Support", ["L24"]).verdict == "partial"
    assert experience("Expérience professionnelle", "expérience en entreprise", ["L25"]).verdict == "partial"


def test_light_is_treated_as_old():
    docker = line_level("- Wazuh [Projet], Suricata [Projet], Docker [Projet] (léger)", ["Docker"])
    assert (docker.level, docker.light, docker.faint, docker.text()) == ("Projet", True, True, "[Projet] (léger)")
    assert line_level("- Wazuh [Projet], Suricata [Projet], Docker [Projet] (léger)", ["Wazuh"]).light is False
    must, nice = judge([req("Docker", category="tool"), req("Docker", kind="nice", category="tool")],
                       {"r1": answer("covered", ["L22"]), "r2": answer("covered", ["L22"])})
    assert must.verdict == "partial" and must.notes == ["level [Projet] (léger): covered -> partial"]
    assert nice.verdict == "covered" and compare.level_factor(nice.level) == config.MATCH_LEVEL_VALUES["Labo"]


# ---------- score ----------

def test_a_covered_value_depends_on_the_level_of_its_line():
    requirements = [req("Python"), req("Wazuh", kind="nice", category="tool"), req("Burp Suite", kind="nice")]
    results = judge(requirements, {"r1": answer("covered", ["L18"]), "r2": answer("covered", ["L22"]),
                                   "r3": answer("covered", ["L28"])})
    assert [compare.value(m) for m in results] == [1.0, 0.8, 0.6]           # Pro, Projet, Labo
    # 2 x 1.0 + 1 x 0.8 + 1 x 0.6 over 4
    assert compare.score(requirements, results, PROFILE).parts.coverage == round(100 * 3.4 / 4, 1)
    [no_level] = judge([req("Bachelor", category="education")], {"r1": answer("covered", ["L13"])})
    assert compare.value(no_level) == 1.0

def test_match_score_weights_and_values():
    requirements = [req("Python"), req("Go"), req("Terraform", kind="nice"), req("Team player", category="soft_skill"),
                    req("Rust")]
    results = judge(requirements, {"r1": answer("covered", ["L18"]), "r2": answer("partial", ["L30"]),
                                   "r3": answer("missing"), "r4": answer("unknown"), "r5": answer("missing")})
    # must 2 x (1 + 0.5 + 0), nice 1 x 0; the unknown soft skill left out: 3 / 7
    assert compare.score(requirements, results, PROFILE).parts.coverage == round(100 * 3 / 7, 1)
    assert compare.score([], [], PROFILE).parts.coverage == 0


def test_blocking_gaps_and_the_eligibility_of_the_ad():
    german = req("German", category="language").model_copy(update={"level": "B2"})
    requirements = [german, req("German", kind="nice", category="language"),
                    req("SOC", category="experience", min_years=5, quote="5 years in a SOC"),
                    req("SOC", category="experience", min_years=4, quote="4 years of professional experience"),
                    req("SOC", category="experience", min_years=3, quote="3 years in security"),
                    req("SOC", kind="nice", category="experience", min_years=9, quote="ideally 9 years")]
    results = judge(requirements, {"r1": answer("covered", ["L35"]), "r2": answer("missing"),
                                   "r3": answer("covered", ["L15"]), "r4": answer("covered", ["L15"]),
                                   "r5": answer("covered", ["L15"]), "r6": answer("missing")})
    found = compare.score(requirements, results, PROFILE, "SOC Analyst")
    assert found.blocking == ["German B2: missing"]                                         # Check
    assert found.excluded == ['5 years required: "5 years in a SOC"',                       # Not eligible: 3 or more
                              '4 years required: "4 years of professional experience"',
                              '3 years required: "3 years in security"']
    assert found.parts.capped == []                                                         # a nice one: never


# ---------- local calls, storage ----------

class LocalModel:
    """A fake local model answering every id of the schema it receives (or reasoning too long)."""

    def __init__(self, verdicts=None, too_long_with_reasoning=False):
        self.verdicts, self.too_long = verdicts or {}, too_long_with_reasoning
        self.calls = []

    def __call__(self, messages, max_tokens, timeout, think=False, schema=None, chain=None):
        self.calls.append({"messages": messages, "think": think, "chain": chain})
        if self.too_long and think:
            raise llm.LocalCallFailed("too long")
        ids = schema.model_json_schema()["required"]
        return json.dumps({i: self.verdicts.get(i, answer("covered", ["L18"])) for i in ids}), "ollama:fake"


OFFER = {"company": "Bank", "key": "a"}


def test_answers_are_stored_in_matching_db_and_reused(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    model = LocalModel()
    monkeypatch.setattr(compare, "local_call", model)
    requirements = [req("Python")]
    first = compare.match_offer(OFFER, requirements, PROFILE)
    assert first.results[0].verdict == "covered" and not first.reused and len(model.calls) == 1
    assert model.calls[0]["think"] is config.MATCH_THINK and model.calls[0]["chain"] is None   # MATCH_CHAIN
    assert store.stored("Bank", "a")["model"] == "ollama:fake"
    assert store.all_stored()[0]["basis"] == compare.basis_id(requirements, PROFILE)
    assert compare.match_offer(OFFER, requirements, PROFILE).reused and len(model.calls) == 1
    compare.match_offer(OFFER, requirements, PROFILE, refresh=True)
    assert len(model.calls) == 2
    compare.match_offer(OFFER, requirements, PROFILE + "\n- Rust [Projet]")       # profile changed
    assert len(model.calls) == 3
    compare.match_offer(OFFER, [req("Python"), req("Go")], PROFILE + "\n- Rust [Projet]")   # requirements changed
    assert len(model.calls) == 4


def test_reasoning_too_long_is_replaced_by_one_call_without_reasoning(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "matching.db")
    monkeypatch.setattr(config, "MATCH_THINK", True)
    model = LocalModel(too_long_with_reasoning=True)
    monkeypatch.setattr(compare, "local_call", model)
    assert compare.match_offer(OFFER, [req("Python")], PROFILE).results[0].verdict == "covered"
    assert [c["think"] for c in model.calls] == [True, False]


def test_a_timeout_with_reasoning_is_replaced_by_one_call_without_reasoning(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "matching.db")
    monkeypatch.setattr(config, "MATCH_THINK", True)
    calls = []
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None):
        calls.append(think)
        if think:
            raise llm.LocalCallFailed("timeout")
        return json.dumps({"r1": answer("covered", ["L18"])}), "ollama:fake"
    monkeypatch.setattr(compare, "local_call", local)
    lines = []
    assert compare.match_offer(OFFER, [req("Python")], PROFILE, log=lines.append).results[0].verdict == "covered"
    assert calls == [True, False] and "reasoning timeout: one call without reasoning instead" in lines


def test_a_timeout_fails_the_offer_and_nothing_is_stored(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "matching.db")
    def timeout(*args, **kwargs):
        raise llm.LocalCallFailed("timeout")
    monkeypatch.setattr(compare, "local_call", timeout)
    assert compare.match_offer(OFFER, [req("Python")], PROFILE).failure == "timeout"
    assert store.stored("Bank", "a") is None


def test_stored_matches_are_scored_again_without_any_call(monkeypatch, tmp_path):
    from job_watch.offers import storage
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    ad = "Strong Python skills. Experience with Wazuh."
    storage.save_offers([{"company": "Bank", "key": k, "link": "", "title": f"{'Senior ' if k == 'c' else ''}Job {k}",
                          "description": ad, "source": "career_site", "score": 50, "status": "new", "reasons": []}
                         for k in "abc"])
    raw = [{"quote": "Strong Python skills", "kind": "must", "category": "skill", "label": "Python", "options": [],
            "min_years": None, "level": ""},
           {"quote": "Experience with Wazuh", "kind": "nice", "category": "tool", "label": "Wazuh", "options": [],
            "min_years": None, "level": ""}]
    for key in "abc":
        storage.save_requirements("Bank", key, raw, "m", "p")
    requirements = [Requirement(**r) for r in raw]
    answers = {"r1": answer("covered", ["L18"]), "r2": answer("covered", ["L22"])}
    store.save("Bank", "a", answers, "m", "p", 50.0, [], compare.basis_id(requirements, PROFILE))
    store.save("Bank", "b", answers, "m", "p", 50.0, [], "other basis")          # requirements changed since
    store.save("Bank", "c", answers, "m", "p", 50.0, [])                         # before the basis: ids checked
    monkeypatch.setattr(compare, "local_call", lambda *a, **k: pytest.fail("no LLM call"))
    dry = compare.rescore_all(PROFILE, write=False)
    assert dry.rescored == 2 and store.scores()[("Bank", "a")][0] == 50.0       # nothing written
    monkeypatch.setattr(config.SETTINGS.signals, "negative", ["senior"])
    report = compare.rescore_all(PROFILE)
    coverage = 100 * (2 * 1.0 + 1 * 0.8) / 3
    expected = round((coverage + config.ROLE_FIT["unknown"]) / 2, 1)                   # weights 0.5 and 0.5
    senior = round((coverage + config.ROLE_FIT["unknown"] + config.SIGNAL_POINTS["negative"]) / 2, 1)
    assert store.scores()[("Bank", "a")][0] == expected and store.scores()[("Bank", "c")][0] == senior
    assert store.scores()[("Bank", "c")][3]["negative"] == ["senior"]                   # the parts stored
    assert report.changes == [f"Bank | Job a: 50.0% -> {expected}%", f"Bank | Senior Job c: 50.0% -> {senior}%"]
    assert report.not_rescored == ["Bank | Job b: requirements or profile changed (job-watch match)"]
    assert report.not_eligible == ['Bank | Senior Job c: senior position (title): "Senior Job c"']
    assert store.scores()[("Bank", "c")][2] == ['senior position (title): "Senior Job c"']     # stored


def test_matching_db_is_refused_with_a_cloud_model_in_the_match_chain(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "matching.db")
    monkeypatch.setattr(config, "MATCH_CHAIN", [("gemini", "g", False), ("ollama", "qwen3:8b", True)])
    with pytest.raises(SystemExit, match="only hold local models"):
        store.stored("Bank", "a")
    assert not (tmp_path / "matching.db").exists()


# ---------- the profile and the matching never reach a cloud model ----------

class Clients:
    """Fake clients for every provider: cloud ones record their prompts and extract requirements,
    local ones answer the comparison as a stream."""

    def __init__(self):
        self.cloud_prompts, self.local_prompts = [], []

    def __call__(self, provider, model, think=None, max_tokens=None, timeout=None):
        if provider not in config.LOCAL_PROVIDERS:
            return self._cloud()
        return self._local()

    def _cloud(self):
        clients = self
        class Cloud:
            def with_structured_output(self, schema):
                def reply(messages):
                    clients.cloud_prompts.append(str(messages))
                    return Requirements(requirements=[Requirement(
                        quote="Strong Python skills", kind="must", category="skill", label="Python", options=[],
                        min_years=None, level="")])
                return RunnableLambda(reply)
        return Cloud()

    def _local(self):
        clients = self
        class Local:
            def stream(self, messages, **options):
                clients.local_prompts.append(str(messages))
                ids = options["format"]["required"]
                yield AIMessageChunk(content=json.dumps({i: answer("covered", ["L18"]) for i in ids}),
                                     response_metadata={"done_reason": "stop"})
        return Local()


def test_the_profile_and_the_matching_answers_never_go_to_a_cloud_prompt(monkeypatch, tmp_path, capsys):
    from job_watch.offers import storage
    from job_watch.cli import match as match_offers
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    clients = Clients()
    monkeypatch.setattr(llm, "_client", clients)
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "Dev", "location": "Geneva",
                          "description": "Strong Python skills. German is a plus.", "source": "career_site",
                          "score": 90, "status": "new", "reasons": []}])
    for run in range(2):                                  # extracted and compared, then both reused
        match_offers.main(["--top", "1"] + (["--refresh"] if run else []))
    out = capsys.readouterr().out
    assert "match 75% | step 1 score 90" in out                            # coverage 100, role fit 50 and "must: 1 covered, 0 partial, 0 missing, 0 unknown" in out
    assert "strengths: Python" in out and "L18" not in out                  # the detail only with --details
    match_offers.main(["--top", "1", "--details"])
    assert "L18 - Scripts d'automatisation en Python [Pro]" in capsys.readouterr().out
    assert len(clients.cloud_prompts) == 1 and len(clients.local_prompts) == 2
    assert list(store.scores()) == [("Bank", "a")] and store.scores()[("Bank", "a")][:3] == (75.0, [], [])
    stored_answers = json.dumps(store.stored("Bank", "a")["answers"], ensure_ascii=False)
    profile_lines = [line.strip() for line in PROFILE.splitlines() if len(line.strip()) > 12]
    for prompt in clients.cloud_prompts:
        assert not any(line in prompt for line in profile_lines)
        assert "Python [Pro]" not in prompt and stored_answers not in prompt and "L18" not in prompt
    assert any("Banque Fictive SA" in prompt for prompt in clients.local_prompts)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {f"{node.module}.{a.name}" for a in node.names} | {node.module or ""}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
    return names


def test_only_the_matching_package_opens_matching_db_and_reads_the_profile():
    personal = ("MATCH_DB_PATH", "PROFILE_PATH", "CATALOG_PATH", "OLD_CATALOG_PATH", "CV_TEMPLATE_PATH", "TEMPLATES_DIR",
                "APPLICATIONS_DIR", "PERSONAL_DIR")
    for path in [*SRC.glob("job_watch/**/*.py"), *ROOT.glob("evals/*.py"), ROOT / "main.py"]:
        relative = path.relative_to(SRC if path.is_relative_to(SRC) else ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        if relative.startswith(("job_watch/matching/", "job_watch/application/")) or relative == "job_watch/config.py":
            continue
        if relative in ("evals/check_verdicts.py",      # the verdicts of the user: judged again, no model at all
                        "evals/check_audit.py",         # an audit of the user: the results read, no model at all
                        "evals/redo_causes.py"):        # why matches are ↻: counts only, no model at all
            assert not any(i.startswith("job_watch.llm") for i in _imports(path)), relative
            continue
        assert not any(name in text for name in personal), relative
        imports = _imports(path)
        if relative in ("job_watch/cli/match.py", "job_watch/cli/generate.py",
                        "job_watch/cli/forget_company.py",      # deletes rows of a company, reads none
                        "job_watch/cli/doctor.py"):             # the facts of the profile, shown locally
            continue
        if relative == "job_watch/tui/data.py":     # the match percent only
            imports -= {"job_watch.matching.store", "job_watch.matching.store.scores",
                        "job_watch.matching.store.statuses", "job_watch.matching.store.set_status",   # the statuses
                        "job_watch.matching.store.link_states", "job_watch.matching.store.meta",   # link checks
                        "job_watch.application.document", "job_watch.application.document.Generated",
                        "job_watch.application.document.generated_for",   # whether a CV or letter exists
                        "job_watch.application.files", "job_watch.application.files.EditableFile",
                        "job_watch.application.files.editable_files",   # paths handed to $EDITOR, never read
                        "job_watch.application.run", "job_watch.application.run.Generation",
                        "job_watch.application.run.What", "job_watch.application.run.generate"}   # write them: the
                        # app gives an offer id, gets a folder and failures back, never the profile or catalog
        assert not any(i.startswith(("job_watch.matching.store", "job_watch.matching.compare",
                                     "job_watch.matching.profile", "job_watch.application")) for i in imports), relative


def test_the_modules_that_read_personal_data_have_no_cloud_access():
    cloud = {"job_watch.llm.structured_llm", "job_watch.llm.tool_llm", "job_watch.llm.call_with_retry",
             "job_watch.llm._client", "job_watch.llm.llm_chain", "job_watch.llm.cloud_models"}
    for path in ("matching/compare.py", "matching/store.py", "matching/profile.py", "matching/eligibility.py", "application/catalog.py",
                 "application/cv.py", "tui/data.py", "tui/app.py", "tui/home.py", "tui/offers.py", "tui/editor.py", "tui/tabs.py", "tui/run_base.py", "tui/collect.py", "tui/match.py", "tui/generate.py", "tui/table.py", "tui/companies.py", "tui/quotas.py", "tui/add_company.py", "tui/detail.py", "tui/ad_clean.py", "quota.py", "cli/doctor.py"):
        imports = _imports(SRC / "job_watch" / path)
        assert not imports & cloud, path


def test_the_statuses_of_the_offers_are_kept_next_to_the_matches(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    assert store.statuses() == {} and not (tmp_path / "personal").exists()        # nothing created by a read
    store.set_status("Bank", "a", "seen")
    store.set_status("Bank", "b", "dismissed")
    store.set_status("Bank", "a", "dismissed")
    assert store.statuses() == {("Bank", "a"): "dismissed", ("Bank", "b"): "dismissed"}
    store.set_status("Bank", "b", "new")                                          # new again (its link checks kept)
    assert store.statuses() == {("Bank", "a"): "dismissed", ("Bank", "b"): "new"}
    store.record_link("Bank", "c", note="HTTP 404", checked=True, status="closed")
    store.record_link("Bank", "d", absences=1)
    states = store.link_states()
    assert states[("Bank", "c")]["status"] == "closed" and states[("Bank", "c")]["note"] == "HTTP 404"
    assert states[("Bank", "c")]["checked"] and states[("Bank", "d")] == {"status": "new", "checked": "", "note": "",
                                                                           "absences": 1}
    assert store.meta("links_fully_checked") == ""
    store.set_meta("links_fully_checked", "2026-12-01")
    assert store.meta("links_fully_checked") == "2026-12-01"
    with pytest.raises(ValueError):
        store.set_status("Bank", "a", "applied")


# ---------- eligibility fields of the requirements ----------

def test_a_requirement_without_eligibility_keeps_the_fingerprint_of_before():
    import hashlib
    requirements = [req("Python"), req("Wazuh", kind="nice", category="tool")]
    before = [{"quote": r.quote, "kind": r.kind, "category": r.category, "label": r.label, "options": r.options,
               "min_years": r.min_years, "level": r.level} for r in requirements]          # the dump before them
    from job_watch.matching.profile import profile_id
    expected = hashlib.sha256(json.dumps([before, profile_id(PROFILE)], sort_keys=True,
                                         ensure_ascii=False).encode()).hexdigest()[:12]
    assert compare.basis_id(requirements, PROFILE) == expected                # stored answers stay usable
    seniority = requirements[0].model_copy(update={"condition": "seniority"})
    assert compare.basis_id([seniority, requirements[1]], PROFILE) != expected


def test_an_availability_is_never_counted_nor_a_gap():
    available = req("Available immediately", category="other").model_copy(update={"condition": "availability"})
    requirements = [req("Python"), available]
    results = judge(requirements, {"r1": answer("covered", ["L18"]), "r2": answer("missing")})
    assert results[1].verdict == "missing" and not results[1].counted and compare.weight(results[1]) == 0
    assert compare.score(requirements, results, PROFILE).parts.coverage == 100.0


# ---------- values of the levels, unknown requirements ----------

def test_the_factor_of_a_line_by_its_tag_its_marks_or_no_tag(monkeypatch):
    factor = compare.level_factor
    assert factor(Level(level="Projet"), "skill") == 0.8 and factor(Level(level="Cours"), "skill") == 0.5
    assert factor(Level(level="Pro", old=True), "skill") == 0.6                   # the lowest of tag and mark
    assert factor(Level(others=["Pro", "Labo"]), "skill") == 0.6                   # several, none named: lowest
    assert factor(Level(untagged=True), "skill") == 0 and factor(Level(untagged=True), "tool") == 0
    assert factor(Level(untagged=True), "language") == 1.0 and factor(Level(untagged=True), "education") == 1.0
    monkeypatch.setattr(config, "MATCH_LEVEL_VALUES", {**config.MATCH_LEVEL_VALUES, "Projet": 1.0})
    assert factor(Level(level="Projet"), "skill") == 1.0                           # user_config.toml, [match_levels]


def test_a_skill_shown_by_a_line_without_any_tag_counts_nothing():
    requirements = [req("Intrusion detection"), req("Intrusion detection", category="experience")]
    untagged = [line.id for line in profile_lines(PROFILE) if "Travail de bachelor" in line.text][0]
    results = judge(requirements, {"r1": answer("covered", [untagged]), "r2": answer("covered", [untagged])})
    assert [compare.value(m) for m in results] == [0.0, 1.0]
    partial = judge(requirements[:1], {"r1": answer("partial", [untagged])})
    assert compare.value(partial[0]) == 0.0


def test_unknown_requirements_are_left_out_and_too_many_make_the_label_check(monkeypatch):
    monkeypatch.setattr(config, "MATCH_UNKNOWN_MAX", 0.25)
    requirements = [req("Python"), req("Rust"), req("Go"), req("Team player", category="soft_skill")]
    one = judge(requirements, {"r1": answer("covered", ["L18"]), "r2": answer("unknown"), "r3": answer("covered", ["L18"]),
                               "r4": answer("unknown")})
    found = compare.score(requirements, one, PROFILE)
    assert found.parts.coverage == 100.0 and found.blocking == [
        "1 of 3 must requirements unknown: the percent leaves them out"]          # 1/3 > 0.25, soft skill apart
    monkeypatch.setattr(config, "MATCH_UNKNOWN_MAX", 0.34)
    assert compare.score(requirements, one, PROFILE).blocking == []


# ---------- the parts of the percent: coverage, role fit, signals (3.7.0) ----------

@pytest.fixture
def signals(monkeypatch):
    monkeypatch.setattr(config.SETTINGS.signals, "positive", ["junior", "SOC", "SIEM", "entry level"])
    monkeypatch.setattr(config.SETTINGS.signals, "negative", ["senior", "lead", "proven track record", "(m/w/d)"])


def test_signals_are_whole_words_with_points_capped_by_kind(signals):
    assert compare.role_fit("Analyst", "") == (50.0, [], [])                    # role unknown, nothing found
    assert compare.role_fit("Junior SOC Analyst", "Our SIEM...") == (70.0, ["junior", "SOC", "SIEM"], [])  # +30 -> +20
    assert compare.role_fit("Lead (m/w/d)", "Senior, with a proven track record")[0] == 20.0        # -60 -> -30
    assert compare.role_fit("Junior Analyst", "Leading the SOCIAL team")[1:] == (["junior"], [])     # whole words


def test_the_percent_weighs_coverage_and_role_fit_from_the_settings(signals, monkeypatch):
    requirements = [req("Python")]
    results = judge(requirements, {"r1": answer("covered", ["L18"])})
    found = compare.score(requirements, results, PROFILE, "Junior SOC Analyst", "SIEM and Python")
    assert found.parts.coverage == 100.0 and found.parts.role_fit == 70.0 and found.percent == 85.0
    assert found.parts.positive == ["junior", "SOC", "SIEM"] and found.parts.role == "unknown"
    monkeypatch.setattr(config, "MATCH_ROLE_WEIGHT", 0.0)
    assert compare.score(requirements, results, PROFILE, "Junior SOC Analyst").percent == 100.0   # coverage only
    monkeypatch.setattr(config, "MATCH_ROLE_WEIGHT", 1.0)
    monkeypatch.setattr(config, "MATCH_COVERAGE_WEIGHT", 3.0)
    assert compare.score(requirements, results, PROFILE, "Senior Analyst").percent == round((300 + 35) / 4, 1)


def test_a_must_tool_of_at_most_one_year_missing_makes_the_label_check():
    requirements = [req("Splunk", category="tool", min_years=1), req("Rust", min_years=2), req("Go", kind="nice",
                                                                                              min_years=1)]
    results = judge(requirements, {"r1": answer("missing"), "r2": answer("missing"), "r3": answer("missing")})
    assert compare.score(requirements, results, PROFILE).blocking == ["Splunk (1 year asked): missing"]


def test_the_parts_are_stored_and_a_database_before_them_gets_the_column(monkeypatch, tmp_path):
    import sqlite3
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    (tmp_path / "personal").mkdir()
    old = sqlite3.connect(tmp_path / "personal" / "matching.db")             # as created by 3.6
    old.execute("CREATE TABLE matches (company TEXT NOT NULL, key TEXT NOT NULL, match_answers TEXT NOT NULL, "
                "match_model TEXT, match_prompt TEXT, matched TEXT, match_score REAL, match_blocking TEXT, "
                "match_basis TEXT, match_excluded TEXT, PRIMARY KEY (company, key))")
    old.execute("INSERT INTO matches VALUES ('Bank', 'a', '{}', 'm', 'p', '', 60.0, '[]', 'b', '[]')")
    old.commit()
    old.close()
    assert store.scores() == {("Bank", "a"): (60.0, [], [], {})}             # stored before: no parts
    parts = compare.Parts(coverage=80.0, role_fit=40.0, negative=["senior"], capped=["gap 2"]).model_dump()
    store.update_score("Bank", "a", 60.0, [], [], parts)
    assert store.scores()[("Bank", "a")][3] == parts


def test_the_role_class_of_the_extraction_gives_the_start_of_the_role_fit(monkeypatch):
    monkeypatch.setattr(config, "ROLE_FIT", {"targeted": 80, "adjacent": 50, "unknown": 50})
    monkeypatch.setattr(config.SETTINGS.signals, "positive", [])
    monkeypatch.setattr(config.SETTINGS.signals, "negative", [])
    assert [compare.role_fit("Analyst", "", role)[0] for role in ("targeted", "adjacent", "unknown", "off_target")] \
        == [80.0, 50.0, 50.0, 50.0]                        # off-target: Not eligible anyway, counts as unknown
    from job_watch.matching.requirements import AdFacts
    requirements = [req("Python")]
    results = judge(requirements, {"r1": answer("covered", ["L18"])})
    found = compare.score(requirements, results, PROFILE, "Analyst", "", AdFacts(role_class="targeted"))
    assert found.parts.role == "targeted" and found.parts.role_fit == 80.0 and found.percent == 90.0
    off = compare.score(requirements, results, PROFILE, "Analyst", "", AdFacts(role_class="off_target"))
    assert off.excluded == ["Off-target role"] and off.parts.role == "off_target"


def test_negative_signals_count_in_the_title_only_positive_ones_in_the_ad_too(signals):
    assert compare.role_fit("Analyst", "You will work with senior engineers and a lead") == (50.0, [], [])
    assert compare.role_fit("Senior Analyst", "") == (35.0, [], ["senior"])
    assert compare.role_fit("Analyst", "Our SOC and SIEM") == (70.0, ["SOC", "SIEM"], [])


def test_a_required_language_the_profile_does_not_list_is_one_soft_blocker_not_a_check_too():
    from job_watch.matching.requirements import AdFacts
    italian = Requirement(quote="Fluent Italian", kind="must", category="language", label="Italian", options=[],
                          min_years=None, level="fluent")
    requirements = [req("Python"), italian]
    results = judge(requirements, {"r1": answer("covered", ["L18"]), "r2": answer("missing")})
    before = compare.score(requirements, results, PROFILE, "Analyst", "")              # stored before the facts
    assert before.blocking == ["Italian fluent: missing"] and before.parts.capped == []
    found = compare.score(requirements, results, PROFILE, "Analyst", "", AdFacts(required_languages=[["it"]]))
    assert found.blocking == [] and found.parts.capped == ["Italian required (long shot)"]


def test_an_offer_stored_before_the_facts_of_the_whole_ad_is_scored_as_before(monkeypatch, tmp_path):
    from job_watch.matching.requirements import stored_facts
    requirements = [req("Python")]
    results = judge(requirements, {"r1": answer("covered", ["L18"])})
    old = compare.score(requirements, results, PROFILE, "Senior Analyst", "", stored_facts({"ad_facts": None}))
    assert old == compare.score(requirements, results, PROFILE, "Senior Analyst", "")
    assert stored_facts({}) is None and stored_facts({"ad_facts": None}) is None
