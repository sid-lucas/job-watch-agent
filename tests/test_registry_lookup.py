"""Find a company in the registry by a typed name, and step 1 of adding a company (no network, no LLM)."""
from job_watch.registry.add_company import AddRequest, check
from job_watch.registry.lookup import find_company, folded

REGISTRY = {
    "Lombard Odier": {"status": "ok", "aliases": ["LODH", "Banque Lombard Odier & Cie"]},
    "Société Générale": {"status": "blocked"},
    "Rolex SA": {"status": "ok"},
    "ICRC": {"status": "ok", "aliases": ["Comité international de la Croix-Rouge"]},
}


def found(typed):
    match = find_company(typed, REGISTRY)
    return None if match is None else (match.name, match.how)


def test_folded_text_has_no_case_accents_or_extra_spaces():
    assert folded("  Société   Générale ") == "societe generale"


def test_a_name_or_an_alias_without_case_or_accents():
    assert found("lombard odier") == ("Lombard Odier", "name")
    assert found("SOCIETE GENERALE") == ("Société Générale", "name")
    assert found("lodh") == ("Lombard Odier", "alias")
    assert found("comite international de la croix-rouge") == ("ICRC", "alias")


def test_a_close_spelling_or_the_start_of_a_longer_name():
    assert found("Lombard Odiers") == ("Lombard Odier", "close")
    assert found("rolex") == ("Rolex SA", "close")
    assert found("Lombard Odier Group") == ("Lombard Odier", "close")       # the registry name starts it


def test_nothing_close_enough():
    assert found("Patek Philippe") is None and found("") is None and found("UBS") is None
    assert found("Rol") is None                                              # too short for a start


def test_step_1_already_listed_unless_a_context_says_it_is_another_one():
    listed = check(AddRequest(name="lodh"), REGISTRY)
    assert listed.next_step == "already_listed" and listed.found.name == "Lombard Odier"
    other = check(AddRequest(name="lodh", context="a cleaning company in Lyon"), REGISTRY)
    assert other.next_step == "identify" and other.found.name == "Lombard Odier"
    new = check(AddRequest(name="Patek Philippe"), REGISTRY)
    assert new.next_step == "identify" and new.found is None
