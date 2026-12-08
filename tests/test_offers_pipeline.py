"""Collection pipeline with career sites: offers table, node, conversion (no LLM, no browser).

Every database and registry is temporary: data/ is never touched.
"""
import json
import sqlite3

import pytest

from job_watch import config
from job_watch.list_agent.collect import CompanyCollection, DetailAnswers, DetailCollection
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers import career_sites, storage
from job_watch.offers.criteria import Answer
from job_watch.offers.nodes import deduplicate
from job_watch.offers.scoring import Asked


@pytest.fixture(autouse=True)
def temporary_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "registry.json")
    return tmp_path


def rss_offer(link, title="Security Engineer", company="Bank"):
    return {"key": storage.rss_key(link), "title": title, "company": company, "location": "unknown",
            "description": "text", "source": "swissdevjobs", "link": link, "published": "", "fetched": "",
            "score": 30, "reasons": ["security title (+30)"], "status": "new"}


def test_save_offers_uses_company_and_key():
    first = [rss_offer("https://a.example/1"), rss_offer("https://a.example/1")]    # same offer twice
    assert storage.save_offers(first) == [("Bank", "url:https://a.example/1")]
    career = {**rss_offer(""), "key": "ref:12", "company": "Watchmaker", "source": "career_site",
              **asked([("c1", "yes", "SOC")], full_ad=True).model_dump()}
    other = {**career, "company": "Bank", "criteria_answers": None}                  # same key, other company
    assert storage.save_offers([career, other]) == [("Watchmaker", "ref:12"), ("Bank", "ref:12")]
    conn = storage.connect()
    conn.row_factory = sqlite3.Row
    stored = {r["company"]: storage.row_to_offer(r) for r in conn.execute("SELECT * FROM offers")}
    conn.close()
    assert stored["Watchmaker"]["criteria_answers"] == [{"id": "c1", "answer": "yes", "quote": "SOC"}]
    assert stored["Watchmaker"]["full_ad"] == 1 and stored["Watchmaker"]["criteria_model"] == "fake:model"
    assert stored["Bank"]["criteria_answers"] is None                                # every model failed


def test_offers_without_link_are_not_duplicates_of_each_other():
    offers = [{**rss_offer(""), "title": "Analyst"}, {**rss_offer(""), "title": "Engineer"},
              {**rss_offer("https://a.example/1"), "title": "Tester"},
              {**rss_offer("https://a.example/1"), "title": "Tester (copy)"}]
    assert [o["title"] for o in deduplicate({"offers": offers})["offers"]] == ["Analyst", "Engineer", "Tester"]


def test_registry_companies_with_a_job_list():
    registry = {"Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"},
                "Blocked": {"status": "blocked", "jobs_url": "https://blocked.example/jobs"},
                "None": {"status": "not_found", "jobs_url": None},
                "Watchmaker": {"status": "ok", "jobs_url": "https://watch.example/jobs"}}
    assert career_sites.registry_companies(registry) == [("Bank", "https://bank.example/jobs"),
                                                         ("Watchmaker", "https://watch.example/jobs")]
    assert career_sites.registry_companies(registry, ["watchmaker"]) == [("Watchmaker", "https://watch.example/jobs")]


def listed(key, title, link=""):
    return CheckedOffer(title=title, location="Geneva", link=link, reference="", verified=bool(link), key=key)


def collection(company, offers):
    return CompanyCollection(company=company, url=f"https://{company.lower()}.example/jobs", stop="finish", seen="2026-11-25",
                             pages_reached=1, offers=offers, new_keys=[o.key for o in offers], new_kept=offers,
                             failed_chunks=0, model_calls={}, seconds=1)


def details(company, items, texts):
    return DetailCollection(company=company, details=items, texts=texts, refused_pages=[], failed_extractions=[],
                            skipped=[], model_calls={})


def asked(answers, full_ad=False, questions=None):
    from job_watch import config
    return Asked(criteria_questions=questions or config.SETTINGS.questions_id,
                 criteria_answers=[Answer(id=i, answer=a, quote=q) for i, a, q in answers],
                 criteria_model="fake:model", full_ad=full_ad)


def detail_answers(key):
    return DetailAnswers(key=key, asked=asked([("c1", "yes", "page text")], full_ad=True))


def test_to_offers_keeps_offers_without_detail():
    """The answers of the page win; an offer without detail keeps the answers on the listing."""
    a, b = listed("a", "Security Analyst", "https://bank.example/a"), listed("b", "SOC Analyst")
    a.asked = b.asked = asked([("c1", "yes", "Analyst")])
    found = career_sites.to_offers(collection("Bank", [a, b]),
                                   details("Bank", [detail_answers("a")], {"a": "Security Analyst page text"}),
                                   "2026-11-25")
    assert [(o["key"], o["description"], o["full_ad"], o["criteria_answers"][0]["quote"]) for o in found] == [
        ("a", "Security Analyst page text", True, "page text"), ("b", "", False, "Analyst")]
    assert found[0]["published"] == "" and found[1]["list_url"] == "https://bank.example/jobs"


def test_the_publication_date_of_a_page_is_read_by_the_code():
    from datetime import date
    from job_watch.offers.scoring import posted_date
    a = listed("a", "ML Engineer", "https://bank.example/a")
    found = career_sites.to_offers(collection("Bank", [a]),
                                   details("Bank", [detail_answers("a")], {"a": "ML Engineer\nPosted 3 Days Ago"}),
                                   "2026-11-27T10:00:00+00:00")
    assert found[0]["published"] == "2026-11-24"
    # A stored page without a date: the relative date is read from the text and the fetch day
    stored = {**found[0], "published": "", "fetched": "2026-11-20T08:00:00+00:00"}
    assert posted_date(stored) == date(2026, 11, 17)
    assert posted_date({**stored, "source": "swissdevjobs"}) is None          # an RSS description is not read


def test_a_company_that_fails_does_not_stop_the_others(monkeypatch):
    config.REGISTRY_PATH.write_text(json.dumps({
        "Broken": {"status": "ok", "jobs_url": "https://broken.example/jobs"},
        "Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"}}))

    def fake_collect(company, url, conn, log=None):
        if company == "Broken":
            raise RuntimeError("browser crashed")
        return collection(company, [listed("a", "Security Analyst", "https://bank.example/a")])

    monkeypatch.setattr(career_sites, "collect_company", fake_collect)
    monkeypatch.setattr(career_sites, "collect_details",
                        lambda c, log=None: details(c.company, [detail_answers("a")], {"a": "text"}))
    result = career_sites.fetch_career_sites({"offers": [rss_offer("https://rss.example/1")],
                                              "sources": ["career_sites"]})
    assert [(o["company"], o["source"]) for o in result["offers"]] == [("Bank", "swissdevjobs"),
                                                                      ("Bank", "career_site")]


def test_career_sites_can_be_skipped():
    assert career_sites.fetch_career_sites({"offers": [], "sources": ["rss"]}) == {"offers": []}


