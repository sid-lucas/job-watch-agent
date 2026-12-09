"""evals/check_verdicts.py: the labels judged again from what is stored, against the verdicts of the user.
No LLM: fictitious offers, the fictitious profile, stored answers."""
import json

import pytest

from evals import check_verdicts
from job_watch import config
from job_watch.matching import compare, store
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import Requirement
from job_watch.offers import storage

RAW = [{"quote": "Strong Python skills", "kind": "must", "category": "skill", "label": "Python", "options": [],
        "min_years": None, "level": ""},
       {"quote": "Experience with Wazuh", "kind": "nice", "category": "tool", "label": "Wazuh", "options": [],
        "min_years": None, "level": ""}]


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """Bank a and b matched (a: everything covered, b: nothing), c matched on other requirements."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 70)
    storage.save_offers([{"company": "Bank", "key": k, "link": f"https://bank.example/{k}", "title": f"Job {k}",
                          "description": "Strong Python skills. Experience with Wazuh.", "source": "career_site",
                          "score": 50, "status": "new", "reasons": []} for k in "abc"])
    profile, requirements = read_profile(), [Requirement(**r) for r in RAW]
    basis = compare.basis_id(requirements, profile)
    for key in "abc":
        storage.save_requirements("Bank", key, RAW, "m", "p")
    covered = {"r1": {"reason": "r", "profile_lines": ["L18"], "verdict": "covered"},
               "r2": {"reason": "r", "profile_lines": ["L22"], "verdict": "covered"}}
    missing = {name: {"reason": "r", "profile_lines": [], "verdict": "missing"} for name in ("r1", "r2")}
    store.save("Bank", "a", covered, "m", "p", 0.0, [], basis)
    store.save("Bank", "b", missing, "m", "p", 0.0, [], basis)
    store.save("Bank", "c", covered, "m", "p", 0.0, [], "other basis")
    monkeypatch.setattr(compare, "local_call", lambda *a, **k: pytest.fail("no LLM call"))
    return tmp_path


def case(key, verdict, kind="", company="Bank"):
    return {"company": company, "key": key, "verdict": verdict, "reason": f"why {key}", "reason_kind": kind}


def test_the_labels_are_judged_again_and_measured_against_the_verdicts(stored, capsys):
    path = stored / "verdicts.json"
    path.write_text(json.dumps({"cases": [case("a", "no", "eligibility"), case("a", "apply"), case("b", "long_shot"),
                                          case("c", "apply"), case("x", "no", company="Gone")]}))
    before = store.scores()
    check_verdicts.main(["--cases", str(path)])
    out = capsys.readouterr().out
    assert "OFF no        -> Apply 72%" in out and "reason (eligibility): why a" in out
    assert "ok  apply     -> Apply 72%" in out and "ok  long_shot -> Long shot 25%" in out
    assert "OFF apply     -> not matched" in out and "requirements or profile changed" in out
    assert "ok  no        -> not matched" in out and "offer not in offers.db" in out
    assert "no -> Apply: 1 (goal 0); by reason: eligibility 1" in out
    assert "apply kept Apply: 1/2" in out and "apply or long_shot -> Not eligible: 0 (goal 0)" in out
    assert "not matched: 2" in out and "no for eligibility with a condition extracted: 0/1" in out
    rows = {line.split()[0]: line.split()[2:] for line in out.splitlines() if line.startswith(("apply (", "no ("))}
    assert rows == {"apply": ["1", "0", "0", "0", "1"], "no": ["1", "0", "0", "0", "1"]}
    assert store.scores() == before                         # nothing written


def test_the_template_lists_the_matched_offers_and_never_overwrites(stored, capsys):
    path = stored / "personal" / "verdicts.json"
    check_verdicts.main(["--cases", str(path), "--template"])
    cases = json.loads(path.read_text())["cases"]
    assert [(c["key"], c["link"], c["verdict"]) for c in cases] == [("a", "https://bank.example/a", ""),
                                                                    ("b", "https://bank.example/b", ""),
                                                                    ("c", "https://bank.example/c", "")]
    with pytest.raises(SystemExit, match="already exists"):
        check_verdicts.main(["--cases", str(path), "--template"])
    with pytest.raises(SystemExit) as raised:                   # not filled yet: each problem named
        check_verdicts.load_cases(path)
    assert "- case 1, verdict: " in str(raised.value) and "- case 3, verdict: " in str(raised.value)


def test_the_fictitious_example_is_valid_and_the_real_cases_are_personal(tmp_path):
    cases = check_verdicts.load_cases(check_verdicts.EXAMPLE_PATH)
    assert {c.verdict for c in cases} == {"apply", "long_shot", "no"}
    assert check_verdicts.cases_path().parent == config.PERSONAL_DIR
    with pytest.raises(SystemExit, match="--template"):
        check_verdicts.load_cases(tmp_path / "none.json")


def test_the_conditions_of_the_ad_are_shown_with_each_case():
    found = check_verdicts.conditions([Requirement(**r) for r in [
        {**RAW[0], "condition": "degree", "degree": "master", "options": ["master", "equivalent"]},
        {**RAW[0], "label": "2 years after the degree", "min_years": 2, "after_degree": True},
        {**RAW[0], "label": "German", "category": "language", "level": "C1"},
        {**RAW[1], "condition": "seniority"}, RAW[1]]])
    assert found == ["degree master or equivalent", "2 years after the degree (2 years after the degree)",
                     "German C1", "seniority"]


def test_a_not_eligible_offer_shows_its_reason_and_counts_as_ruled_out(stored, capsys):
    profile, requirements = read_profile(), [Requirement(**r) for r in RAW]
    storage.save_offers([{"company": "Bank", "key": "d", "link": "", "title": "Senior Job d", "source": "career_site",
                          "description": "Strong Python skills. Experience with Wazuh.", "score": 50, "status": "new",
                          "reasons": []}])
    storage.save_requirements("Bank", "d", RAW, "m", "p")
    store.save("Bank", "d", {"r1": {"reason": "r", "profile_lines": ["L18"], "verdict": "covered"},
                             "r2": {"reason": "r", "profile_lines": ["L22"], "verdict": "covered"}},
               "m", "p", 0.0, [], compare.basis_id(requirements, profile))
    path = stored / "verdicts.json"
    path.write_text(json.dumps({"cases": [case("d", "long_shot"), case("d", "no", "eligibility")]}))
    check_verdicts.main(["--cases", str(path)])
    out = capsys.readouterr().out
    assert "OFF long_shot -> Not eligible   Bank | d" in out and "ok  no        -> Not eligible" in out
    assert 'not eligible: senior position (title): "Senior Job d"' in out
    assert "apply or long_shot -> Not eligible: 1 (goal 0)" in out
