"""The facts of the summary of the profile (matching/profile.py): read by the code, never by a model;
each one in a fixed format, a line that cannot be read is named. Fictitious profiles only."""
from job_watch.matching.profile import (DEGREES, Facts, missing_facts, read_facts, read_profile, total_years,
                                        profile_lines)

PROFILE = read_profile()            # the fictitious profile (conftest)


def summary(*lines: str) -> str:
    return "## 0. Résumé\n" + "".join(f"{line}\n" for line in lines) + "## 1. Formation\n- Étudiant : oui\n"


def test_the_example_gives_every_fact():
    facts, problems = read_facts(PROFILE)
    assert problems == [] and missing_facts(facts) == []
    assert facts == Facts(total_years=2, years_after_degree=1, degree="bachelor", degree_year=2025,
                          work_permit="nationalité suisse", nationalities=["suisse"], student=False,
                          driving_licences=["B"], languages=["fr", "en", "de"])
    assert total_years(PROFILE) == 2


def test_a_fact_is_read_whatever_its_case_accents_markup_and_note():
    facts, problems = read_facts(summary("- **Diplôme le plus eleve** : Master (EPFL)", "* expérience APRÈS diplôme : 1,5 an",
                                         "- Autorisation de travail : Permis B", "- Nationalités : suisse,  Française",
                                         "- Permis de conduire : aucun", "- Expérience totale : environ 3 ans",
                                         "- Taux : 80 %"))                              # free text: not a fact
    assert problems == []
    assert (facts.degree, facts.years_after_degree, facts.work_permit) == ("master", 1.5, "permis B")
    assert facts.nationalities == ["suisse", "française"] and facts.driving_licences == [] and facts.total_years == 3
    assert facts.student is None                        # given outside the summary only: not a fact
    assert missing_facts(facts) == ["Année du diplôme", "Étudiant"]
    assert DEGREES == ("secondaire", "bachelor", "master", "doctorat")


def test_a_line_that_cannot_be_read_is_named_with_what_is_expected():
    facts, problems = read_facts(summary("- Diplôme le plus élevé : licence", "- Étudiant : peut-être",
                                         "- Année du diplôme : 25", "- Expérience après diplôme : deux ans",
                                         "- Permis de conduire : B, voiture", "- Étudiant : non", "- Étudiant : oui"))
    assert problems == [
        'L1 "- Diplôme le plus élevé : licence": expected secondaire, bachelor, master or doctorat',
        'L2 "- Étudiant : peut-être": expected oui or non',
        'L3 "- Année du diplôme : 25": expected a year ("2025")',
        'L4 "- Expérience après diplôme : deux ans": expected a number of years ("2 ans", "1,5 an")',
        'L5 "- Permis de conduire : B, voiture": expected categories separated by commas ("B", "A1, B") or aucun',
        'L7 "- Étudiant : oui": Étudiant given twice, the first one is kept']
    assert facts.student is False and facts.degree is None and "Diplôme le plus élevé" in missing_facts(facts)


def test_the_facts_are_lines_of_the_profile_as_any_other():
    lines = [line for line in profile_lines(PROFILE) if line.section == "0. Résumé"]
    assert [line.id for line in lines] == [f"L{n}" for n in range(1, 12)]
    assert lines[6].text == "- Diplôme le plus élevé : bachelor"


def test_the_country_of_residence_is_an_optional_fact():
    from job_watch.matching.profile import missing_facts, read_facts
    facts, problems = read_facts("## 0. Résumé\n- Pays de résidence : Suisse\n")
    assert facts.residence == ["suisse"] and problems == []
    assert "Pays de résidence" not in missing_facts(facts) and "Pays de résidence" not in missing_facts(
        read_facts("## 0. Résumé\n")[0])