def test_listed_offers_are_written_only_with_the_offers(monkeypatch):
    """A run that fails before or while storing marks nothing as seen: the offers stay new."""
    from job_watch.list_agent.collect import save_collection
    from job_watch.offers.listed import connect as connect_listed, known_keys
    from job_watch.offers.nodes import save_results
    connect_listed().close()                                   # tables created, as fetch_career_sites does
    found = collection("Bank", [listed("a", "Security Analyst", "https://bank.example/a")])
    offer = {**rss_offer("https://bank.example/a"), "key": "a", "source": "career_site"}

    # The collection alone (crash before save_results) writes nothing
    conn = connect_listed()
    assert known_keys(conn, "Bank") == set()

    # Storing fails: neither the offer nor the listed offer is written
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")
    # A context, never monkeypatch.undo(): undo() would also restore config.DB_PATH (real data/)
    with monkeypatch.context() as patch:
        patch.setattr("job_watch.list_agent.collect.save_listed_offers", broken)
        with pytest.raises(RuntimeError):
            save_results({"offers": [offer], "collections": [found]})
    assert known_keys(conn, "Bank") == set()
    assert conn.execute("SELECT COUNT(*) FROM offers").fetchone() == (0,)

    # Storing succeeds: both are written
    assert save_results({"offers": [offer], "collections": [found]})["new_offers"] == [("Bank", "a")]
    assert known_keys(conn, "Bank") == {"a"}
    conn.close()
    assert save_collection is not None


def test_why_a_requested_company_is_not_collected():
    registry = {"Lombard Odier": {"status": "ok", "jobs_url": "https://lo.example/jobs"},
                "ICRC": {"status": "ok", "jobs_url": "https://icrc.example/jobs"},
                "Banque Cantonale Vaudoise": {"status": "blocked", "jobs_url": "https://bcv.example/jobs"},
                "Hublot": {"status": "ok", "jobs_url": None},
                "Rolex SA": {"status": "not_found", "jobs_url": None}}
    lines = career_sites.why_not_collected(
        registry, ["lombard odier", "Rolex", "Banque Cantonale Vaudoise", "Hublot", "Lombard Odiers", "Patek"])
    assert lines == [
        "Rolex: not in the registry; close names: Rolex SA",
        "Banque Cantonale Vaudoise: registry status 'blocked' (only 'ok' is collected)",
        "Hublot: no jobs_url in the registry",
        "Lombard Odiers: not in the registry; close names: Lombard Odier",
        "Patek: not in the registry",
    ]


def test_the_node_prints_why_a_company_is_not_collected(capsys):
    config.REGISTRY_PATH.write_text(json.dumps({"ICRC": {"status": "blocked", "jobs_url": "https://icrc.example"}}))
    career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"], "companies": ["ICRC", "Rolex"]})
    out = capsys.readouterr().out
    assert "fetch_career_sites: 0 companies" in out
    assert "not collected: ICRC: registry status 'blocked'" in out and "not collected: Rolex: not in the registry" in out


# ---------- criteria, RSS, rejected offers kept, rescore ----------

CRITERIA = [{"ask": "Is it a senior position?", "reject": True},          # c1
            {"ask": "Is it a SOC job?", "points": 30}]                     # c2


@pytest.fixture
def criteria(monkeypatch):
    """Settings of the tests, and a fake model: senior and SOC read from the title in the prompt."""
    from helpers import criteria_settings, fake_criteria

    def answer(prompt):
        title = next(line for line in prompt.splitlines() if line.startswith("Title: "))
        found = {}
        if "Senior" in title:
            found["c1"] = ("yes", "Senior")
        if "SOC" in title:
            found["c2"] = ("yes", "SOC")
        return found
    return fake_criteria(monkeypatch, criteria_settings(CRITERIA), answer)


def test_rss_offers_go_through_the_same_triage_and_criteria(criteria, monkeypatch):
    from job_watch.offers import nodes
    from job_watch.offers.triage import Triage
    storage.save_offers([rss_offer("https://rss.example/known")])                        # already stored
    asked_titles = []

    def fake_triage(offers, log=None, models=None):
        asked_titles.extend(o.title for o in offers)
        return [Triage(domain="Technology/IT", answered=True), Triage(domain="Finance, banking & accounting", answered=True),
                Triage(domain="Technology/IT", answered=True)][:len(offers)]

    monkeypatch.setattr(nodes, "triage_offers", fake_triage)
    state = {"offers": [rss_offer("https://rss.example/1", "SOC Analyst"), rss_offer("https://rss.example/2", "Accountant"),
                        rss_offer("https://rss.example/3", "Senior Developer"),
                        rss_offer("https://rss.example/known", "Known")]}
    triaged = nodes.triage_rss(state)
    assert asked_titles == ["SOC Analyst", "Accountant", "Senior Developer"]             # new RSS offers only
    judged = {o["title"]: (o["status"], o["score"], o["reasons"]) for o in nodes.score_offers(triaged)["offers"]}
    assert judged["SOC Analyst"] == ("new", 30, ["Is it a SOC job? (+30): 'SOC'"])
    assert judged["Accountant"] == ("rejected", 0, ["rejected: domain not kept | 'Finance, banking & accounting'"])
    assert judged["Senior Developer"] == ("rejected", 0, ["rejected: Is it a senior position? | 'Senior'"])
    # One LLM call per new RSS offer whose domain is kept; never for the known one or the accountant
    assert [p.split("Title: ")[1].split("\n")[0] for p in criteria.prompts] == ["SOC Analyst", "Senior Developer"]
    assert all("<ad>\ntext\n</ad>" in p for p in criteria.prompts)                      # the feed description


def test_rejected_offers_are_stored_with_their_reasons_and_answers(criteria):
    from job_watch.offers.nodes import save_results, score_offers
    offers = score_offers({"offers": [{**rss_offer("https://rss.example/9", "Senior SOC Analyst"),
                                       "domain": "Technology/IT"}]})["offers"]
    save_results({"offers": offers})
    conn = storage.connect()
    status, reasons, model, full_ad = conn.execute("SELECT status, reasons, criteria_model, full_ad FROM offers").fetchone()
    conn.close()
    assert status == "rejected" and json.loads(reasons) == ["rejected: Is it a senior position? | 'Senior'"]
    assert model == "" and full_ad == 0             # the fake model is not counted by llm.py; RSS: not a full ad


def test_rescore_applies_new_settings_without_any_llm(criteria, monkeypatch):
    from helpers import criteria_settings
    from job_watch import config
    from job_watch.list_agent.collect import keep
    from job_watch.offers.listed import connect as connect_listed, save_listed_offers
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.rescore import rescore
    from job_watch.offers.scoring import screen_listed
    offer = {**rss_offer("https://bank.example/a", "SOC Analyst"), "domain": "Technology/IT"}
    save_results({"offers": score_offers({"offers": [offer]})["offers"]})
    aside = listed("b", "Senior SOC Engineer")
    aside.domain = "Technology/IT"
    screen_listed(aside, "Bank")                                                 # set aside: senior
    conn = connect_listed()
    save_listed_offers(conn, "Bank", [aside], "2026-11-26", keep=keep)
    conn.close()
    calls = len(criteria.prompts)

    # Same questions, other points and no reject: the stored answers are checked and scored again
    monkeypatch.setattr(config, "SETTINGS", criteria_settings([{"ask": "Is it a senior position?", "points": -10},
                                                               {"ask": "Is it a SOC job?", "points": 5}]))
    assert config.SETTINGS.questions_id == criteria_settings(CRITERIA).questions_id
    report = rescore()
    assert len(criteria.prompts) == calls                                        # no LLM call
    assert [(c.title, c.before, c.after) for c in report.offer_changes] == [("SOC Analyst", "kept, score 30",
                                                                             "kept, score 5")]
    assert [(c.title, c.before, c.after) for c in report.listed_changes] == [("Senior SOC Engineer", "set aside",
                                                                              "kept")]
    assert [c.title for c in report.kept_without_detail] == ["Senior SOC Engineer"]
    conn = storage.connect()
    assert conn.execute("SELECT score FROM offers").fetchone() == (5,)
    assert conn.execute("SELECT kept, reject_reason FROM listed_offers").fetchone() == (1, "")
    conn.close()

    # Other questions: the answers are not used, the stored values stay
    monkeypatch.setattr(config, "SETTINGS", criteria_settings([{"ask": "Is it remote?", "points": 50}]))
    report = rescore()
    assert report.offers_not_rescored == 1 and report.listed_not_rescored == 1 and not report.offer_changes


