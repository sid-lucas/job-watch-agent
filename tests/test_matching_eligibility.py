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


def years_settings(monkeypatch):
    monkeypatch.setattr(config, "MATCH_YEARS_ASKED_NOT_ELIGIBLE", 3)
    monkeypatch.setattr(config, "MATCH_YEARS_ASKED_LONG_SHOT", 2)


def test_the_years_asked_decide_when_the_profile_has_fewer(monkeypatch):
    years_settings(monkeypatch)
    one = FACTS.model_copy(update={"total_years": 1})
    three = req("3 years of professional experience", "experience", min_years=3)
    assert gate(three, facts=one) == (['3 years required: "3 years of professional experience"'], [])
    two = req("2 years with Python", "experience", min_years=2)
    assert gate(two, facts=one) == ([], []) and capped(two, facts=one) == [
        '2 years required (long shot): "2 years with Python"']
    single = req("1 year of experience", "experience", min_years=1)
    assert gate(single, facts=FACTS.model_copy(update={"total_years": 0})) == ([], [])     # 1 or less: nothing
    assert capped(single, facts=FACTS.model_copy(update={"total_years": 0})) == []
    five = FACTS.model_copy(update={"total_years": 5})
    assert gate(three, facts=five) == ([], []) and capped(three, facts=five) == []         # enough years: no effect
    since = req("3 years since graduation", "experience", min_years=3, after_degree=True)  # 1 after the degree
    assert gate(since)[0] == ['3 years required: "3 years since graduation"']
    monkeypatch.setattr(config, "MATCH_YEARS_ASKED_NOT_ELIGIBLE", 2)
    assert gate(two, facts=one)[0] and capped(two, facts=one) == []                         # settings.toml


def test_years_not_given_are_to_check_and_a_nice_one_is_never_a_condition():
    since = req("2 years since graduation", "experience", min_years=2, after_degree=True)
    assert gate(since, facts=FACTS.model_copy(update={"years_after_degree": None})) == (
        [], ['2 years required, experience after the degree not given in the profile: "2 years since graduation"'])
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
    assert gate(options) == ([], [])                                     # a bachelor accepted: the lowest option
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


# The facts of the whole ad (requirements.AdFacts): hard rules and soft blockers. Fictitious facts only.
LANGUAGES = FACTS.model_copy(update={"languages": ["fr", "en"]})


def ad(**fields):
    from job_watch.matching.requirements import AdFacts, DegreeAsked
    if "degree" in fields:
        level, required = fields.pop("degree")
        fields["degree"] = DegreeAsked(level=level, required=required)
    if "required_languages" in fields:                  # a code alone: a group of one
        fields["required_languages"] = [[g] if isinstance(g, str) else g for g in fields["required_languages"]]
    return AdFacts(**fields)


def settled(*requirements, facts=LANGUAGES, title="", percent=60.0, **fields):
    found = eligibility.settle(eligibility.check(list(requirements), facts, title, ad(**fields)), percent)
    return found.excluded, found.capped


def test_an_off_target_role_is_not_eligible_and_the_other_classes_are_not():
    assert settled(role_class="off_target") == (["Off-target role"], [])
    for role in ("targeted", "adjacent", "unknown"):
        assert settled(role_class=role) == ([], [])


def test_a_senior_or_lead_position_is_not_eligible_from_the_settings(monkeypatch):
    assert settled(seniority="senior") == (["Senior role"], [])
    assert settled(seniority="lead") == (["Lead role"], [])
    for level in ("intern", "junior", "mid", "unknown"):
        assert settled(seniority=level) == ([], [])
    # already said by the title rule: one reason only
    assert settled(title="Senior Analyst", seniority="senior") == (['senior position (title): "Senior Analyst"'], [])
    monkeypatch.setattr(config, "MATCH_EXCLUDED_SENIORITY", ("lead",))
    assert settled(seniority="senior") == ([], [])


def test_a_phd_required_above_the_profile_is_not_eligible_a_preferred_one_is_nothing():
    assert settled(degree=("phd", True)) == (["PhD required"], [])
    assert settled(degree=("phd", False)) == ([], [])
    doctor = LANGUAGES.model_copy(update={"degree": "doctorat"})
    assert settled(facts=doctor, degree=("phd", True)) == ([], [])          # the profile holds it
    unknown = LANGUAGES.model_copy(update={"degree": None})
    assert settled(facts=unknown, degree=("phd", True)) == (["PhD required"], [])   # not given: as written


