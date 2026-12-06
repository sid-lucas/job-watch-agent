"""The eligibility gate (matching/eligibility.py): the conditions of an ad against the facts of a profile,
decided in code. Fictitious facts and requirements only."""
from job_watch.matching import eligibility
from job_watch.matching.profile import Facts
from job_watch.matching.requirements import Requirement

FACTS = Facts(total_years=2, years_after_degree=1, degree="bachelor", degree_year=2025,
              work_permit="nationalité suisse", nationalities=["suisse"], student=False, driving_licences=["B"])


def req(quote, category="other", kind="must", **fields):
    return Requirement(quote=quote, kind=kind, category=category, label=quote[:40], options=fields.pop("options", []),
                       min_years=fields.pop("min_years", None), level="", **fields)


def gate(*requirements, facts=FACTS, title=""):
    found = eligibility.check(list(requirements), facts, title)
    return found.excluded, found.to_check


def test_years_after_the_degree_or_in_a_professional_context_rule_out():
    since = req("2 years of professional experience since graduation", "experience", min_years=2, after_degree=True)
    assert gate(since) == (['2 years asked, 1 of experience after the degree in the profile: '
                            '"2 years of professional experience since graduation"'], [])
    pro = req("3 years of professional experience", "experience", min_years=3)
    assert gate(pro)[0] == ['3 years asked, 2 of total experience in the profile: "3 years of professional experience"']
    assert gate(req("2 years of professional experience", "experience", min_years=2)) == ([], [])   # enough


def test_years_in_one_technology_or_a_fact_not_given_are_to_check():
    python = req("3 years with Python", "experience", min_years=3)
    assert gate(python) == ([], ['3 years asked, 2 of total experience in the profile: "3 years with Python"'])
    since = req("2 years since graduation", "experience", min_years=2, after_degree=True)
    assert gate(since, facts=FACTS.model_copy(update={"years_after_degree": None})) == (
        [], ['2 years asked, experience after the degree not given in the profile: "2 years since graduation"'])
    assert gate(req("ideally 9 years of professional experience", "experience", kind="nice", min_years=9)) == ([], [])


def test_a_title_for_beginners_turns_missing_years_into_check_only():
    corporate = req("At least two years experience in a corporate environment", "experience", min_years=2)
    assert gate(corporate, facts=FACTS.model_copy(update={"total_years": 1}))[0]            # no title: ruled out
    for title in ("Junior Data Scientist", "Graduate Programme IT", "Entry-level Analyst", "Entry Level Engineer",
                  "Développeuse débutante"):
        assert gate(corporate, facts=FACTS.model_copy(update={"total_years": 1}), title=title) == (
            [], ['2 years asked, 1 of total experience in the profile (position for beginners): '
                 '"At least two years experience in a corporate environment"']), title
    since = req("2 years since graduation", "experience", min_years=2, after_degree=True)
    assert gate(since, title="Junior Engineer") == ([], [
        '2 years asked, 1 of experience after the degree in the profile (position for beginners): '
        '"2 years since graduation"'])
    master = req("you have a master's degree", "education", condition="degree", degree="master")
    assert gate(master, title="Junior Engineer")[0]                     # other conditions: unchanged
    permit = req("You hold a valid Swiss work permit", condition="work_permit")
    assert gate(permit, facts=FACTS.model_copy(update={"work_permit": "aucune"}), title="Junior Engineer")[0]


def test_a_degree_above_the_profile_rules_out_unless_an_equivalent_is_accepted():
    master = req("you have a master's degree; not eligible with only a bachelor's degree", "education",
                 condition="degree", degree="master")
    assert gate(master)[0] == ['master degree asked, bachelor in the profile: "you have a master\'s degree; '
                               'not eligible with only a bachelor\'s degree"']
    equivalent = req("Master in computer science or equivalent", "education", condition="degree", degree="master")
    assert gate(equivalent) == ([], ['master degree asked, bachelor in the profile (or equivalent): '
                                     '"Master in computer science or equivalent"'])
    options = req("Master or Bachelor with experience", "education", condition="degree", degree="master",
                  options=["Master", "Bachelor with experience"])
    assert gate(options)[1][0].startswith("master degree asked, bachelor in the profile (alternatives)")
    assert gate(master, facts=FACTS.model_copy(update={"degree": "master"})) == ([], [])
    assert gate(master, facts=FACTS.model_copy(update={"degree": None}))[1][0].startswith(
        "master degree asked, highest degree not given")
    assert gate(req("A master's degree is a plus", "education", kind="nice", condition="degree",
                    degree="master")) == ([], [])


def test_a_senior_position_rules_out_from_its_condition_or_its_title():
    assert gate(req("Senior Data Engineer", condition="seniority")) == (
        ['senior position: "Senior Data Engineer"'], [])
    assert gate(req("Level: Lead", condition="seniority", kind="nice"))[0] == ['senior position: "Level: Lead"']
    assert gate(req("Experienced profile", condition="seniority")) == (
        [], ['level of the position: "Experienced profile"'])                # no level named: to check
    assert gate(title="Sr. Security Engineer")[0] == ['senior position (title): "Sr. Security Engineer"']
    assert gate(title="Principal Engineer")[0] and gate(title="Head of IT")[0]
    assert gate(title="Junior / Senior Developer") == ([], [])               # both: not settled by the title
    assert gate(title="Team Lead Support") == ([], []) and gate(title="IT Staff") == ([], [])   # title alone: no
    assert gate(req("Senior Data Engineer", condition="seniority"), title="Senior Data Engineer")[0] == [
        'senior position: "Senior Data Engineer"']                           # said once


def test_work_permit_nationality_and_student_status():
    permit = req("You hold a valid Swiss work permit", condition="work_permit")
    assert gate(permit) == ([], [])
    assert gate(permit, facts=FACTS.model_copy(update={"work_permit": "aucune"}))[0] == [
        'work permit asked, none in the profile: "You hold a valid Swiss work permit"']
    assert gate(permit, facts=FACTS.model_copy(update={"work_permit": None}))[1]
    assert gate(req("Nationalité suisse exigée", condition="nationality")) == ([], [])
    assert gate(req("You are a national of a member state", condition="nationality")) == (
        [], ['nationality asked: "You are a national of a member state"'])   # never ruled out by the code
    enrolled = req("You are enrolled as a student", condition="student")
    assert gate(enrolled) == ([], ['students only?: "You are enrolled as a student"'])
    assert gate(enrolled, facts=FACTS.model_copy(update={"student": True})) == ([], [])
    assert gate(req("Available immediately", condition="availability")) == ([], [])


def test_a_long_quote_is_cut_in_the_reason():
    long = "Senior " + "very " * 40 + "engineer"
    [reason] = gate(req(long, condition="seniority"))[0]
    assert reason.endswith('…"') and len(reason) < 160