def test_rescore_asks_again_only_what_has_no_answers_to_the_current_questions(criteria, monkeypatch):
    from helpers import criteria_settings
    from job_watch import config
    from job_watch.list_agent.collect import keep
    from job_watch.offers.listed import connect as connect_listed, save_listed_offers
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.rescore import rescore, to_ask
    from job_watch.offers.scoring import screen_listed
    save_results({"offers": score_offers({"offers": [{**rss_offer("https://x.example/1", "SOC Analyst"),
                                                     "domain": "Technology/IT"}]})["offers"]})
    old = listed("b", "Senior SOC Engineer")
    old.domain = "Technology/IT"
    screen_listed(old, "Bank")
    hr = listed("c", "HR Partner")
    hr.domain, hr.rejected_by = "HR, legal & administration", ["rejected: domain not kept | 'HR'"]
    conn = connect_listed()
    save_listed_offers(conn, "Bank", [old, hr], "2026-11-27", keep=keep)
    conn.close()
    assert to_ask() == (0, 0)

    # A question added: every answer is outdated; the domain set aside is never asked
    monkeypatch.setattr(config, "SETTINGS", criteria_settings([*CRITERIA, {"ask": "Is it remote?", "points": 5}]))
    criteria.settings = config.SETTINGS
    assert to_ask() == (1, 1)
    calls = len(criteria.prompts)
    with pytest.raises(ValueError):
        rescore(write=False, ask_missing=True)                                  # asking always writes
    report = rescore(ask_missing=True)
    assert (report.offers_asked, report.listed_asked) == (1, 1) and len(criteria.prompts) == calls + 2
    assert report.offers_not_rescored == report.listed_not_rescored == 0
    assert to_ask() == (0, 0)                                                   # answers stored
    assert rescore(ask_missing=True).offers_asked == 0 and len(criteria.prompts) == calls + 2


def test_each_answer_stays_on_its_criterion_from_the_call_to_the_rescore(monkeypatch):
    """c1..cN follow the order of CRITERIA at the call, in the database and at the rescore; another
    order of the same questions is other questions (other fingerprint): stored answers are not reused."""
    from helpers import criteria_settings, fake_criteria
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.rescore import rescore
    questions = [{"ask": "Is it about AI?", "points": 30, "label": "AI"},
                 {"ask": "Is it a SOC job?", "points": 25, "label": "SOC"},
                 {"ask": "Is the workload below 80%?", "points": -10, "label": "part-time"}]
    fake_criteria(monkeypatch, criteria_settings(questions), lambda prompt: {"c2": ("yes", "SOC")})
    offer = {**rss_offer("https://rss.example/soc", "SOC Analyst"), "domain": "Technology/IT"}
    save_results({"offers": score_offers({"offers": [offer]})["offers"]})
    conn = storage.connect()
    conn.row_factory = sqlite3.Row
    stored = storage.row_to_offer(conn.execute("SELECT * FROM offers").fetchone())
    conn.close()
    assert [a["id"] for a in stored["criteria_answers"] if a["answer"] == "yes"] == ["c2"]
    assert stored["reasons"] == ["SOC (+25): 'SOC'"]
    monkeypatch.setattr(config, "SETTINGS", criteria_settings([{**q, "points": q["points"] + 1} for q in questions]))
    rescore()
    conn = storage.connect()
    assert json.loads(conn.execute("SELECT reasons FROM offers").fetchone()[0]) == ["SOC (+26): 'SOC'"]
    conn.close()
    reordered = criteria_settings([questions[1], questions[0], questions[2]])
    assert reordered.questions_id != criteria_settings(questions).questions_id
    monkeypatch.setattr(config, "SETTINGS", reordered)
    assert rescore().offers_not_rescored == 1                                    # not read as c1 = SOC


def test_answers_without_a_recorded_model_can_be_asked_again(criteria):
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.rescore import rescore, to_ask
    save_results({"offers": score_offers({"offers": [{**rss_offer("https://x.example/1", "SOC Analyst"),
                                                     "domain": "Technology/IT"}]})["offers"]})
    assert to_ask() == (0, 0) and to_ask(unrecorded=True) == (1, 0)        # the fake model is not recorded
    calls = len(criteria.prompts)
    assert rescore(ask_missing=True, unrecorded=True).offers_asked == 1 and len(criteria.prompts) == calls + 1


def test_rescore_dry_run_writes_nothing(criteria, monkeypatch):
    from helpers import criteria_settings
    from job_watch import config
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.rescore import rescore
    save_results({"offers": score_offers({"offers": [{**rss_offer("https://x.example/1", "SOC Analyst"),
                                                     "domain": "Technology/IT"}]})["offers"]})
    monkeypatch.setattr(config, "SETTINGS", criteria_settings(CRITERIA, kept_domains=["Other"]))
    assert len(rescore(write=False).offer_changes) == 1                          # domain no longer kept
    conn = storage.connect()
    assert conn.execute("SELECT status FROM offers").fetchone() == ("new",)
    conn.close()


def test_new_columns_are_added_to_an_existing_table():
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("CREATE TABLE offers (company TEXT NOT NULL, key TEXT NOT NULL, link TEXT, title TEXT NOT NULL, "
                 "location TEXT, description TEXT, source TEXT, published TEXT, fetched TEXT, score INTEGER, "
                 "reasons TEXT, status TEXT, PRIMARY KEY (company, key))")
    conn.execute("INSERT INTO offers (company, key, title, source, published, status) "
                 "VALUES ('Bank', 'url:x', 'Dev', 'swissdevjobs', '2026-11-20', 'new')")
    conn.commit()
    conn.close()
    conn = storage.connect()
    columns = {row[1] for row in conn.execute("PRAGMA table_info(offers)")}
    assert set(storage.FACT_COLUMNS) <= columns
    assert conn.execute("SELECT title, published FROM offers").fetchall() == [("Dev", "2026-11-20")]
    conn.close()


def test_one_progress_line_per_offer_asked(criteria, capsys):
    from job_watch.offers.nodes import score_offers
    offers = [{**rss_offer(f"https://rss.example/{n}", title), "domain": "Technology/IT"}
              for n, title in enumerate(["SOC Analyst", "Developer"])]
    score_offers({"offers": offers})
    out = capsys.readouterr().out
    assert "criteria 1/2: 'SOC Analyst' every model failed" not in out          # the fake model answers
    assert "criteria 1/2: 'SOC Analyst'" in out and "criteria 2/2: 'Developer'" in out and " s\n" in out


LOCAL = "ollama:gemma4:12b"


@pytest.fixture
def no_gemini(criteria, monkeypatch):
    """Gemini cannot answer; the fake model of the criteria stands for the local one, called only when a
    local model may decide, as in the real chain."""
    from job_watch import llm
    from job_watch.offers import ask_criteria
    llm.gemini_off("key")

    def models(schema, chain):
        class Model:
            def invoke(self, messages):
                if not any(provider == "ollama" for provider, _ in chain):
                    raise llm.ModelSkipped("no Gemini")
                with llm._calls_lock:
                    llm._calls[LOCAL] += 1
                return criteria.invoke(messages)
        return Model()
    monkeypatch.setattr(ask_criteria, "structured_llm", models)
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    return criteria