def test_one_soft_blocker_alone_is_at_most_long_shot():
    assert settled(degree=("master", True)) == ([], ["Master required (long shot)"])
    assert settled(required_languages=["de"]) == ([], ["German required (long shot)"])
    assert settled(degree=("master", False), required_languages=["fr", "en"]) == ([], [])   # listed, or preferred
    master = LANGUAGES.model_copy(update={"degree": "master"})
    assert settled(facts=master, degree=("master", True)) == ([], [])


def test_a_language_listed_at_any_level_is_no_blocker_and_without_a_languages_section_none_is_compared():
    low = LANGUAGES.model_copy(update={"languages": ["fr", "en", "de"]})       # German A2 in the profile: listed
    assert settled(facts=low, required_languages=["de"]) == ([], [])
    no_section = LANGUAGES.model_copy(update={"languages": None})
    assert settled(facts=no_section, required_languages=["de"]) == ([], [])


def test_two_soft_blockers_are_not_eligible():
    assert settled(degree=("master", True), required_languages=["de"]) == (
        ["Master required, German required (soft blockers)"], [])
    assert settled(required_languages=["de", "it"]) == (["German required, Italian required (soft blockers)"], [])


def test_one_soft_blocker_with_two_years_asked_above_the_profile_is_not_eligible(monkeypatch):
    years_settings(monkeypatch)
    one = LANGUAGES.model_copy(update={"total_years": 1})
    two = req("2 years of experience", "experience", min_years=2)
    assert settled(two, facts=one, required_languages=["de"]) == (["German required, and 2 years required"],
                                                                   ['2 years required (long shot): "2 years of experience"'])
    single = req("1 year of experience", "experience", min_years=1)                         # 1 asked: counts for nothing
    assert settled(single, facts=LANGUAGES.model_copy(update={"total_years": 0}), required_languages=["de"]) == (
        [], ["German required (long shot)"])
    assert settled(two, required_languages=["de"]) == ([], ["German required (long shot)"])   # 2 in the profile


def test_one_soft_blocker_under_the_long_shot_minimum_is_not_eligible(monkeypatch):
    monkeypatch.setattr(config, "MATCH_LONG_SHOT_MIN", 40)
    assert settled(required_languages=["de"], percent=39.9) == (["German required, and a match under 40%"], [])
    assert settled(required_languages=["de"], percent=40.0) == ([], ["German required (long shot)"])


def test_without_facts_of_the_whole_ad_the_rules_are_those_of_before():
    master = req("Master's degree", "education", condition="degree", degree="master")
    old = eligibility.check([master], LANGUAGES, "", None)
    assert old.excluded == ['master degree asked, bachelor in the profile: "Master\'s degree"'] and not old.soft
    new = eligibility.settle(eligibility.check([master], LANGUAGES, "", ad(degree=("master", True))), 60.0)
    assert new.excluded == [] and new.capped == ["Master required (long shot)"]    # the degree of the whole ad
    assert eligibility.settle(eligibility.check([], LANGUAGES, "", ad()), 10.0).excluded == []   # all unknown


# Step 2 fixes: the lowest degree accepted, language groups, vague years. Fictitious ads only.
def degree_req(quote, degree, options=(), kind="must"):
    return req(quote, "education", kind=kind, condition="degree", degree=degree, options=list(options))


def test_bachelor_or_master_accepts_a_bachelor_even_read_as_master():
    either = degree_req("Bachelor's or master's degree in computer science", "master", ["Bachelor", "Master"])
    assert gate(either) == ([], [])                                      # the per-requirement check
    assert settled(either, degree=("master", True)) == ([], [])           # the whole ad, read with the condition
    assert eligibility.lowest_degree(either) == "bachelor"


def test_master_or_phd_is_a_master_required_not_a_phd():
    either = degree_req("Master's or PhD in physics", "doctorate", ["Master", "PhD"])
    assert eligibility.lowest_degree(either) == "master"
    assert settled(either, degree=("phd", True)) == ([], ["Master required (long shot)"])   # soft, not excluded


