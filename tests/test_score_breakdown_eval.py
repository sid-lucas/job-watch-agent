"""evals/score_breakdown.py: the collection score of a stored offer, criterion by criterion, from its stored
answers (no LLM call, nothing written). The example criteria and fictitious offers only."""
from datetime import date

from evals import score_breakdown
from job_watch import config
from job_watch.offers import storage


def store(monkeypatch, tmp_path, answers, description=""):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    storage.save_offers([{"company": "Example Consulting", "key": "k", "link": "", "source": "career_site",
                          "title": "AI Internship: Legacy Code Modernization", "description": description,
                          "location": "Lausanne", "score": 20, "status": "new", "reasons": [], "domain": "Technology/IT",
                          "criteria_questions": config.SETTINGS.questions_id, "criteria_answers": answers,
                          "criteria_model": "gemini:g", "full_ad": False}])


def test_each_criterion_is_shown_with_its_answer_and_whether_it_counted(monkeypatch, tmp_path):
    store(monkeypatch, tmp_path, [
        {"id": "c3", "answer": "yes", "quote": "a security platform"},         # not in the text: unknown
        {"id": "c4", "answer": "yes", "quote": "Legacy Code Modernization"},   # software (+20)
        {"id": "c6", "answer": "yes", "quote": ""},                            # absence, listing only
        {"id": "c7", "answer": "yes", "quote": "Lausanne"},                    # +15
        {"id": "c8", "answer": "yes", "quote": "Internship"}])                 # -10
    lines = score_breakdown.breakdown(score_breakdown.stored_offers("ai internship: legacy code modernization",
                                                                    None, False)[0], date(2026, 12, 10))
    text = "\n".join(lines)
    assert "security" in text and "yes -> unknown  (yes without its quote found in the text)" in text
    assert "no experience asked" in text and "(an absence counts only when the whole ad was read)" in text
    assert any("software" in line and "yes -> yes  counted" in line for line in lines)
    assert any("internship" in line and line.lstrip().startswith("-10") and "counted" in line for line in lines)
    assert "code criteria: good company (+10)" in text
    assert lines[-1] == "  score now: 35 (new)"                     # 20 + 15 - 10 + 10


def test_titles_are_matched_loosely_and_nothing_is_written(monkeypatch, tmp_path):
    store(monkeypatch, tmp_path, [])
    before = config.DB_PATH.read_bytes()
    assert score_breakdown.stored_offers("AI Internship…", None, False)
    assert score_breakdown.stored_offers("legacy code", "consulting", True)
    assert not score_breakdown.stored_offers("legacy code", None, False)
    score_breakdown.main(["AI Internship: Legacy Code Modernization"])
    assert config.DB_PATH.read_bytes() == before


def test_a_title_not_stored_shows_the_code_criteria_only(monkeypatch, tmp_path, capsys):
    store(monkeypatch, tmp_path, [])
    score_breakdown.main(["Security Analyst Tier 1", "--company", "Example Consulting"])
    out = capsys.readouterr().out
    assert "No stored offer with this title" in out and "good company (+10)" in out