def test_without_gemini_no_offer_is_judged_and_all_stay_new(no_gemini, capsys):
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.scoring import screen_listed
    offers = [{**rss_offer(f"https://rss.example/{n}", title), "domain": "Technology/IT"}
              for n, title in enumerate(["SOC Analyst", "Developer"])]
    result = score_offers({"offers": offers})
    assert result["offers"] == [] and result["stopped"] == "Gemini key refused" and no_gemini.prompts == []
    assert "score_offers: 2 new offers: 0 asked, 0 kept, 0 rejected, 2 deferred" in capsys.readouterr().out
    save_results(result)
    assert storage.known_offers() == set()
    first = listed("a", "SOC Analyst")
    first.domain = "Technology/IT"
    assert not screen_listed(first, "Bank")


def test_without_gemini_the_triage_waits(criteria, monkeypatch):
    from job_watch import llm
    from job_watch.offers import nodes, triage
    llm.gemini_off("key")
    monkeypatch.setattr(config.SETTINGS.rss_feeds[0], "triage", True)
    monkeypatch.setattr(triage, "structured_llm", lambda schema, models: pytest.fail("a local model was asked")
                        if models[0][0] == "ollama" else llm.RunnableLambda(lambda value: 1 / 0))
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    offer = {**rss_offer("https://rss.example/1"), "source": config.SETTINGS.rss_feeds[0].name}
    result = nodes.triage_rss({"offers": [offer]})
    assert result == {"offers": [], "stopped": "Gemini key refused"}             # not stored: still new


def test_what_the_local_model_sets_aside_stays_new_and_what_it_keeps_is_marked(no_gemini, capsys):
    from job_watch.offers.listed import connect as connect_listed
    connect_listed().close()                                   # tables created, as fetch_career_sites does
    from job_watch import llm
    from job_watch.offers.display import print_offer
    from job_watch.offers.nodes import save_results, score_offers
    from job_watch.offers.listed import known_keys
    from job_watch.offers.provisional import local_model
    from job_watch.offers.scoring import screen_listed
    llm.allow_local()
    career = [{**rss_offer("https://bank.example/k", "SOC Analyst"), "key": "k", "source": "career_site",
               "domain": "Technology/IT", **asked([("c1", "yes", "SOC Analyst")], full_ad=True).model_dump(),
               "criteria_model": LOCAL}]                                         # rejected on its page
    offers = career + [{**rss_offer(f"https://rss.example/{n}", title), "domain": domain, "domain_model": model}
                       for n, (title, domain, model) in enumerate([
                           ("SOC Engineer", "Technology/IT", "gemini:a"), ("Senior Engineer", "Technology/IT", "gemini:a"),
                           ("Cook", "HR, legal & administration", LOCAL), ("Clerk", "HR, legal & administration", "gemini:a")])]
    read = collection("Bank", [listed("k", "SOC Analyst"), listed("z", "Other")])
    result = score_offers({"offers": offers, "collections": [read]})
    assert [(o["title"], o["status"]) for o in result["offers"]] == [("SOC Engineer", "new"), ("Clerk", "rejected")]
    save_results(result)                                                         # Clerk: Gemini decided, final
    assert len(storage.known_offers()) == 2
    conn = storage.connect()
    assert known_keys(conn, "Bank") == {"z"}                                     # k: not recorded as seen
    conn.close()
    kept = storage.kept_offers()[0]
    assert local_model(kept) == "gemma4:12b"
    capsys.readouterr()
    print_offer(kept)
    assert "[local: gemma4:12b, Gemini judges it again later]" in capsys.readouterr().out
    cook = listed("c", "Cook")
    cook.domain, cook.domain_model = "HR, legal & administration", LOCAL
    assert not screen_listed(cook, "Bank")
    cook.domain_model = "gemini:a"
    assert screen_listed(cook, "Bank") and cook.rejected_by


def local_offer(key, title, **more):
    return {**rss_offer(f"https://rss.example/{key}", title), "domain": "Technology/IT", "domain_model": LOCAL,
            **asked([("c2", "yes", "SOC")]).model_dump(), "criteria_model": LOCAL, **more}


def test_gemini_judges_again_what_a_local_model_kept(criteria, monkeypatch):
    from job_watch import llm
    from job_watch.offers import nodes, provisional
    from job_watch.offers.triage import Triage
    storage.save_offers([local_offer("a", "SOC Analyst"), local_offer("b", "Senior SOC Analyst"),
                         local_offer("c", "SOC Cook"), local_offer("d", "SOC Clerk"), local_offer("x", "SOC Closed"),
                         rss_offer("https://rss.example/g", "Judged by Gemini")])
    domains = {"SOC Cook": "Healthcare & humanitarian", "SOC Clerk": None}
    models_asked = []

    def triage(offers, models=None, log=None):
        models_asked.append(models)
        return [Triage(domain=domains.get(o.title, "Technology/IT"), answered=o.title != "SOC Clerk",
                       model="gemini:a") for o in offers]
    monkeypatch.setattr(provisional, "triage_offers", triage)
    closed = {("Bank", "url:https://rss.example/x")}
    monkeypatch.setattr("job_watch.matching.links.inactive_offers", lambda: closed)
    nodes.redo_local({"offers": []})
    assert all(provider == "gemini" for models in models_asked for provider, _ in models)
    stored = {o["title"]: o for o in (storage.offer_by_key("Bank", f"url:https://rss.example/{k}") for k in "abcdx")}
    assert {t: (o["status"], provisional.local_model(o)) for t, o in stored.items()} == {
        "SOC Analyst": ("new", ""), "Senior SOC Analyst": ("rejected", ""), "SOC Cook": ("rejected", ""),
        "SOC Clerk": ("new", "gemma4:12b"), "SOC Closed": ("new", "gemma4:12b")}    # no answer; closed: left
    assert [o["title"] for o in provisional.to_redo(closed)] == ["SOC Clerk"]
    llm.gemini_off("key")
    assert nodes.redo_local({"offers": []}) == {}                                # not without Gemini


def test_an_older_listed_offer_set_aside_by_a_local_model_is_judged_again(criteria):
    from job_watch.list_agent.collect import keep
    from job_watch.offers.listed import connect as connect_listed, known_keys, save_listed_offers
    old, final = listed("a", "Senior A"), listed("b", "Senior B")
    for offer, model in ((old, LOCAL), (final, "gemini:a")):
        offer.asked = asked([("c1", "yes", "Senior")])
        offer.asked.criteria_model, offer.rejected_by = model, ["rejected: senior"]
    conn = connect_listed()
    save_listed_offers(conn, "Bank", [old, final], "2026-11-01", keep=keep)
    assert known_keys(conn, "Bank") == {"b"}
    old.asked.criteria_model = "gemini:a"
    assert save_listed_offers(conn, "Bank", [old], "2026-12-01", keep=keep) == ["a"]      # replaced
    assert known_keys(conn, "Bank") == {"a", "b"}
    conn.close()