def test_or_equivalent_experience_means_the_degree_is_not_required():
    equivalent = degree_req("Master's degree or equivalent experience", "master", ["equivalent"])
    assert settled(equivalent, degree=("master", True)) == ([], [])
    optional = degree_req("A master's degree is a plus", "master", kind="nice")
    assert settled(optional, degree=("master", True)) == ([], [])


def test_a_group_of_alternative_languages_blocks_only_when_the_profile_has_none_of_them():
    un = [["ar", "zh", "en", "fr", "ru", "es"]]                         # "one of the UN official languages"
    for languages in (["en"], ["fr"], ["fr", "de"]):
        profile = LANGUAGES.model_copy(update={"languages": languages})
        assert settled(facts=profile, required_languages=un) == ([], [])
    none = LANGUAGES.model_copy(update={"languages": ["de"]})
    assert settled(facts=none, required_languages=un)[1] == [
        "One of Arabic, Chinese, English, French, Russian, Spanish required (long shot)"]
    assert settled(required_languages=[["de"]]) == ([], ["German required (long shot)"])   # a group of one


def test_vague_years_count_as_the_years_of_the_settings_without_a_number_asked(monkeypatch):
    monkeypatch.setattr(config, "MATCH_VAGUE_YEARS", 3)
    years_settings(monkeypatch)
    vague = {"experience_vague": True, "experience_evidence": "several years of experience"}
    assert settled(**vague) == (['Several years required: "several years of experience"'], [])   # 2 in the profile
    five = LANGUAGES.model_copy(update={"total_years": 5})
    assert settled(facts=five, **vague) == ([], [])
    none = LANGUAGES.model_copy(update={"total_years": 0})
    numbered = req("2 years of experience", "experience", min_years=2)  # a number asked: that one only
    assert settled(numbered, facts=none, **vague) == ([], ['2 years required (long shot): "2 years of experience"'])
    assert settled(facts=none, experience_vague=False) == ([], [])


# Levels for beginners are what the search looks for: never a reason. Fictitious ads only.
def test_a_level_for_beginners_never_gives_a_check():
    for quote in ("Security Consulting Analyst | Early Career", "DevOps Junior", "Junior Software Engineer (Python)",
                  "Un profil junior", "Entry-level position", "Entry level", "Graduate programme",
                  "New grad 2026", "Recent graduates welcome", "Internship of 6 months", "Intern", "Stagiaire",
                  "Praktikum", "Berufseinsteiger", "Jeune diplômé"):
        assert gate(req(quote, condition="seniority")) == ([], []), quote
        assert settled(req(quote, condition="seniority"), seniority="junior") == ([], []), quote


def test_a_senior_level_is_not_eligible_and_a_level_without_a_name_follows_the_whole_ad():
    assert gate(req("Senior level", condition="seniority")) == (['senior position: "Senior level"'], [])
    assert settled(seniority="senior", seniority_evidence="Senior level") == (['Senior role: "Senior level"'], [])
    unclear = req("Experienced profile", condition="seniority")
    assert settled(unclear) == ([], [])                                           # Check: in to_check
    assert eligibility.check([unclear], LANGUAGES, "", ad()).to_check == ['level of the position: "Experienced profile"']
    assert eligibility.check([unclear], LANGUAGES, "", ad(seniority="junior")).to_check == []   # the whole ad: junior
    assert eligibility.check([unclear], LANGUAGES, "", ad(seniority="mid")).to_check == []      # not excluded


# Nationality conditions compared in code (countries.py). Fictitious profiles only.
def nationality(quote, **facts):
    profile = FACTS.model_copy(update={"nationalities": None, "work_permit": None, "residence": None, **facts})
    return gate(req(quote, condition="nationality"), facts=profile)[1]


def test_a_swiss_residence_or_right_to_work_is_met_by_a_swiss_nationality_residence_or_permit():
    for quote in ("Swiss Residence", "Valid Swiss work permit", "Right to work in Switzerland",
                  "Permis de travail suisse valable", "Gültige Schweizer Arbeitsbewilligung"):
        assert nationality(quote, nationalities=["suisse"]) == [], quote
        assert nationality(quote, nationalities=["française"], residence=["suisse"]) == [], quote
        assert nationality(quote, nationalities=["française"], work_permit="permis B") == [], quote
        assert nationality(quote, nationalities=["française"]) != [], quote             # not met: Check kept
    assert nationality("Swiss nationality required", nationalities=["française"], work_permit="permis B") != []


