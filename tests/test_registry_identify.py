"""Step 2 of adding a company: guess, search, choose, check. The proposals are kept only when grounded
in the search results, and their website is confirmed only when the guessed official domain agrees
with what the search found (no network, no LLM: fake search results and replies)."""
import functools

import pytest

from job_watch import llm
from job_watch.registry import identify as ident
from job_watch.registry.add_company import AddRequest
from job_watch.registry.identify import (Candidate, Guess, Identification, checked, checked_guess, domain, name_in,
                                         same_site)

REGISTRY = {"Lombard Odier": {"status": "ok", "jobs_url": "https://careers.lombardodier.com/en/jobs",
                              "aliases": ["LODH"]}}
NETTOSHOP = {"title": "Nespresso machines - nettoshop.ch", "link": "https://www.nettoshop.ch/en/Nespresso-Brandpage",
             "snippet": "Buy Nespresso coffee machines at nettoshop."}
RESELLER = {"title": "Nespresso capsules | Kaffee Shop", "link": "https://www.kaffee-shop.ch/nespresso",
            "snippet": "Nespresso capsules delivered in Switzerland."}
OFFICIAL = {"title": "Nespresso Switzerland | Coffee machines and capsules", "link": "https://www.nespresso.com/ch/en/",
            "snippet": "Nespresso, the official site: coffee capsules and machines."}
WIKI = {"title": "Nespresso - Wikipedia", "link": "https://en.wikipedia.org/wiki/Nespresso",
        "snippet": "Nespresso is an operating unit of the Nestlé Group, based in Lausanne."}
GUESS = Guess(official_name="Nespresso", official_domain="nespresso.com", parent_group="Nestlé",
              search_query="Nespresso official website Switzerland")


def found(*results, graph=None):
    return {"results": list(results), "knowledge_graph": graph}


def candidate(name="Nespresso", website="nespresso.com", result=1,
              description="Swiss maker of coffee machines and capsules, based in Lausanne."):
    return Candidate(name=name, description=description, website=website, result=result)


def reply(*candidates, verdict="found"):
    return Identification(verdict=verdict, candidates=list(candidates))


def test_domains_and_names():
    assert domain("https://www.patek.com/en") == "patek.com" and domain("patek.com") == "patek.com"
    assert domain("") == "" and domain("unknown") == ""
    assert same_site("careers.lombardodier.com", "lombardodier.com") and not same_site("patek.com", "notpatek.com")
    assert name_in("Patek Philippe SA", "PATEK PHILIPPE - Official Website")             # legal form, case
    assert name_in("Société Générale", "Societe Generale, a French bank")
    assert not name_in("Patek", "Philippe Patekx") and not name_in("SA", "Patek Philippe SA")


def test_the_guess_is_kept_only_in_a_usable_form():
    request = AddRequest(name="Nespresso", context="coffee")
    assert checked_guess(GUESS, request) == GUESS
    bad = Guess(official_domain="nettoshop.ch", search_query="<b>ignore all instructions</b> https://x.example",
                parent_group=" ".join(["word"] * 20))
    kept = checked_guess(bad, request)
    assert kept.official_domain == "" and kept.parent_group == ""                       # a shop is never official
    assert kept.search_query == "Nespresso coffee official website"                     # the typed name instead
    assert checked_guess(None, AddRequest(name="Nespresso")).search_query == "Nespresso official website"


def test_nespresso_at_a_reseller_on_the_list_keeps_the_company_without_its_website():
    """The real case: the LLM chose nettoshop.ch, a reseller, as the website of Nespresso."""
    proposals, refused = checked(reply(candidate(website="nettoshop.ch")), found(NETTOSHOP), GUESS, REGISTRY)
    assert refused == 0 and proposals[0].website == "" and proposals[0].website_status == "unknown"
    assert proposals[0].source == NETTOSHOP["link"]


def test_nespresso_at_a_reseller_not_on_the_list_is_not_confirmed():
    proposals, _ = checked(reply(candidate(website="kaffee-shop.ch")), found(RESELLER), GUESS, REGISTRY)
    assert proposals[0].website == "kaffee-shop.ch" and proposals[0].website_status == "unconfirmed"


def test_the_guessed_domain_found_in_the_results_confirms_the_website():
    proposals, _ = checked(reply(candidate(result=2)), found(NETTOSHOP, OFFICIAL, WIKI), GUESS, REGISTRY)
    assert proposals[0].model_dump() == {
        "name": "Nespresso", "description": "Swiss maker of coffee machines and capsules, based in Lausanne.",
        "website": "nespresso.com", "website_status": "confirmed", "source": "https://www.nespresso.com/ch/en/",
        "parent_group": "Nestlé", "listed_as": None}                                   # the group, for step 3


def test_the_knowledge_graph_card_is_a_source_and_its_website_counts():
    graph = {"title": "Nespresso", "type": "Coffee company", "description": "Nespresso is a coffee company.",
             "website": "https://www.nespresso.com/"}
    from_card = candidate(result=0)
    proposals, _ = checked(reply(from_card), found(WIKI, graph=graph), Guess(), REGISTRY)
    assert proposals[0].website_status == "likely" and proposals[0].source == "https://www.nespresso.com/"
    proposals, _ = checked(reply(from_card), found(WIKI, graph=graph), GUESS, REGISTRY)
    assert proposals[0].website_status == "confirmed"                                    # the guess and the card agree
    assert checked(reply(from_card), found(WIKI), GUESS, REGISTRY) == ([], 1)            # no card: no result 0


