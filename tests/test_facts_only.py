"""job-watch match --facts-only: the facts of the whole ad extracted again alone, the requirements and the
comparison kept, the fingerprint updated, a stop when only local models are left. Fictitious offers only."""
from job_watch import config, llm
from job_watch.cli import match as match_cli
from job_watch.matching import requirements as req
from job_watch.matching import run, store
from job_watch.offers import storage
from job_watch.offers.criteria import Roles

AD = ("Robotics Engineer\nYou will design the motion control of industrial robot arms. "
      "Your profile: 3 years with C++. Fluent English.")
REQUIREMENTS = [{"quote": "3 years with C++", "kind": "must", "category": "experience", "label": "C++",
                 "options": [], "min_years": 3, "level": ""}]


def setup(monkeypatch, tmp_path, count=3):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config.SETTINGS, "roles", Roles.model_validate({"target": [{"name": "SOC analyst"}],
                                                                        "excluded": [{"name": "Robotics"}]}))
    storage.save_offers([{"company": "Acme", "key": f"k{i}", "link": "", "title": "Robotics Engineer",
                          "description": AD, "source": "career_site", "score": 30, "status": "new", "reasons": []}
                         for i in range(count)])
    for i in range(count):          # extracted before the roles: another fingerprint, no facts
        storage.save_requirements("Acme", f"k{i}", REQUIREMENTS, "gemini:old", "old-fingerprint")
        store.save("Acme", f"k{i}", {"r1": {"verdict": "missing"}}, "local:m", "cmp", 55.0, [], basis="basis")


def fake_cloud(monkeypatch, replies):
    """The cloud call of the extraction: one reply per call, in order (None: every cloud model failed)."""
    calls = []
    def invoke(schema, messages, models, log):
        calls.append((schema, messages))
        reply = replies[len(calls) - 1]
        return None if reply is None else (reply, "gemini:g")
    monkeypatch.setattr(req, "_invoke_cloud", invoke)
    monkeypatch.setattr(llm, "only_local_left", lambda chain=None: False)
    return calls


OFF_TARGET = req.AdFactsAnswer(role_class="off_target", role_evidence="design the motion control of industrial robot arms",
                               degree=req.DegreeAsked(), seniority="mid", seniority_evidence="", required_languages=[["en"]],
                               experience_vague=False, experience_evidence="")


def test_the_facts_are_extracted_again_and_the_requirements_and_comparison_are_kept(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, count=1)
    calls = fake_cloud(monkeypatch, [OFF_TARGET])
    before = store.stored("Acme", "k0")
    offers = run.facts_offers()
    assert len(offers) == 1
    result = run.facts_all(offers)
    assert (result.done, result.failed, result.stopped) == (1, 0, "")
    schema, messages = calls[0]
    assert schema is req.AdFactsAnswer and "requirements" not in schema.model_json_schema()["properties"]
    assert messages[0] == ("system", req.RULES) and messages[1][1].startswith(req.FACTS_TASK)
    assert "excluded roles: Robotics" in messages[1][1]                     # the roles of the settings
    offer = storage.offer_by_key("Acme", "k0")
    assert offer["ad_requirements"] == REQUIREMENTS and offer["ad_requirements_model"] == "gemini:old"
    assert offer["ad_requirements_prompt"] == req.prompt_id()               # not marked to be done again
    assert req.stored_facts(offer).role_class == "off_target"
    assert store.stored("Acme", "k0") == before                             # the comparison untouched
    assert run.facts_offers() == []                                         # done: left out next time


def test_the_requirements_schema_and_fingerprint_are_unchanged():
    assert list(req.AdFactsAnswer.model_fields) == list(req.FACT_FIELDS)
    assert req.AdFactsAnswer.model_json_schema()["required"] == list(req.FACT_FIELDS)
    assert list(req.Requirements.model_fields) == ["requirements", *req.FACT_FIELDS]


def test_a_failed_call_keeps_everything_and_the_offer_stays_to_do(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, count=1)
    fake_cloud(monkeypatch, [None])
    result = run.facts_all(run.facts_offers())
    assert (result.done, result.failed) == (0, 1)
    offer = storage.offer_by_key("Acme", "k0")
    assert offer["ad_facts"] is None and offer["ad_requirements_prompt"] == "old-fingerprint"
    assert len(run.facts_offers()) == 1


def test_the_run_stops_when_only_local_models_are_left_and_resumes(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, count=3)
    fake_cloud(monkeypatch, [OFF_TARGET] * 3)
    out = iter([False, True])                       # the budget of today spent after the first offer
    monkeypatch.setattr(llm, "only_local_left", lambda chain=None: next(out))
    monkeypatch.setattr(llm, "local_only_cause", lambda chain=None: "Kie daily budget reached (1.00 USD)")
    result = run.facts_all(run.facts_offers())
    assert (result.done, result.total, result.stopped) == (1, 3, "Kie daily budget reached (1.00 USD)")
    assert run.facts_end_line(result).startswith("facts: 1 of 3 offers done, 0 failed, 2 left")
    monkeypatch.setattr(llm, "only_local_left", lambda chain=None: False)       # the next day
    assert len(run.facts_offers()) == 2 and run.facts_all(run.facts_offers()).done == 2


def test_the_command_journals_counts_only(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path, count=1)
    fake_cloud(monkeypatch, [OFF_TARGET])
    notes = []
    monkeypatch.setattr(match_cli.report, "note", notes.append)
    monkeypatch.setattr(match_cli, "journal_start", lambda *args, **kwargs: {})
    monkeypatch.setattr(match_cli.llm, "calls_line", lambda before: "calls: gemini:g 1")
    match_cli.main(["--facts-only"])
    assert notes[0].startswith("facts: 1 of 1 offers done, 0 failed, 0 left; models: gemini:g 1;")
    assert not any("motion control" in note or "off_target" in note for note in notes)     # no fact, no quote
    assert "Then: job-watch match --rescore" in capsys.readouterr().out


def test_after_facts_only_the_offer_is_current_for_the_app_the_audit_and_rescore(monkeypatch, tmp_path):
    from evals import check_audit
    from job_watch.matching import compare
    from job_watch.matching.profile import read_profile
    from job_watch.tui import data
    setup(monkeypatch, tmp_path, count=1)
    profile = read_profile()
    offer = storage.offer_by_key("Acme", "k0")
    basis = compare.basis_id(req.stored_requirements(offer), profile)          # the match of these requirements
    store.save("Acme", "k0", {"r1": {"verdict": "missing"}}, "local:m", "cmp", 55.0, [], basis=basis)
    assert run.redo_checker()(offer)                                           # roles added: ↻
    fake_cloud(monkeypatch, [OFF_TARGET])
    assert run.facts_all(run.facts_offers()).done == 1
    offer = storage.offer_by_key("Acme", "k0")
    assert not run.redo_checker()(offer) and not check_audit.redo_checker()(offer)   # the app, the audit
    assert [row.redo for row in data.offer_rows()] == [False]
    rescored = compare.rescore_all(profile, write=False)
    assert (rescored.rescored, rescored.not_rescored) == (1, [])
