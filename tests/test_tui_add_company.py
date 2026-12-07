"""Add a company (Collect, a): registry first, then the identification and the careers page, faked."""
import asyncio

from job_watch.tui import collect as tui_collect
from job_watch.tui.app import JobWatchApp
from tests.tui_helpers import (
    _collect, _fake_graph, has_color, _proposal, _fake_identify, _add_form, _fake_careers, _page,
    _settled, _ask, _question, _registry, _waits_for_a_key)


def test_add_a_company_found_in_the_registry_needs_no_web_search(databases, monkeypatch):
    asked = _fake_identify(monkeypatch)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            collect = await _collect(app, pilot)
            screen = await _add_form(app, pilot)
            assert screen.focused.id == "add-name"
            assert (await _ask(app, pilot, ""))[0] == "A name is needed."
            result, usage = await _ask(app, pilot, "banque de geneve")             # an alias, no case or accents
            assert result == ("Already in your list as “Bank” (matched its alias “Banque de Genève”). "
                              "Another company with this name? Add context and press [ENTER].") and usage == ""
            result, _ = await _ask(app, pilot, "Gone")
            assert "Its registry status is “blocked”: it is not collected." in result
            assert asked == [] and _question(screen) == ""                       # no Serper request, no question
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is collect
            app.set_task("match", 3)
            assert collect.check_action("add", ()) is False                      # hidden during a task
    asyncio.run(run())


