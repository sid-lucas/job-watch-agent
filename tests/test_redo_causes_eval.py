"""evals/redo_causes.py: the causes of ↻ counted, and only offers extracted before the roles marked current.
Fictitious offers and profile only."""
from evals import redo_causes
from job_watch import config
from job_watch.matching import compare, run, store
from job_watch.matching import requirements as req
from job_watch.matching.profile import read_profile
from job_watch.offers import storage
from job_watch.offers.criteria import Roles

AD = "SOC Analyst\nYou will monitor alerts. Your profile: 3 years with Python."
ITEMS = [{"quote": "3 years with Python", "kind": "must", "category": "experience", "label": "Python",
          "options": [], "min_years": 3, "level": ""}]


def test_causes_are_counted_and_only_offers_extracted_before_the_roles_are_marked(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config.SETTINGS, "roles", Roles())
    before_roles = req.prompt_id()                                  # extracted when no [roles] was given
    monkeypatch.setattr(config.SETTINGS, "roles", Roles.model_validate({"target": [{"name": "SOC analyst"}]}))
    assert req.prompt_id(redo_causes.NO_ROLES) == before_roles != req.prompt_id()
    profile = read_profile()
    fingerprints = {"roles": before_roles, "rules": "older-rules", "now": req.prompt_id(), "basis": req.prompt_id()}
    storage.save_offers([{"company": "Acme", "key": key, "link": "", "title": "SOC Analyst", "description": AD,
                          "source": "career_site", "score": 30, "status": "new", "reasons": []} for key in fingerprints])
    for key, fingerprint in fingerprints.items():
        storage.save_requirements("Acme", key, ITEMS, "gemini:g", fingerprint, {"role_class": "targeted"})
        basis = "other" if key == "basis" else compare.basis_id(req.stored_requirements(
            storage.offer_by_key("Acme", key)), profile)
        store.save("Acme", key, {"r1": {"verdict": "covered"}}, "local:m", "cmp", 70.0, [], basis=basis)
    found, marked = redo_causes.causes(profile)
    assert found == {"current": 1, "extraction fingerprint only (before the roles)": 1,
                     "extraction fingerprint only (other rules)": 1,
                     "match basis only (requirements or profile changed)": 1}
    assert [offer["key"] for offer in marked] == ["roles"]
    redo_causes.main(["--mark-current"])
    offer = storage.offer_by_key("Acme", "roles")
    assert offer["ad_requirements_prompt"] == req.prompt_id() and offer["ad_facts"] == {"role_class": "targeted"}
    assert not run.redo_checker()(offer)
    assert run.redo_checker()(storage.offer_by_key("Acme", "rules"))       # really stale: left as it is