def test_a_list_read_by_the_local_model_is_replaced_when_gemini_reads_it(criteria):
    from job_watch.offers.listed import connect as connect_listed
    connect_listed().close()                                   # tables created, as fetch_career_sites does
    from job_watch.offers.nodes import save_results
    from job_watch.offers.provisional import local_model
    offer = {**rss_offer(""), "key": "a", "source": "career_site", "domain": "Technology/IT", "read_model": LOCAL}
    local = collection("Bank", [listed("a", "Security Engineer")]).model_copy(update={"read_model": LOCAL})
    save_results({"offers": [offer], "collections": [local]})
    assert local_model(storage.kept_offers()[0]) == "gemma4:12b" and storage.kept_offers()[0]["location"] == "unknown"
    conn = storage.connect()
    assert conn.execute("SELECT complete, why_not FROM list_readings").fetchone() == (0, "read by the local model gemma4:12b")
    conn.close()
    gemini = collection("Bank", [listed("a", "Security Engineer", "https://bank.example/a")])
    gemini.seen = "2026-12-05"
    save_results({"offers": [], "collections": [gemini]})
    kept = storage.kept_offers()[0]
    assert (kept["location"], kept["link"], local_model(kept)) == ("Geneva", "https://bank.example/a", "")


def test_listed_offers_kept_again_later_get_their_page_opened_and_stored(criteria, monkeypatch):
    """--open-details: known listed offers kept by a rescore, never opened, are detailed and stored."""
    from job_watch.list_agent.collect import keep
    from job_watch.offers.listed import connect as connect_listed, save_listed_offers
    config.REGISTRY_PATH.write_text(json.dumps({"Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"},
                                                "Gone": {"status": "blocked", "jobs_url": "https://gone.example"}}))
    with_page = listed("a", "SOC Analyst", "https://bank.example/a")
    no_link = listed("b", "SOC Engineer")
    elsewhere = listed("c", "SOC Lead", "https://gone.example/c")
    stored = listed("d", "Developer", "https://bank.example/d")
    for offer in (with_page, no_link, elsewhere, stored):
        offer.domain, offer.asked = "Technology/IT", asked([("c2", "yes", "SOC")])
    conn = connect_listed()
    save_listed_offers(conn, "Bank", [with_page, no_link, stored], "2026-11-01", keep=keep)
    save_listed_offers(conn, "Gone", [elsewhere], "2026-11-01", keep=keep)
    conn.close()
    storage.save_offers([{**rss_offer("https://bank.example/d", "Developer"), "key": "d", "source": "career_site"}])

    assert career_sites.open_missing_details(write=False).model_dump() == {
        "companies": 1, "pages_to_open": 1, "skipped": {"no_link": 1}, "not_in_registry": ["Gone"],
        "stored": 0, "deferred": 0}
    opened = []

    def fake_details(collection, log=None):
        opened.extend(o.key for o in collection.offers)
        return details("Bank", [DetailAnswers(key="a", asked=asked([("c2", "yes", "SOC")], full_ad=True))],
                       {"a": "SOC Analyst\nPosted 2 Days Ago"})
    monkeypatch.setattr(career_sites, "collect_details", fake_details)
    report = career_sites.open_missing_details()
    assert opened == ["a", "b"] and report.stored == 2
    conn = storage.connect()
    rows = conn.execute("SELECT key, full_ad, score, published != '' FROM offers WHERE company = 'Bank' ORDER BY key").fetchall()
    conn.close()
    assert rows == [("a", 1, 30, 1), ("b", 0, 30, 0), ("d", None, 30, 0)]      # b: listing answers, no page
    assert career_sites.open_missing_details(write=False).pages_to_open == 0     # nothing left to open


def test_the_salary_line_of_the_feed_is_not_part_of_the_description():
    """The feed starts every description with its own salary estimate: never the employer's salary."""
    from job_watch.offers.nodes import without_board_salary
    feed = "Salary: CHF 135'000 - 150'000 per year\nRequirements:\nPython"
    assert without_board_salary(feed) == "Requirements:\nPython"
    employer = "About us\nSalary: CHF 120'000 per year\nPython"            # written in the ad itself
    assert without_board_salary(employer) == employer
    assert without_board_salary("") == ""


# ---------- terminal app options: progress of each step, stop after the current company ----------

def _two_companies(monkeypatch):
    from types import SimpleNamespace
    config.REGISTRY_PATH.write_text(json.dumps({"Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"},
                                                "Watch": {"status": "ok", "jobs_url": "https://watch.example/jobs"}}))
    collected = []

    def collect_company(company, url, conn, log):
        collected.append(company)
        if company == "Watch":
            raise RuntimeError("no job list")
        listed = [SimpleNamespace(key="a", rejected_by=["rejected: domain not kept | 'HR'"]),    # filtered out
                  SimpleNamespace(key="b", rejected_by=[]), SimpleNamespace(key="c", rejected_by=[])]   # c: known
        return SimpleNamespace(offers=listed, new_keys=["a", "b"], new_kept=[listed[1]], stop="finish",
                               failed_chunks=0, deferred=[], stated_total=None, read_model="")
    monkeypatch.setattr(career_sites, "collect_company", collect_company)
    monkeypatch.setattr(career_sites, "collect_details", lambda c, log: SimpleNamespace(details=[], deferred=[]))
    monkeypatch.setattr(career_sites, "to_offers", lambda collection, details, fetched: [{"key": "b"}])
    return collected


def test_each_company_reports_its_steps_to_the_app(monkeypatch, capsys):
    _two_companies(monkeypatch)
    events = []
    career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"],
                                     "on_step": lambda *event: events.append(event)})
    assert events == [("site:Bank", "Bank", "running", "reading the job list...", None),
                      ("site:Bank", "Bank", "running", "3 listed, 1 new kept: opening their pages...", None),
                      ("site:Bank", "Bank", "done", "3 listed, 2 new, 1 kept, 0 detailed",
                       {"listed": 3, "known": 1, "filtered": {"domain": 1, "criteria": 0}, "deferred": 0,
                        "to_store": 1}),                                   # listed = known + filtered + to_store
                      ("site:Watch", "Watch", "running", "reading the job list...", None),
                      ("site:Watch", "Watch", "failed", "RuntimeError: no job list", None)]


def test_stop_skips_the_companies_left_and_keeps_what_was_collected(monkeypatch, capsys):
    collected = _two_companies(monkeypatch)
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"],
                                              "stop": lambda: bool(collected)})
    assert collected == ["Bank"] and len(result["collections"]) == 1                # saved by save_results
    assert "  stopped: 1 companies left for the next run" in capsys.readouterr().out


def test_stop_now_drops_the_company_in_progress_and_keeps_the_one_finished(monkeypatch, capsys):
    """Stopped now (the app's second s, Ctrl+C): the company in progress gives nothing (read again on the
    next run), even when the stop shows as an error of its browser; the companies finished are kept."""
    import threading
    from job_watch import stopping
    collected, events = _two_companies(monkeypatch), []
    now = threading.Event()
    finished = career_sites.collect_company

    def collect_company(company, url, conn, log):
        if company == "Watch":
            now.set()
            raise RuntimeError("Target page, context or browser has been closed")      # Ctrl+C reached Chromium
        return finished(company, url, conn, log)
    monkeypatch.setattr(career_sites, "collect_company", collect_company)
    with stopping.watch(now):
        result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"],
                                                  "on_step": lambda *event: events.append(event)})
    assert collected == ["Bank"] and len(result["collections"]) == 1 and result["offers"] == [{"key": "b"}]
    assert events[-1] == ("site:Watch", "Watch", "stopped", "stopped now: read again on the next run", None)
    assert "Watch: stopped now, nothing of it kept (read again on the next run)" in capsys.readouterr().out
    monkeypatch.setattr(career_sites, "collect_company",
                        lambda *a, **k: (_ for _ in ()).throw(stopping.Cancelled()))    # stopped at a safe point
    with stopping.watch(threading.Event()):
        result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"],
                                                  "on_step": lambda *event: events.append(event)})
    assert result["collections"] == [] and events[-1][2] == "stopped"
    assert "1 companies left for the next run" in capsys.readouterr().out


