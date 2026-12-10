"""evals/check_audit.py: the app's results read against reference verdicts given by hand. No LLM, nothing
written in the databases: fictitious offers, matches and audit."""
import json
import sqlite3

import pytest

from evals import check_audit
from job_watch import config
from job_watch.matching import compare, store
from job_watch.matching.profile import read_profile
from job_watch.matching.requirements import Requirement, prompt_id
from job_watch.offers import storage
from job_watch.offers.listed import connect as connect_listed

RAW = [{"quote": "Strong Python skills", "kind": "must", "category": "skill", "label": "Python", "options": [],
        "min_years": None, "level": ""}]
TITLES = {"a": "Junior SOC Analyst (L1)", "b": "Cloud Platform Engineer, Kubernetes", "c": "Senior Embedded Engineer",
          "d": "Graduate Security Consultant", "e": "Data Engineer", "f": "Pentester", "g": "IT Support Technician"}
AUDIT = """#\tEntreprise\tTitre\tVerdict\tRaison
1\texample bank\tjunior soc analyst (l1)\tPOSTULER\tSOC niveau 1
2\tExample Bank\tCloud Platform Engineer…\tPEUT-ÊTRE\tKubernetes demandé, Docker connu
3\tExample Bank\tSenior Embedded Engineer\tNON\tMétier exclu (embarqué), 5 ans d'expérience
4\tExample Bank\tGraduate Security Consultant\tPOSTULER\tGraduate, cible
5\tExample Bank\tData Engineer\tNON\tAllemand obligatoire
6\tExample Bank\tPentester\tPEUT-ÊTRE\tSecondaire
7\tExample Bank\tIT Support Technician\tNON\tHelpdesk
8\tExample Bank\tPhD Student\tNON\tDoctorat
9\tGone SA\tAI Engineer\tPOSTULER\tcible
"""


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """a Apply, b Long shot, c Apply (stale), d Not eligible, e kept not matched, f rejected, g below min_score,
    "PhD Student" set aside at the listing."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 1)
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 70)
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    storage.save_offers([{"company": "Example Bank", "key": k, "link": f"https://bank.example/{k}", "title": title,
                          "description": "Strong Python skills.", "source": "career_site",
                          "score": 10 if k == "g" else 50, "status": "rejected" if k == "f" else "new",
                          "reasons": ["rejected: senior | 'Senior'"] if k == "f" else []}
                         for k, title in TITLES.items()])
    profile, requirements = read_profile(), [Requirement(**r) for r in RAW]
    basis = compare.basis_id(requirements, profile)
    for key in "abcd":
        storage.save_requirements("Example Bank", key, RAW, "m", prompt_id())     # the current instructions
    answer = {"r1": {"reason": "r", "profile_lines": ["L18"], "verdict": "covered"}}
    store.save("Example Bank", "a", answer, "m", "p", 90.0, [], basis)
    store.save("Example Bank", "b", answer, "m", "p", 40.0, [], basis)
    store.save("Example Bank", "c", answer, "m", "p", 80.0, [], "other basis")
    store.save("Example Bank", "d", answer, "m", "p", 60.0, [], basis, excluded=["degree: Master required"])
    conn = connect_listed()
    conn.execute("INSERT INTO listed_offers (company, key, title, location, link, verified, first_seen, last_seen, kept,"
                 " reject_reason) VALUES ('Example Bank', 'h', 'PhD Student', 'Geneva', '', 0, 'x', 'x', 0, "
                 "'filtered out: title words (PhD)')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(compare, "local_call", lambda *a, **k: pytest.fail("no LLM call"))
    monkeypatch.setattr(check_audit, "REPORTS_DIR", tmp_path / "reports")
    path = tmp_path / "audit.tsv"
    path.write_text(AUDIT, encoding="utf-8")
    return path


def test_the_app_results_are_read_and_compared_with_the_reference(stored, capsys):
    before = store.scores()
    check_audit.main(["--audit", str(stored)])
    out = capsys.readouterr().out
    rows = {line.split()[0]: line.split()[2:] for line in out.splitlines() if line.startswith(("POSTULER (", "NON ("))}
    # columns: Apply, Long shot, Check, Not eligible, Not kept, Not matched, Not found
    assert rows == {"POSTULER": ["1", "0", "0", "1", "0", "0", "1"], "NON": ["1", "0", "0", "0", "2", "1", "0"]}
    too_high, too_low = out.index("app too high (1)"), out.index("app too low (2)")
    assert out.index("Senior Embedded Engineer", too_high) < too_low and "Apply 80% ↻" in out
    assert "reference: Métier exclu (embarqué), 5 ans d'expérience" in out
    assert "app: not eligible: degree: Master required" in out[too_low:]
    assert "should not have been collected (1)" in out and "Data Engineer" in out.split("should not have")[1]
    assert "not found in offers.db (1)" in out and "Gone SA | AI Engineer" in out
    assert "themes of the reference reasons, app too high: years of experience 1, role not targeted 1" in out
    assert "agreement: 4/7 (57%); not matched 1, not found 1; 1 matches to redo (↻)" in out
    report = json.loads(next((stored.parent / "reports").glob("*_audit.json")).read_text())
    assert report["agreement"] == 4 and report["judged"] == 7 and report["rate"] == 0.571
    by_number = {r["number"]: r for r in report["results"]}
    assert by_number["2"]["app"] == "Long shot" and by_number["2"]["found"].endswith("Cloud Platform Engineer, Kubernetes")
    assert by_number["6"]["why"] == "rejected: senior | 'Senior'" and by_number["7"]["why"].startswith("score 10 below")
    assert by_number["8"]["why"] == "set aside at the listing: filtered out: title words (PhD)"
    assert store.scores() == before                                             # nothing written


def test_a_markdown_table_is_read_and_a_bad_row_is_named():
    table = ("| # | Entreprise | Titre | Verdict | Raison |\n|---|---|---|---|---|\n"
             "| 1 | Bank | SOC Analyst | Peut-être | ok |\n| 2 | Bank | Dev | NON |  |\n")
    rows = check_audit.read_audit(table)
    assert [(r.company, r.title, r.verdict, r.reason) for r in rows] == [("Bank", "SOC Analyst", "PEUT-ÊTRE", "ok"),
                                                                        ("Bank", "Dev", "NON", "")]
    with pytest.raises(SystemExit, match="line 3"):
        check_audit.read_audit(table.replace("NON", "MAYBE"))
    with pytest.raises(SystemExit, match="Columns missing"):
        check_audit.read_audit("Company\tTitle\nBank\tDev\n")


@pytest.mark.parametrize("wanted, title, same", [
    ("Cloud Platform Engineer…", "Cloud  platform engineer, Kubernetes", True), ("Ingénieur Sécurité", "ingenieur securite", True),
    ("Cloud Platform Engineer", "Cloud Platform Engineer, Kubernetes", False), ("Data...", "Data Engineer", True),
    ("Data…", "Big Data Engineer", False)])
def test_a_title_matches_exactly_or_on_its_start_when_cut(wanted, title, same):
    assert check_audit.title_matches(wanted, title) is same


def test_the_example_audit_is_valid():
    assert [r.verdict for r in check_audit.read_audit(
        (check_audit.Path(check_audit.__file__).parent / "cases" / "audit.example.tsv").read_text())] == [
        "POSTULER", "PEUT-ÊTRE", "NON"]


def test_the_matches_are_read_with_or_without_their_parts(stored, monkeypatch):
    """The code before 3.7.0 gives (percent, blocking, excluded); since 3.7.0 the parts too ({} for a match
    stored before them): the label and the reasons from what is there, the parts shown as absent otherwise."""
    sources = check_audit.Sources.read()
    row = check_audit.Row(number="1", company="Example Bank", title=TITLES["a"], verdict="POSTULER", reason="")
    key = ("Example Bank", "a")
    sources.scores[key] = (90.0, [], [])                                        # code before 3.7.0
    old = check_audit.result(row, sources, lambda offer: False)
    assert (old.app, old.percent, old.parts) == ("Apply", 90.0, None)
    assert check_audit.case_lines(old)[-1] == "        parts: absent"
    sources.scores[key] = (90.0, [], [], {})                                    # 3.7.0, match stored before it
    assert check_audit.result(row, sources, lambda offer: False).parts is None
    parts = {"coverage": 100.0, "role_fit": 50.0, "capped": ["4 years asked (gap 2)"]}
    sources.scores[key] = (90.0, [], [], parts)                                 # 3.7.0
    found = check_audit.result(row, sources, lambda offer: False)
    assert (found.app, found.parts, found.why) == ("Long shot", parts, "capped: 4 years asked (gap 2)")
    assert "parts: absent" not in "\n".join(check_audit.case_lines(found))
    sources.scores[key] = (90.0, [], [])                                        # the label of the code before 3.7.0
    monkeypatch.setattr(check_audit.labels, "label", lambda percent, blocking, musts=None, excluded=None: "Apply")
    assert check_audit.result(row, sources, lambda offer: False).app == "Apply"     # called without capped