def test_add_a_company_listed_with_a_context_asks_if_it_is_the_same_before_any_search(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    asked = _fake_identify(monkeypatch, Identified(serper_requests=1, failure="no model answered"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "Bank", "informatique Lausanne")
            assert result == "Bank is already in your list." and usage == ""
            assert _question(screen) == "▶ Is it the same company?   [y] Yes, nothing to add   [n] No, search the web"
            assert asked == [] and _waits_for_a_key(screen)                      # no request before the answer
            await pilot.press("y")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == "Nothing to add: Bank is already in your list."
            assert asked == [] and screen.focused.id == "add-context"
            await _ask(app, pilot, "Bank", "informatique Lausanne")
            await pilot.press("n")                                               # only n searches the web
            result, usage = await _settled(app, pilot)
            assert [r.context for r in asked] == ["informatique Lausanne"] and usage == "1 Serper request used"
    asyncio.run(run())


def test_add_a_company_one_proposal_goes_straight_to_its_careers_page_then_one_final_question(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    asked = _fake_identify(monkeypatch, Identified(proposals=[_proposal("Nespresso", "nespresso.com", status="confirmed")],
                                                   serper_requests=1, model="gemini:g"))
    looked = _fake_careers(monkeypatch, _page("https://www.nespresso.com/ch/en/jobs", pages=3))
    graph, seen = _fake_graph()
    monkeypatch.setattr(tui_collect, "build_graph", lambda: graph)
    monkeypatch.setattr(tui_collect, "planned_steps", lambda sources, companies=None, read_all=False: 3)

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            collect = await _collect(app, pilot)
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "nespresso", "coffee")
            assert [r.context for r in asked] == ["coffee"] and [p.name for p in looked] == ["Nespresso"]   # no y between
            assert result.splitlines() == [
                "“nespresso” → Nespresso (nespresso.com · website confirmed).",
                "It will be added as “Nespresso” (careers page: https://www.nespresso.com/ch/en/jobs)."]
            assert _question(screen) == "▶ Add Nespresso to your list?   [y] Yes   [n] No"
            assert has_color(app, screen.query_one("#add-question"), "accent") and _waits_for_a_key(screen)
            assert usage == "1 Serper request used · 3 pages opened"
            assert "Nespresso" not in _registry()                               # nothing before y
            await pilot.press("y")
            await pilot.pause()
            entry = _registry()["Nespresso"]
            assert (entry["status"], entry["jobs_url"], entry["aliases"], entry["website"], entry["context"]) == \
                ("ok", "https://www.nespresso.com/ch/en/jobs", [], "nespresso.com", "coffee")
            assert entry["resolved_by"] == "add company (app)" and entry["verified"]["trail"][0]["page_type"] == "job_list"
            assert str(screen.query_one("#add-result").render()) == \
                "✓ Nespresso added to your company list (careers page: https://www.nespresso.com/ch/en/jobs)."
            assert has_color(app, screen.query_one("#add-result"), "success")
            assert _question(screen) == "▶ Collect its offers now?   [y] Yes ([ENTER])   [n] No" and _waits_for_a_key(screen)
            await pilot.press("enter")                                           # Enter = y
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.screen is collect
            assert seen["sources"] == ["career_sites"] and seen["companies"] == ["Nespresso"]   # that one alone
            assert collect.unticked == set()                                     # the ticks unchanged
    asyncio.run(run())


def test_add_a_company_whose_offers_are_published_by_its_group(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, _page("https://jobs.nestle.com/search", owner="group", serper=1, pages=5))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "nespresso")
            assert result.splitlines() == [
                "“nespresso” → Nespresso (nespresso.com · website confirmed), part of Nestlé.",
                "Its job offers are published by Nestlé: it will be added as “Nestlé” "
                "(careers page: https://jobs.nestle.com/search)."]
            assert _question(screen) == "▶ Add Nestlé to your list?   [y] Yes   [n] No"
            assert usage == "2 Serper requests used · 5 pages opened"
            await pilot.press("y")
            await pilot.pause()
            entry = _registry()["Nestlé"]
            assert entry["aliases"] == ["Nespresso"] and entry["added_for"] == "Nespresso"   # brand and typed name
            assert str(screen.query_one("#add-result").render()).startswith("✓ Nestlé added to your company list")
            await pilot.press("n")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == \
                "✓ Nestlé is in your company list. It will be collected with the others."
            assert _question(screen) == "" and screen.focused.id == "add-context"
    asyncio.run(run())


def test_add_a_company_whose_group_is_already_listed_offers_an_alias_only(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.registry.store import save_registry
    registry = _registry() | {"Nestlé": {"status": "ok", "jobs_url": "https://jobs.nestle.com/search", "aliases": []}}
    save_registry(registry)
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, _page("https://jobs.nestle.com/search", owner="group"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "Nespresso")
            assert result.splitlines()[1] == "Nestlé is already in your list: its job list covers Nespresso."
            assert _question(screen) == "▶ Add “Nespresso” as an alias of Nestlé?   [y] Yes   [n] No"
            await pilot.press("n")
            await pilot.pause()
            assert _registry()["Nestlé"]["aliases"] == [] and set(_registry()) == set(registry)   # nothing written
            await _ask(app, pilot, "Nespresso")
            await pilot.press("y")
            await pilot.pause()
            assert _registry()["Nestlé"]["aliases"] == ["Nespresso"] and set(_registry()) == set(registry)
            assert str(screen.query_one("#add-result").render()) == "✓ “Nespresso” added to Nestlé in your company list."
    asyncio.run(run())


def test_add_a_company_no_at_the_final_question_writes_nothing(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.tui.add_company import NOTHING_WRITTEN
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Kaffee Shop", "kaffee-shop.ch", status="unconfirmed")]))
    _fake_careers(monkeypatch, _page("https://www.kaffee-shop.ch/jobs"))
    before = _registry()

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "kaffee")
            assert result.splitlines()[:2] == ["“kaffee” → Kaffee Shop (kaffee-shop.ch · website not confirmed).",
                                               "Its website is not confirmed: check the careers page before saying yes."]
            assert has_color(app, screen.query_one("#add-result"), "warning")    # in the final question, no extra one
            await pilot.press("n")
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == NOTHING_WRITTEN
            assert screen.focused.id == "add-context" and not screen.query_one("#add-context").disabled
            assert _registry() == before
    asyncio.run(run())


def test_add_a_company_without_a_careers_page_says_why_site_by_site_and_writes_nothing(databases, monkeypatch):
    from job_watch.registry.careers import CareersPage
    from job_watch.registry.identify import Identified
    _fake_identify(monkeypatch, Identified(serper_requests=1, proposals=[
        _proposal("Nespresso", "nespresso.com", status="confirmed", parent="Nestlé")]))
    _fake_careers(monkeypatch, CareersPage(serper_requests=1, pages=0, failures=[
        "nespresso.com: page failed to load: connection closed by the site (bot protection?)",
        "nestle.ch: robots.txt unreadable (site unreachable, network unreachable): not opened, by caution"]))
    before = _registry()

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            await _add_form(app, pilot)
            result, usage = await _ask(app, pilot, "Nespresso")
            assert result.splitlines() == [
                "No careers page found for Nespresso:",
                "  nespresso.com: page failed to load: connection closed by the site (bot protection?)",
                "  nestle.ch: robots.txt unreadable (site unreachable, network unreachable): not opened, by caution",
                "Nothing written."]
            assert usage == "2 Serper requests used" and _registry() == before
    asyncio.run(run())


def test_add_a_company_several_proposals_choose_one_then_its_careers_page(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    three = Identified(serper_requests=1, proposals=[
        _proposal("Acme SA", "acme.ch"), _proposal("Acme Watches", "acme-watches.ch", status="unknown"),
        _proposal("Acme Bank", "acmebank.ch", listed_as="Bank")])
    asked = _fake_identify(monkeypatch, three, three)
    looked = _fake_careers(monkeypatch, _page("https://jobs.acme-watches.ch/"))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await _add_form(app, pilot)
            result, _ = await _ask(app, pilot, "Acme")
            lines = result.splitlines()
            assert lines[0].startswith("1. Acme SA — ") and lines[2].startswith("2. Acme Watches — ")
            assert lines[2].endswith("(acme-watches.ch · website unknown)")
            assert lines[6] == "   This is “Bank”, already in your list."
            assert _question(screen) == ("▶ Which company?   [1] Acme SA   [2] Acme Watches   [3] Acme Bank   "
                                         "[n] None, add context")
            assert looked == [] and _waits_for_a_key(screen)                     # waits for a choice
            await pilot.press("3")                                               # already listed
            await pilot.pause()
            assert str(screen.query_one("#add-result").render()) == \
                "Acme Bank is “Bank”, already in your list: nothing to add." and looked == []
            await _ask(app, pilot, "Acme", "watches")
            await pilot.press("2")
            result, _ = await _settled(app, pilot)
            assert [p.name for p in looked] == ["Acme Watches"] and len(asked) == 2
            assert result.splitlines()[1] == "Its website is unknown: check the careers page before saying yes."
    asyncio.run(run())


def test_add_a_company_says_when_the_local_model_answered_or_nothing_was_found(databases, monkeypatch):
    from job_watch.registry.identify import Identified
    from job_watch.tui.add_company import LOCAL_MODEL, NOT_IDENTIFIED
    _fake_identify(monkeypatch, Identified(proposals=[_proposal("Acme SA", "acme.ch")], serper_requests=1,
                                           model="ollama:qwen3:8b", local=True),
                   Identified(serper_requests=1, refused=2, model="gemini:g"),
                   Identified(serper_requests=1, failure="web search failed (ConnectionError)"))
    _fake_careers(monkeypatch, _page("https://www.acme.ch/jobs", pages=1))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(120, 36)) as pilot:
            screen = await _add_form(app, pilot)
            _, usage = await _ask(app, pilot, "Acme")
            assert usage.splitlines() == ["1 Serper request used · 1 page opened", LOCAL_MODEL]
            await pilot.press("n")                                               # no to the final question
            result, usage = await _ask(app, pilot, "Acme")
            assert result == NOT_IDENTIFIED and usage == "1 Serper request used"
            assert screen.focused.id == "add-context"
            result, _ = await _ask(app, pilot, "Acme")
            assert result == NOT_IDENTIFIED + " (web search failed (ConnectionError))"
    asyncio.run(run())