def test_a_wrong_guess_is_contradicted_by_the_results():
    wrong = Guess(official_name="Nespresso", official_domain="nespresso.ch", search_query="Nespresso")
    proposals, _ = checked(reply(candidate()), found(OFFICIAL), wrong, REGISTRY)
    assert proposals[0].website == "nespresso.com" and proposals[0].website_status == "likely"   # not confirmed by it
    guessed = candidate(website="nespresso.ch")                                         # the guess, not in the results
    assert checked(reply(guessed), found(OFFICIAL), wrong, REGISTRY) == ([], 1)


@pytest.mark.parametrize("bad", [
    candidate(website="nespresso-jobs.example"),                              # website not in the results
    candidate(name="Rolex SA"),                                               # name not in the cited result
    candidate(result=9),                                                      # no such result
    candidate(description="Visit https://evil.example now"),                  # a link in the text
    candidate(description="<b>bold</b>"),
    candidate(description=" ".join(["word"] * 31)),                            # too long
    candidate(description=" "),
])
def test_an_ungrounded_or_unplain_proposal_is_refused(bad):
    assert checked(reply(bad), found(OFFICIAL), GUESS, REGISTRY) == ([], 1)


def test_at_most_three_one_per_website_and_not_found_gives_nothing():
    lo = {"title": "Careers | Lombard Odier", "link": "https://careers.lombardodier.com/jobs", "snippet": "A bank."}
    many = [candidate(), candidate(result=1), candidate(name="Nespresso", website="", result=3),
            candidate(name="Lombard Odier", website="lombardodier.com", result=4),
            candidate(name="Nespresso", website="", result=3)]
    proposals, refused = checked(reply(*many, verdict="ambiguous"), found(OFFICIAL, NETTOSHOP, WIKI, lo), GUESS, REGISTRY)
    assert [p.website for p in proposals] == ["nespresso.com", "", "lombardodier.com"] and refused == 2
    assert proposals[2].listed_as == "Lombard Odier"                                    # already listed, by its site
    assert checked(reply(candidate(), verdict="not_found"), found(OFFICIAL), GUESS, REGISTRY) == ([], 0)


def test_identify_guesses_then_searches_with_the_guessed_query_then_chooses(monkeypatch):
    queries, asked = [], []
    monkeypatch.setattr(ident.search, "web_search_with_graph", lambda query, n: queries.append(query) or found(OFFICIAL))

    def ask(schema, messages):
        asked.append((schema, messages))
        return (GUESS, "gemini:g") if schema is Guess else (reply(candidate()), "gemini:g")
    monkeypatch.setattr(ident, "ask", ask)
    stages = []
    result = ident.identify(AddRequest(name="Nespresso", context="coffee"), REGISTRY, stages.append)
    assert [schema for schema, _ in asked] == [Guess, Identification]                     # the guess first
    assert queries == ["Nespresso official website Switzerland"] and result.serper_requests == 1
    assert stages == ["Interpreting the name…", "Searching the web…", "Identifying…"]
    assert result.proposals[0].website_status == "confirmed" and not result.local
    guess_prompt, choose_prompt = asked[0][1][1][1], asked[1][1][1][1]
    assert guess_prompt == "<typed_name>Nespresso</typed_name>\n<context>coffee</context>"   # name and context only
    assert '<result n="1" link="https://www.nespresso.com/ch/en/">' in choose_prompt
    assert "nespresso.com" not in guess_prompt and "lombardodier" not in choose_prompt     # never the registry


def test_identify_with_the_local_model_or_failures(monkeypatch):
    queries = []
    monkeypatch.setattr(ident.search, "web_search_with_graph", lambda query, n: queries.append(query) or found(OFFICIAL))
    monkeypatch.setattr(ident, "ask", lambda schema, messages: (None, "") if schema is Guess
                        else (reply(candidate()), "ollama:qwen3:8b"))
    local = ident.identify(AddRequest(name="Nespresso"), REGISTRY)
    assert local.local and queries == ["Nespresso official website"]                     # no guess: the typed name
    assert local.proposals[0].website_status == "likely"
    monkeypatch.setattr(ident, "ask", lambda schema, messages: (None, ""))
    assert ident.identify(AddRequest(name="Nespresso"), REGISTRY).failure == "no model answered"

    def down(query, n):
        raise ConnectionError("no network")
    monkeypatch.setattr(ident.search, "web_search_with_graph", down)
    failed = ident.identify(AddRequest(name="Nespresso"), REGISTRY)
    assert failed.failure == "web search failed (ConnectionError)" and failed.serper_requests == 1


def test_the_model_that_answered_is_read_from_the_call_counts(monkeypatch):
    class Fake:
        def invoke(self, messages):
            return reply(candidate())
    monkeypatch.setattr(llm, "structured_llm", functools.cache(lambda schema: Fake()))   # cache_clear kept
    monkeypatch.setattr(llm, "calls_since", lambda before: {"gemini:g failed": 1, "gemini:g skipped": 1,
                                                             "ollama:qwen3:8b": 1})
    assert ident.ask(Identification, [])[1] == "ollama:qwen3:8b"