def test_stop_now_leaves_the_new_rss_offers_not_scored_for_the_next_run(criteria, capsys):
    import threading
    from job_watch import stopping
    from job_watch.offers.nodes import score_offers
    fresh = [{**rss_offer(f"https://rss.example/{n}", f"Pentester {n}"), "domain": "Technology/IT"} for n in (1, 2)]
    now = threading.Event()
    calls = len(criteria.prompts)
    with stopping.watch(now):
        now.set()
        scored = score_offers({"offers": fresh})["offers"]
    assert scored == [] and len(criteria.prompts) == calls                     # not asked, not stored
    assert "0 asked, 0 kept, 0 rejected, 2 deferred to the next run" in capsys.readouterr().out


def test_without_the_app_options_nothing_changes(monkeypatch, capsys):
    _two_companies(monkeypatch)
    career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    out = capsys.readouterr().out
    assert "[1/2] Bank" in out and "[2/2] Watch" in out and "stopped" not in out


def test_only_new_offers_get_a_verdict_the_known_ones_pass_as_they_are(criteria, capsys):
    """An offer already stored is never asked, scored or stored again (no quota spent on it)."""
    from job_watch.offers.nodes import save_results, score_offers
    known = {**rss_offer("https://rss.example/old", "SOC Analyst"), "domain": "Technology/IT"}
    save_results({"offers": score_offers({"offers": [known]})["offers"]})
    asked_before = len(criteria.prompts)
    fresh = {**rss_offer("https://rss.example/new", "Pentester"), "domain": "Technology/IT"}
    unscored = {k: v for k, v in known.items() if k not in ("score", "reasons", "status")}
    scored = score_offers({"offers": [unscored, fresh]})["offers"]
    assert len(criteria.prompts) == asked_before + 1                           # the new offer only
    assert scored[0] == unscored                                               # passed on as it is
    assert "status" in scored[1]
    assert "score_offers: 1 new offers: 1 asked, " in capsys.readouterr().out


def test_score_one_offer_not_scored_then_it_is_already_scored(criteria):
    """The Score action of the app: the criteria of one offer without answers to the current questions."""
    from job_watch.offers.rescore import score_one
    storage.save_offers([{**rss_offer("https://rss.example/soc", "SOC Analyst"), "domain": "Technology/IT"}])
    offer = storage.kept_offers()[0]
    assert offer.get("criteria_answers") is None
    lines = []
    assert score_one(offer["id"], log=lines.append) == "" and len(criteria.prompts) == 1
    stored = storage.offer_by_id(offer["id"])
    assert stored["criteria_questions"] == config.SETTINGS.questions_id and stored["criteria_answers"]
    assert any("SOC" in reason for reason in stored["reasons"]) and lines                     # its verdict stored
    assert score_one(offer["id"]) == "already scored" and len(criteria.prompts) == 1          # no second call
    assert score_one(999) == "this offer is no longer stored"


def test_an_offer_stored_without_domain_is_kept_not_rejected_for_an_empty_domain(criteria):
    """A feed without triage, or a triage without valid answer, gives no domain: the database stores it
    as "", which was read as a domain not kept ("rejected: domain not kept | ''")."""
    from job_watch.offers.scoring import domain_kept, domain_rejection, offer_verdict
    assert domain_kept(None) and domain_kept("") and domain_rejection("") is None
    assert not domain_kept("HR, legal & administration")
    storage.save_offers([rss_offer("https://rss.example/no-domain", "SOC Analyst")])      # no domain given
    stored = storage.kept_offers()[0]
    assert stored["domain"] == ""
    assert offer_verdict(stored) is None                                                  # not scored: not rejected


# ---------- only the local model left during a collection ----------

@pytest.fixture
def three_sites(monkeypatch):
    """Three companies; Gemini is lost while the first one is read."""
    from types import SimpleNamespace
    from job_watch import llm
    from job_watch.offers import career_sites
    config.REGISTRY_PATH.write_text(json.dumps({name: {"status": "ok", "jobs_url": f"https://{name.lower()}.example"}
                                                for name in ("Bank", "Watch", "Lab")}))
    read = []

    def collect_company(company, url, conn, log):
        read.append(company)
        llm.gemini_off("key")
        return collection(company, [])
    monkeypatch.setattr(career_sites, "collect_company", collect_company)
    monkeypatch.setattr(career_sites, "collect_details",
                        lambda c, log: SimpleNamespace(details=[], deferred=[], skipped=[], refused_pages=[], texts={}))
    return read


def test_a_collection_stops_after_the_current_company_without_gemini(three_sites, capsys):
    from job_watch.offers import career_sites, nodes
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    assert three_sites == ["Bank"] and len(result["collections"]) == 1           # what was read is saved
    assert (result["stopped"], result["companies_left"]) == ("Gemini key refused", ["Watch", "Lab"])
    assert "stopped, only the local model is left (Gemini key refused): 2 companies left" in capsys.readouterr().out
    assert nodes.fetch_missing_ads({"offers": []}) == {}                          # its criteria need an LLM too
    assert "fetch_missing_ads: skipped" in capsys.readouterr().out


def test_a_collection_goes_on_with_the_local_model_when_allowed_and_measured(three_sites, monkeypatch):
    from job_watch import llm
    from job_watch.offers import career_sites
    llm.allow_local()
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    assert three_sites == ["Bank", "Watch", "Lab"] and (result["stopped"], result["companies_left"]) == ("", [])
    three_sites.clear()
    monkeypatch.setattr(config, "MEASURED_LOCAL_MODELS", ())
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    assert three_sites == [] and "local model not measured" in result["stopped"]


def test_the_command_says_why_it_stopped_and_how_to_go_on(three_sites, capsys):
    from job_watch.cli import collect
    collect.main(["--sources", "career_sites"])
    out = capsys.readouterr().out
    assert "\nLLM calls: " in out and "Stopped: Gemini key refused." in out and "--continue-local" in out
    three_sites.clear()
    collect.main(["--sources", "career_sites", "--continue-local"])
    assert three_sites == ["Bank", "Watch", "Lab"] and "Stopped" not in capsys.readouterr().out


def test_the_command_goes_on_with_the_local_model_when_the_settings_say_so(three_sites, monkeypatch, capsys):
    from job_watch.cli import collect
    monkeypatch.setattr(config, "CONTINUE_LOCAL", True)            # settings.toml: [collect] continue_local = true
    collect.main(["--sources", "career_sites"])
    assert three_sites == ["Bank", "Watch", "Lab"] and "Stopped" not in capsys.readouterr().out


# ---------- Gemini overloaded for a long time ----------

def _companies_overloaded(monkeypatch, overloaded: set[str], names=("A", "B", "C", "D", "E")):
    from job_watch import llm
    from types import SimpleNamespace
    registry = {name: {"status": "ok", "jobs_url": f"https://{name.lower()}.example/jobs"} for name in names}
    config.REGISTRY_PATH.write_text(json.dumps(registry))
    read = []

    def read_company(state, key, company, url, conn, fetched):
        read.append(company)
        if company in overloaded:
            raise llm.OverloadedTooLong()
        collection = SimpleNamespace(company=company, deferred=[], stop="finish", failed_chunks=0, offers=[],
                                     stated_total=None, read_model="")
        return collection, None, [{"key": company}]
    monkeypatch.setattr(career_sites, "read_company", read_company)
    return read