def test_a_member_state_of_a_group_is_met_by_one_nationality_of_the_profile():
    cern = "National of a CERN Member State or Associate Member State"
    assert nationality(cern, nationalities=["française"]) == []
    assert nationality(cern, nationalities=["indien"]) == []                            # an associate member
    assert nationality("National of a CERN Member State", nationalities=["indien"]) != []   # members only
    assert nationality(cern, nationalities=["canadienne"]) != []
    assert nationality("Citizen of an ITU Member State", nationalities=["brésilienne"]) == []
    assert nationality("Citizen of a UN Member State", nationalities=["japanese"]) == []
    assert nationality("EU/EFTA nationality", nationalities=["suisse"]) == []
    assert nationality("EU nationality", nationalities=["suisse"]) != []                # EU only: not Swiss
    assert nationality("Ressortissant de l'UE ou de l'AELE", nationalities=["norvégienne"]) == []


def test_without_a_nationality_in_the_profile_the_check_is_kept():
    assert nationality("Swiss Residence") == ['nationality asked, not given in the profile: "Swiss Residence"']
    assert nationality("National of a CERN Member State") != []
    assert nationality("Citizen of a UN Member State", nationalities=["atlantide"]) != []   # not recognised


# Match refinement: schools are not levels, a must degree condition is required, deep experience. Fictitious ads.
def test_a_master_from_a_list_of_schools_is_a_master_required():
    for options in (["HES", "university", "EPF"], ["HES", "Uni"], []):
        master = degree_req("Master required (HES, university or EPF)", "master", options)
        assert eligibility.lowest_degree(master) == "master", options
        assert settled(master, degree=("master", True)) == ([], ["Master required (long shot)"]), options
        assert settled(master, degree=("master", False)) == ([], ["Master required (long shot)"]), options
        assert settled(master, degree=("none", False)) == ([], ["Master required (long shot)"]), options
    either = degree_req("Bachelor or Master (HES, university)", "master", ["Bachelor", "Master", "HES"])
    assert eligibility.lowest_degree(either) == "bachelor"
    equivalent = degree_req("Master or equivalent experience", "master", ["Master", "equivalent"])
    assert settled(equivalent, degree=("master", False)) == ([], [])
    assert settled(equivalent, degree=("master", True)) == ([], [])
    assert settled(degree=("master", False)) == ([], [])            # no condition, not required: nothing


def test_deep_experience_without_a_number_counts_as_vague_years(monkeypatch):
    monkeypatch.setattr(config, "MATCH_VAGUE_YEARS", 3)
    years_settings(monkeypatch)
    deep = req("Significant IAM experience", "experience")
    assert settled(deep) == ([], ["Strong IAM experience required (long shot)"])   # 2 in the profile: a domain named
    assert settled(req("Experience with Docker", "experience")) == ([], [])
    numbered = req("2 years of experience", "experience", min_years=2)
    assert settled(deep, numbered, facts=LANGUAGES.model_copy(update={"total_years": 5})) == ([], [])
    assert settled(deep, facts=LANGUAGES.model_copy(update={"total_years": 5})) == ([], [])
    vague = {"experience_vague": True, "experience_evidence": "several years of experience"}
    assert settled(deep, **vague) == (['Several years required: "several years of experience"'], [])   # once


def test_years_required_by_the_whole_ad_count_even_when_the_line_is_nice(monkeypatch):
    years_settings(monkeypatch)
    quote = "5 to 8 years of experience in technical support"
    nice = req(quote, "experience", kind="nice", min_years=5)
    assert settled(nice) == ([], [])                                     # the requirements alone: nothing
    assert settled(nice, min_years_required=5, min_years_evidence=quote) == ([f'5 years required: "{quote}"'], [])
    two = req("2 years of Python", "experience", min_years=2)            # a must line under the whole ad: replaced
    assert settled(two, min_years_required=5, min_years_evidence=quote) == ([f'5 years required: "{quote}"'], [])
    six = req("6 years of Python", "experience", min_years=6)            # a must line above it: that one
    assert settled(six, min_years_required=5, min_years_evidence=quote) == (['6 years required: "6 years of Python"'], [])
    vague = {"experience_vague": True, "experience_evidence": "several years of experience"}
    five = LANGUAGES.model_copy(update={"total_years": 5})
    assert settled(facts=five, min_years_required=5, min_years_evidence=quote, **vague) == ([], [])   # no vague years


