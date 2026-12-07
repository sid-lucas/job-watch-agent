"""A collection goes on where it stopped: a company whose list was read completely less than
config.COLLECT_SKIP_HOURS ago is skipped, unless every list is read again (--all). Fake collections only
(no browser, no LLM), temporary database and registry."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from job_watch import config, stopping
from job_watch.cli import collect as cli_collect
from job_watch.list_agent.collect import CompanyCollection, DetailCollection
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers import career_sites, graph, listed
from job_watch.offers.nodes import save_results

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
COMPLETE = "finish: last_page_reached"


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    config.REGISTRY_PATH.write_text(json.dumps({
        "Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs"},
        "Watch": {"status": "ok", "jobs_url": "https://watch.example/jobs"},
        "Lab": {"status": "ok", "jobs_url": "https://lab.example/jobs"}}))


def reading(company, hours_ago, stop=COMPLETE, failed_chunks=0, deferred=0, read_model=""):
    conn = listed.connect()
    read_at = (NOW - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    listed.save_reading(conn, company, read_at, stop, None, 3, failed_chunks, read_model, deferred)
    conn.commit()
    conn.close()


def recent():
    conn = listed.connect()
    try:
        return listed.read_recently(conn, 20, NOW)
    finally:
        conn.close()


def test_only_a_complete_recent_reading_without_offers_left_counts():
    reading("Bank", 2)
    reading("Watch", 21)                                           # too old
    reading("Lab", 1, stop="max_steps")                            # stopped before the end
    assert recent() == {"Bank"}
    for hours, change in ((1.5, {"failed_chunks": 2}), (1.0, {"deferred": 1}), (0.5, {"read_model": "ollama:gemma"})):
        reading("Bank", hours, **change)                           # the last reading counts
        assert recent() == set(), change
        reading("Bank", hours - 0.25)
        assert recent() == {"Bank"}


def test_a_table_of_readings_created_before_gets_its_new_column():
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("""CREATE TABLE list_readings (company TEXT NOT NULL, read_at TEXT NOT NULL, stop TEXT,
                    stated_total INTEGER, found INTEGER, failed_chunks INTEGER, complete INTEGER NOT NULL,
                    why_not TEXT, PRIMARY KEY (company, read_at))""")
    conn.execute("INSERT INTO list_readings VALUES ('Bank', ?, ?, NULL, 3, 0, 1, '')",
                 ((NOW - timedelta(hours=1)).isoformat(timespec="seconds"), COMPLETE))
    conn.commit()
    conn.close()
    assert recent() == {"Bank"}                                    # an old reading: no offer left counted
    reading("Watch", 1)
    assert recent() == {"Bank", "Watch"}


def collection(company, deferred=()):
    offer = CheckedOffer(title="Analyst", location="Geneva", link=f"https://{company.lower()}.example/a",
                         reference="", verified=True, key="a")
    return CompanyCollection(company=company, url=f"https://{company.lower()}.example/jobs", stop=COMPLETE,
                             seen=listed.now_iso(), pages_reached=1, offers=[offer], new_keys=["a"],
                             new_kept=[], failed_chunks=0, model_calls={}, seconds=1, deferred=list(deferred))


def no_details(found, log=None):
    return DetailCollection(company=found.company, details=[], texts={}, refused_pages=[], failed_extractions=[],
                            skipped=[], model_calls={})


def collect(monkeypatch, read_all=False, stop_at=None, deferred=()):
    """One run of the node and its save; stop_at: the company stopped while it is read (Ctrl+C)."""
    read = []

    def fake(company, url, conn, log=None):
        if company == stop_at:
            raise stopping.Cancelled()
        read.append(company)
        return collection(company, deferred if company == "Bank" else ())
    monkeypatch.setattr(career_sites, "collect_company", fake)
    monkeypatch.setattr(career_sites, "collect_details", no_details)
    result = career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"], "read_all": read_all})
    save_results({"offers": result["offers"], "collections": result["collections"]})
    return read, result


def test_a_stopped_collection_goes_on_where_it_stopped(monkeypatch, capsys):
    read, result = collect(monkeypatch, stop_at="Watch")
    assert read == ["Bank"] and result["companies_skipped"] == []
    read, result = collect(monkeypatch)                            # the next run
    assert read == ["Watch", "Lab"] and result["companies_skipped"] == ["Bank"]
    assert "fetch_career_sites: 2 companies, 1 skipped, read less than 20 h ago" in capsys.readouterr().out
    read, _ = collect(monkeypatch)
    assert read == []                                              # every list read: nothing to do
    read, result = collect(monkeypatch, read_all=True)             # --all
    assert read == ["Bank", "Watch", "Lab"] and result["companies_skipped"] == []


def test_the_hours_come_from_the_settings_and_zero_reads_every_list(monkeypatch):
    collect(monkeypatch)
    monkeypatch.setattr(config, "COLLECT_SKIP_HOURS", 0)           # settings.toml: [collect] reread_hours = 0
    read, result = collect(monkeypatch)
    assert read == ["Bank", "Watch", "Lab"] and result["companies_skipped"] == []


def test_a_company_with_offers_left_for_later_is_read_again(monkeypatch):
    collect(monkeypatch, deferred=["a"])
    read, _ = collect(monkeypatch)
    assert read == ["Bank"]


def test_the_progress_counts_only_the_lists_to_read(monkeypatch):
    collect(monkeypatch, stop_at="Lab")
    monkeypatch.setattr(config.SETTINGS, "rss_feeds", [])
    assert graph.planned_steps(["career_sites"]) == 1 + 5          # Lab, then the steps after the sources
    assert graph.planned_steps(["career_sites"], read_all=True) == 3 + 5


def test_the_command_reads_every_list_with_all():
    assert cli_collect.parse_args(["--all"]).read_all is True
    assert cli_collect.parse_args([]).read_all is False