def test_a_company_overloaded_for_10_minutes_is_left_for_the_next_run(monkeypatch, capsys):
    read = _companies_overloaded(monkeypatch, {"B", "C", "E"})
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    assert read == ["A", "B", "C", "D", "E"]                                 # D answered: the row starts again
    assert [c.company for c in result["collections"]] == ["A", "D"]          # B, C, E: not read, not recorded
    assert result["companies_left"] == ["B", "C", "E"] and result["stopped"] == ""
    assert "  B: Gemini overloaded for 10 min, left for the next run" in capsys.readouterr().out


def test_three_companies_overloaded_in_a_row_stop_the_collection(monkeypatch, capsys):
    from job_watch import llm
    read = _companies_overloaded(monkeypatch, {"B", "C", "D"})
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"]})
    assert read == ["A", "B", "C", "D"] and result["companies_left"] == ["B", "C", "D", "E"]
    assert result["stopped"] == llm.OVERLOADED_TOO_LONG
    assert llm.special_stop(result["stopped"]) == "Stopped: Gemini overloaded for a long time, run again later."


# ---------- a company list that fails because of the site ----------

SESSION_ERROR = "session error: start URL not allowed"


def _sites(monkeypatch, outcomes: dict, urls: dict | None = None):
    """Companies A and B; outcomes: company -> list of outcomes of the readings (the last repeats): a stop, a
    (stop, offers found), or an error to raise."""
    from types import SimpleNamespace
    urls = urls or {"A": "https://a.example/jobs", "B": "https://b.example/jobs"}
    config.REGISTRY_PATH.write_text(json.dumps({name: {"status": "ok", "jobs_url": url} for name, url in urls.items()}))
    read = []

    def read_company(state, key, company, url, conn, fetched):
        read.append(company)
        found = outcomes.get(company, ["finish: last_page_reached"])
        outcome = found.pop(0) if len(found) > 1 else found[0]
        if isinstance(outcome, BaseException):
            raise outcome
        stop, found = outcome if isinstance(outcome, tuple) else (outcome, 0)
        return SimpleNamespace(company=company, deferred=[], stop=stop, failed_chunks=0, offers=[object()] * found,
                               stated_total=None, read_model=""), None, []
    monkeypatch.setattr(career_sites, "read_company", read_company)
    return read


def collect(**state):
    return career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"], **state})


def to_read() -> list[str]:
    from job_watch.registry.store import load_registry
    return [name for name, _ in career_sites.companies_to_read(load_registry())[0]]


def test_a_failure_of_the_site_counts_as_an_attempt_skipped_for_reread_hours(monkeypatch):
    read = _sites(monkeypatch, {"A": [SESSION_ERROR]})
    collect()
    assert read == ["A", "B"] and to_read() == ["B"]                     # B: no complete reading recorded here
    from job_watch.offers.listed import connect as connect_listed, site_failures
    conn = connect_listed()
    assert site_failures(conn)["A"][2:] == (1, SESSION_ERROR) and "B" not in site_failures(conn)
    conn.close()
    read.clear()
    collect()
    assert read == ["B"]
    collect(read_all=True)                                                   # [R]: every list
    assert read == ["B", "A", "B"]


def test_three_failures_in_a_row_set_the_company_aside_until_r(monkeypatch, capsys):
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)                    # every list read each time
    read = _sites(monkeypatch, {"A": [RuntimeError("Page.goto: Timeout 30000ms exceeded")]})
    for _ in range(3):
        collect()
    out = capsys.readouterr().out
    assert out.count("A: failed 3 times in a row, set aside; fix its URL or re-read with [R]") == 1
    events = []
    read.clear()
    collect(on_step=lambda *event: events.append(event))
    assert read == ["B"] and ("site:A", "A", "stopped", "to check (3 failures in a row): RuntimeError: Page.goto: "
                              "Timeout 30000ms exceeded", None) in events
    assert "1 set aside (to check)" in capsys.readouterr().out
    from job_watch.registry.store import load_registry
    assert career_sites.companies_to_check(load_registry()) == {"A": "RuntimeError: Page.goto: Timeout 30000ms exceeded"}
    read.clear()
    _sites(monkeypatch, {})                                                  # the site works again
    collect(read_all=True)                                                   # [R]: read, the count from zero
    assert career_sites.companies_to_check(load_registry()) == {} and "A" in to_read()


def test_a_successful_reading_or_another_url_starts_the_count_again(monkeypatch):
    from job_watch.offers.listed import connect as connect_listed, site_failures
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)
    _sites(monkeypatch, {"A": ["error", "error", "finish: last_page_reached", "error"]})
    for _ in range(4):
        collect()
    conn = connect_listed()
    assert site_failures(conn)["A"].failures == 1                             # error, error, success, error
    conn.close()
    _sites(monkeypatch, {"A": ["error"]})
    collect(), collect()
    _sites(monkeypatch, {"A": ["error"]}, {"A": "https://a.example/careers", "B": "https://b.example/jobs"})
    assert "A" in to_read()                                                  # a new URL (an import): from zero
    collect()
    conn = connect_listed()
    assert site_failures(conn)["A"][:1] == ("https://a.example/careers",) and site_failures(conn)["A"].failures == 1
    conn.close()


ROBOTS_UNREADABLE = "session error: robots.txt unreadable (HTTP 429, bot protection?): a.example; left for the next run"


@pytest.mark.parametrize("outcome", ["gemini", "overload", "cancelled", "own network", "robots.txt unreadable",
                                     "llm failed"])
def test_gemini_failures_and_stops_of_the_user_do_not_count(monkeypatch, outcome):
    from job_watch import llm, stopping
    from job_watch.offers.listed import connect as connect_listed, site_failures
    if outcome == "gemini":
        llm.gemini_off("billing")                                            # 402: every Gemini model off
        _sites(monkeypatch, {"A": ["error"]})
        monkeypatch.setattr(career_sites, "stop_cause", lambda: "")          # the run goes on (continue_local)
    elif outcome == "robots.txt unreadable":                                 # not the site's rule: next run
        _sites(monkeypatch, {"A": [ROBOTS_UNREADABLE]})
    elif outcome == "llm failed":                                            # no model answered a turn, while
        _sites(monkeypatch, {"A": ["llm_failed"]})                           # a cloud model is still there (Kie)
    else:
        error = {"overload": llm.OverloadedTooLong(), "cancelled": stopping.Cancelled(),
                 "own network": RuntimeError("net::ERR_INTERNET_DISCONNECTED at https://a.example")}[outcome]
        _sites(monkeypatch, {"A": [error]})
    collect()
    conn = connect_listed()
    assert site_failures(conn) == {}
    conn.close()
    assert "A" in to_read()                                                  # left for the next run


ROBOTS_CHALLENGE = "session error: robots.txt unreadable (Cloudflare challenge, HTTP 429): a.example"
START_CHALLENGE = "session error: start page behind a Cloudflare challenge: a.example"


def test_a_cloudflare_challenge_puts_the_company_aside_for_challenge_pause_days_until_r(monkeypatch, capsys):
    from datetime import datetime, timedelta, timezone
    from job_watch.offers.listed import connect as connect_listed, site_failures
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)                    # only the pause skips it
    read = _sites(monkeypatch, {"A": [ROBOTS_CHALLENGE]})
    collect()
    assert "A: behind a Cloudflare challenge, put aside 7 days ([R] reads it)" in capsys.readouterr().out
    assert to_read() == ["B"]
    read.clear()
    collect()
    assert read == ["B"] and "1 behind a Cloudflare challenge (put aside 7 days)" in capsys.readouterr().out
    conn = connect_listed()
    assert site_failures(conn)["A"].failures == 1                             # counted once: not read since
    eight_days_ago = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    conn.execute("UPDATE list_failures SET attempted_at = ? WHERE company = 'A'", (eight_days_ago,))
    conn.commit()
    conn.close()
    assert to_read() == ["A", "B"]                                           # 7 days later: read again
    read.clear()
    collect()
    collect(read_all=True)                                                   # [R]: read at once
    assert read == ["A", "B", "A", "B"]