def test_the_highest_degree_of_the_ad_and_of_the_must_lines_is_required():
    bcv = degree_req("Master (HES, universitaire ou EPF)", "master", ["HES", "universitaire", "EPF"])
    assert settled(bcv, degree=("bachelor", True)) == ([], ["Master required (long shot)"])
    for schools in (["ETH", "FH", "Uni"], ["university", "EPF"]):
        assert settled(degree_req("Master", "master", schools), degree=("bachelor", True))[1] == [
            "Master required (long shot)"], schools
    either = degree_req("Bachelor or Master", "bachelor", ["Bachelor", "Master"])
    assert settled(either, degree=("master", True)) == ([], [])          # a lower degree offered: a bachelor
    cfc = degree_req("Master or CFC", "master", ["Master", "CFC"])
    assert settled(cfc, degree=("master", True)) == ([], [])
    equivalent = degree_req("Master or equivalent experience", "master", ["Master", "equivalent experience"])
    assert settled(equivalent, degree=("master", True)) == ([], [])



# Two kinds of vague experience, decided in code from the quote (requirements.vague_experience). Fictitious ads.
NOT_EXPERIENCE = ("Solid understanding of software design principles, RESTful APIs, relational databases, and SQL.",
                  "Strong software engineering skills",
                  "Proficient in NGS data analysis, with in-depth knowledge of R/Bioconductor and/or Python.",
                  "Première expérience professionnelle ou stage significatif",
                  "Connaissances solides en Python")


def vague_ad(quote):
    return {"experience_vague": True, "experience_evidence": quote}


def test_skills_knowledge_and_wording_for_beginners_are_never_vague_years(monkeypatch):
    years_settings(monkeypatch)
    monkeypatch.setattr(config, "MATCH_VAGUE_YEARS", 3)
    for quote in NOT_EXPERIENCE:
        assert settled(**vague_ad(quote)) == ([], []), quote                       # the facts of the whole ad
        assert settled(req(quote, "experience")) == ([], []), quote                 # a must line


def test_deep_experience_on_a_tool_is_a_soft_blocker_and_general_experience_is_not_eligible(monkeypatch):
    years_settings(monkeypatch)
    monkeypatch.setattr(config, "MATCH_VAGUE_YEARS", 3)
    general = "several years of professional experience"
    assert settled(**vague_ad(general)) == ([f'Several years required: "{general}"'], [])
    assert settled(req(general, "experience")) == ([f'Several years required: "{general}"'], [])
    deep = {"Strong Kubernetes experience": "Kubernetes",
            "Strong, practical experience building and operating REST API backends": "REST API",
            "Experience delivering production software: You can explain the problems you solved": "delivering production software"}
    for quote, name in deep.items():
        assert settled(**vague_ad(quote)) == ([], [f"Strong {name} experience required (long shot)"]), quote
    kubernetes = vague_ad("Strong Kubernetes experience")
    assert settled(req("Strong Kubernetes experience", "experience")) == (
        [], ["Strong Kubernetes experience required (long shot)"])              # the same from a must line
    master = degree_req("Master's degree", "master")
    excluded, _ = settled(master, degree=("master", True), **kubernetes)
    assert excluded == ["Master required, Strong Kubernetes experience required (soft blockers)"]
    five = LANGUAGES.model_copy(update={"total_years": 5})
    assert settled(facts=five, **kubernetes) == ([], [])                         # enough years: nothing
    unknown = LANGUAGES.model_copy(update={"total_years": None})
    assert eligibility.check([], unknown, "", ad(**kubernetes)).to_check == [
        'Strong Kubernetes experience required, total experience not given in the profile: "Strong Kubernetes experience"']
