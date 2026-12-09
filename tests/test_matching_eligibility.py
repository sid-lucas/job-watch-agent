"""The eligibility gate (matching/eligibility.py): the conditions of an ad against the facts of a profile,
decided in code. Fictitious facts and requirements only."""
from job_watch import config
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


def capped(*requirements, facts=FACTS, title=""):
    return eligibility.check(list(requirements), facts, title).capped


def test_a_gap_of_years_counts_from_the_thresholds_of_the_settings(monkeypatch):
    monkeypatch.setattr(config, "MATCH_YEARS_GAP_OK", 1)
    monkeypatch.setattr(config, "MATCH_YEARS_GAP_NOT_ELIGIBLE", 3)
    three = req("3 years with Python", "experience", min_years=3)                     # 2 in the profile: gap 1
    assert gate(three) == ([], []) and capped(three) == []
    four = req("4 years of professional experience", "experience", min_years=4)         # gap 2: at most Long shot
    assert gate(four) == ([], []) and capped(four) == [
        '4 years asked, 2 of total experience in the profile (gap 2): at most Long shot: '
        '"4 years of professional experience"']
    five = req("5 years in a SOC", "experience", min_years=5)                           # gap 3: Not eligible
    assert gate(five) == (['5 years asked, 2 of total experience in the profile (gap 3): "5 years in a SOC"'], [])
    since = req("3 years since graduation", "experience", min_years=3, after_degree=True)   # 1 after the degree
    assert capped(since) == ['3 years asked, 1 of experience after the degree in the profile (gap 2): '
                             'at most Long shot: "3 years since graduation"']
    monkeypatch.setattr(config, "MATCH_YEARS_GAP_NOT_ELIGIBLE", 2)
    assert gate(four)[0] and capped(four) == []                                         # settings.toml


def test_years_not_given_are_to_check_and_a_nice_one_is_never_a_condition():
    since = req("2 years since graduation", "experience", min_years=2, after_degree=True)
    assert gate(since, facts=FACTS.model_copy(update={"years_after_degree": None})) == (
        [], ['2 years asked, experience after the degree not given in the profile: "2 years since graduation"'])
    assert gate(req("ideally 9 years of professional experience", "experience", kind="nice", min_years=9)) == ([], [])


def test_a_title_for_beginners_does_not_change_the_gap():
    five = req("5 years in a SOC", "experience", min_years=5)
    assert gate(five, title="Junior SOC Analyst")[0] == gate(five)[0] != []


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
