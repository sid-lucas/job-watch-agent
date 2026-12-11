"""evals/offer_facts.py: the stored facts and requirements of years and degree of one offer, read only.
Fictitious offers only."""
from job_watch.offers import storage

from evals import offer_facts

AD = ("IAM Engineer\nSignificant IAM experience.\n5 to 8 years of experience in IT support.\n"
      "Master required (HES, university or EPF).\nExperience with Docker.")


def item(quote, label, category, **fields):
    return {"quote": quote, "kind": "must", "category": category, "label": label, "options": fields.get("options", []),
            "min_years": fields.get("min_years"), "level": "", "condition": fields.get("condition", ""),
            "degree": fields.get("degree", "")}


def stored(databases):
    offer = {"company": "Example Bank", "key": "k1", "link": "https://x.ch/1", "title": "IAM Engineer",
             "location": "Geneva", "source": "career_site", "fetched": "2026-12-01", "score": 50, "status": "new",
             "reasons": [], "description": AD}
    storage.save_offers([offer])
    items = [item("Significant IAM experience", "IAM experience", "experience"),
             item("5 to 8 years of experience in IT support", "IT support", "experience", min_years=8),
             item("Master required (HES, university or EPF)", "Master", "education", condition="degree",
                  degree="master", options=["HES", "university", "EPF"]),
             item("Experience with Docker", "Docker", "tool"),
             item("Ten years of Rust", "Rust", "experience", min_years=10)]          # not in the ad: dropped
    facts = {"degree": {"level": "master", "required": False}, "experience_vague": False, "experience_evidence": ""}
    storage.save_requirements("Example Bank", "k1", items, "gemini:test", "old", facts)


def test_the_years_vague_experience_and_degree_are_shown_with_short_quotes(databases, capsys):
    stored(databases)
    offer_facts.main(["--company", "example", "--title", "iam"])
    out = capsys.readouterr().out
    assert "Example Bank | IAM Engineer" in out and "not current (↻)" in out
    assert "5 raw items, 4 kept, 1 dropped" in out and "dropped: quote not in the offer" in out
    assert "raw level 'master' required False; kept level 'master' required False" in out
    assert "degree decided in code: master, required" in out
    assert "years asked (must lines): 5 from 1 requirement(s)" in out and "years decided in code: 5" in out
    assert 'deep experience without a number (must): "Significant IAM experience"' in out
    assert "vague experience of the must line: deep (IAM)" in out
    assert "IT support: min_years 8 -> 5, lower bound of the range" in out
    assert "Docker" not in out                                     # a tool line: not about years or degree


def test_no_offer_found_is_said_with_the_closest_titles(databases, capsys):
    import pytest
    stored(databases)
    with pytest.raises(SystemExit):
        offer_facts.main(["--company", "Other", "--title", "iam"])
    assert "No offer of a company holding these words" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        offer_facts.main(["--company", "example", "--title", "Rust Developer"])
    out = capsys.readouterr().out
    assert "Closest titles of that company:" in out and "Example Bank | IAM Engineer" in out


def test_titles_match_without_case_accents_slashes_and_gender_suffixes():
    title = "Sigma SA | Artificial Intelligence Engineer H/F"
    for words in ("Artificial Intelligence", "artificial intelligence engineer", "Intelligence Artificial"):
        assert offer_facts.holds(title, words), words
    assert offer_facts.holds("Ingénieur·e Sécurité (f/m/d)", "ingenieur e securite")
    assert offer_facts.holds("DevOps/Cloud Engineer m/w/d", "devops cloud")
    assert offer_facts.normal("AI Engineer (F/H)") == "ai engineer"
    assert not offer_facts.holds(title, "Data Engineer")


def test_the_years_required_by_the_whole_ad_are_shown(databases, capsys):
    stored(databases)
    facts = {"min_years_required": 5, "min_years_evidence": "5 to 8 years of experience in IT support"}
    storage.save_facts("Example Bank", "k1", facts, "old")
    offer_facts.main(["--company", "example", "--title", "iam"])
    out = capsys.readouterr().out
    assert 'kept 5 "5 to 8 years of experience in IT support"' in out and "years decided in code: 5" in out