@pytest.mark.parametrize("challenge", [ROBOTS_CHALLENGE, START_CHALLENGE,
                                       RuntimeError("SessionError: start page behind a Cloudflare challenge")])
def test_three_challenges_in_a_row_set_the_company_aside_to_check_by_hand(monkeypatch, capsys, challenge):
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)
    monkeypatch.setattr(config, "CHALLENGE_PAUSE_DAYS", 0)                  # every run tries it
    _sites(monkeypatch, {"A": [challenge]})
    for _ in range(3):
        collect()
    out = capsys.readouterr().out
    assert out.count("A: behind a Cloudflare challenge 3 times in a row, set aside: protected by Cloudflare, "
                     "check it by hand") == 1
    events = []
    collect(on_step=lambda *event: events.append(event))
    assert ("site:A", "A", "stopped", "to check (3 failures in a row): protected by Cloudflare, check it by hand",
            None) in events
    from job_watch.registry.store import load_registry
    assert career_sites.companies_to_check(load_registry()) == {"A": career_sites.CHALLENGE_NOTE}


def test_a_database_made_before_the_failures_is_read_and_completed(tmp_path):
    from job_watch.offers.listed import connect as connect_listed, failures_read_only, site_failures
    sqlite3.connect(config.DB_PATH).close()                                  # an older database: no table
    assert failures_read_only() == {}
    conn = connect_listed()
    assert site_failures(conn) == {}                                          # table created
    conn.close()


# ---------- Lists read in part (v3.5.8) ----------

def _reading(company: str, stop: str, found: int, hours_ago: float = 1, stated: int | None = None,
             failed_chunks: int = 0, read_model: str = "", deferred: int = 0) -> None:
    from datetime import datetime, timedelta, timezone
    from job_watch.offers.listed import connect as connect_listed, save_reading
    conn = connect_listed()
    read_at = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    save_reading(conn, company, read_at, stop, stated, found, failed_chunks, read_model, deferred)
    conn.commit()
    conn.close()


@pytest.mark.parametrize("stop, found, stated", [("finish: cannot_continue", 25, 69), ("llm_budget", 332, None),
                                                 ("page_budget", 21, None), ("finish: last_page_reached", 21, 30)])
def test_a_list_read_in_part_with_offers_is_skipped_for_reread_hours_and_r_reads_it(monkeypatch, stop, found, stated):
    _sites(monkeypatch, {})
    _reading("A", stop, found, stated=stated)
    assert to_read() == ["B"]
    from job_watch.registry.store import load_registry
    assert [name for name, _ in career_sites.companies_to_read(load_registry(), read_all=True)[0]] == ["A", "B"]
    _reading("A", stop, found, hours_ago=config.COLLECT_SKIP_HOURS + 1, stated=stated)
    _reading("A", "finish: last_page_reached", 3, hours_ago=config.COLLECT_SKIP_HOURS + 2)
    assert to_read() == ["B"]                                                # the last reading counts
    from datetime import datetime, timedelta, timezone
    from job_watch.offers.listed import connect as connect_listed
    since = datetime.now(timezone.utc) - timedelta(hours=config.COLLECT_SKIP_HOURS)
    conn = connect_listed()
    conn.execute("DELETE FROM list_readings WHERE read_at > ?", (since.isoformat(),))
    conn.commit()
    conn.close()
    assert to_read() == ["A", "B"]                                           # older than reread_hours


@pytest.mark.parametrize("reading", [
    {"stop": "error", "found": 12}, {"stop": "no tool call", "found": 12}, {"stop": "finish: cannot_continue", "found": 0},
    {"stop": "llm_budget", "found": 12, "failed_chunks": 1}, {"stop": "llm_budget", "found": 12, "read_model": "ollama:m"},
    {"stop": "finish: cannot_continue", "found": 12, "deferred": 2}])
def test_a_reading_cut_by_gemini_an_unclear_stop_or_without_offers_is_read_again(monkeypatch, reading):
    _sites(monkeypatch, {})
    _reading("A", **reading)
    assert to_read() == ["A", "B"]


def test_a_reading_with_offers_never_counts_as_a_failure_and_starts_the_count_again(monkeypatch):
    from job_watch.offers.listed import connect as connect_listed, site_failures
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)                    # every list read each time
    _sites(monkeypatch, {"A": [SESSION_ERROR, SESSION_ERROR, ("finish: cannot_continue", 25), ("llm_budget", 21)]})
    collect()
    collect()
    conn = connect_listed()
    assert site_failures(conn)["A"].failures == 2
    collect()                                                                # partly read, offers found: reset
    assert site_failures(conn) == {}
    collect()                                                                # stopped by our own budget: still none
    assert site_failures(conn) == {}
    conn.close()


@pytest.mark.parametrize("stop", ["finish: cannot_continue", "llm_budget", "no_new_content"])
def test_a_reading_cut_without_any_offer_counts_as_a_failure_of_the_site(monkeypatch, stop):
    from job_watch.offers.listed import connect as connect_listed, site_failures
    _sites(monkeypatch, {"A": [(stop, 0)], "B": [("finish: no_pagination", 0)]})   # B: an empty list read whole
    collect()
    conn = connect_listed()
    assert {name: (f.failures, f.last_error) for name, f in site_failures(conn).items()} == {
        "A": (1, f"no offer found: the list agent stopped before the end ({stop})")}
    conn.close()


def test_a_reading_cut_while_gemini_is_lost_leaves_the_count_as_it_is(monkeypatch):
    from job_watch import llm
    from job_watch.offers.listed import connect as connect_listed, site_failures
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)
    _sites(monkeypatch, {"A": [SESSION_ERROR, ("llm_budget", 0), ("finish: cannot_continue", 9)]})
    collect()
    llm.gemini_off("daily")
    monkeypatch.setattr(career_sites, "stop_cause", lambda: "")              # the run goes on (continue_local)
    collect()
    collect()
    conn = connect_listed()
    assert site_failures(conn)["A"].failures == 1                            # neither counted nor reset
    conn.close()


def test_the_note_of_a_list_read_in_part_says_when_it_is_read_again(monkeypatch):
    from types import SimpleNamespace
    from job_watch.tui.collect import where_offers_go
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 20)
    reading = dict(stop="finish: cannot_continue", stated_total=69, failed_chunks=0, read_model="", deferred=[])
    note = career_sites.partly_read_note(SimpleNamespace(offers=[object()] * 25, **reading))
    assert note == "partly read (25 of 69), next try after 20 h"
    assert career_sites.partly_read_note(SimpleNamespace(**{**reading, "stated_total": None, "stop": "llm_budget"},
                                                         offers=[object()] * 21)) == \
        "partly read (21 found), next try after 20 h"
    assert career_sites.partly_read_note(SimpleNamespace(**{**reading, "stop": "error"}, offers=[object()] * 25)) == ""
    complete = {**reading, "stop": "finish: last_page_reached", "stated_total": 25}
    assert career_sites.partly_read_note(SimpleNamespace(**complete, offers=[object()] * 25)) == ""
    counts = {"listed": 25, "known": 20, "filtered": {}, "deferred": 0, "to_store": 5, "partly": note}
    assert where_offers_go(counts) == "25 listed, 5 new to score (20 already known); " + note
