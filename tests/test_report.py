"""Progress lines and the run journal (job_watch/report.py): the terminal output stays exactly as
before the reporter (expected texts taken from the former print code), and the journal gets the
same lines."""
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from job_watch import config, report


def _offer(key, title, score, status, reasons, source="career_site", **more):
    return {"company": "Bank", "key": key, "title": title, "score": score, "status": status, "reasons": reasons,
            "source": source, "location": "Geneva", "link": f"https://bank.ch/{key}", "full_ad": True, **more}


RESULT = {
    "new_offers": [("Bank", k) for k in "abcdef"],
    "offers": [
        _offer("a", "Security Engineer", 60, "new", ["SOC (+25): 'SOC'"]),
        _offer("b", "Cloud Engineer [x]", 30, "new", [], link="", list_url="https://bank.ch/jobs"),
        _offer("c", "Junior Dev", 10, "new", []),
        _offer("f", "IT Support", 25, "new", []),
        _offer("d", "Senior Architect", 0, "rejected", ["rejected: senior | 'Senior Architect'"]),
        _offer("e", "Data Analyst", 0, "rejected", ["rejected: abroad | 'Paris'"], source="swissdevjobs",
               location="unknown"),
    ],
    "collections": [SimpleNamespace(company="Bank", new_keys=["x", "y"], offers=[
        SimpleNamespace(key="x", title="HR Partner", domain="HR, legal & administration",
                        rejected_by=["rejected: domain not kept HR, legal & administration"]),
        SimpleNamespace(key="y", title="Lead Dev", domain="Technology/IT", rejected_by=["rejected: senior | 'Lead'"]),
    ])],
}

# Output of the collection (scripts/collect.py, formerly main.py) for RESULT, printed by the former code (print, before the reporter)
EXPECTED = (
    '\n'
    '6 new offers: 3 above score 20, 1 below, 2 rejected\n'
    '\n'
    '  60  Security Engineer @ Bank  [career_site]\n'
    "      SOC (+25): 'SOC'\n"
    '      Location: Geneva\n'
    '            Offer:  https://bank.ch/a\n'
    '            Search: https://www.google.com/search?q=Bank+Security+Engineer\n'
    '\n'
    '  30  Cloud Engineer [x] @ Bank  [career_site]\n'
    '      Location: Geneva\n'
    '            List:   https://bank.ch/jobs  (no own link for this offer)\n'
    '            Search: https://www.google.com/search?q=Bank+Cloud+Engineer+%5Bx%5D\n'
    '\n'
    '... and 1 more above score 20\n'
    '\n'
    'Rejection reasons: senior (1), abroad (1)\n'
    '\n'
    'Set aside by the triage at Bank (1): title | domain\n'
    '  HR Partner | HR, legal & administration\n'
    '\n'
    'Set aside by a reject criterion at Bank (1): title | reason\n'
    "  Lead Dev | senior | 'Lead'\n"
    '\n'
    'Rejected after the full ad at Bank (1): title | criterion | quote\n'
    "  Senior Architect | senior | 'Senior Architect'\n"
)


@pytest.fixture(autouse=True)
def log_dir(tmp_path, monkeypatch):
    """A journal directory of its own for each test."""
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")


@pytest.fixture
def display(monkeypatch):
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "MAX_DISPLAY", 2)


def journal(path) -> list[str]:
    """Messages of the journal, without the time and the level."""
    return [line.split(" ", 2)[2] for line in path.read_text(encoding="utf-8").splitlines()
            if line[:2].isdigit()]


def test_the_output_of_main_is_unchanged(display, capsys):
    from job_watch.cli import collect as main
    main.show(RESULT)
    main.show_set_aside_at_listing(RESULT)
    main.show_rejected_after_detail(RESULT)
    main.show({"offers": [], "new_offers": []})
    assert capsys.readouterr().out == EXPECTED + "\nNo new offers since last run.\n"


def test_main_writes_the_same_lines_to_the_journal(display, capsys, monkeypatch):
    from job_watch.cli import collect as main
    monkeypatch.setattr(main, "build_graph", lambda: SimpleNamespace(invoke=lambda state: RESULT))
    main.main(["--sources", "rss"])
    out = capsys.readouterr().out
    assert out == EXPECTED + "\nLLM calls: none\ntokens: in 0, out 0\n"
    lines = journal(report.log_path())
    assert lines[0] == "run: job-watch collect --sources rss"                    # journal only, not shown
    assert lines[1:] == [line for line in out.split("\n") if line.strip()]     # blank lines left out


def test_say_without_the_journal_is_a_plain_print(capsys):
    report.say("fetch_rss: skipped")
    report.say("\nNo new offers since last run.")
    assert capsys.readouterr().out == "fetch_rss: skipped\n\nNo new offers since last run.\n"
    assert not config.LOG_DIR.exists() or not report.log_path().exists()


def test_the_journal_is_named_by_date_appended_and_opened_once(capsys):
    path = report.open_log(date(2026, 12, 1))
    assert path == config.LOG_DIR / "2026-12-01.log"
    report.open_log(date(2026, 12, 1))                                       # no second handler
    report.say("  [1/2] Bank: https://bank.ch/jobs")
    report.note("run: python main.py")
    report.close_log()
    report.say("after: not written")
    report.open_log(date(2026, 12, 1))
    report.say("second run")
    assert journal(path) == ["  [1/2] Bank: https://bank.ch/jobs", "run: python main.py", "second run"]
    assert "run: python main.py" not in capsys.readouterr().out


def test_a_failure_keeps_the_short_traceback_on_stderr_and_the_full_one_in_the_journal(capsys):
    path = report.open_log()
    try:
        raise ValueError("no list found")
    except ValueError as error:
        report.failure(f"  [1/2] Bank: FAILED {type(error).__name__}: {error}")
    captured = capsys.readouterr()
    assert captured.out == "  [1/2] Bank: FAILED ValueError: no list found\n"
    assert "Traceback" in captured.err and "ValueError: no list found" in captured.err
    text = path.read_text(encoding="utf-8")
    assert " ERROR   [1/2] Bank: FAILED ValueError: no list found\nTraceback" in text


def test_lines_can_be_sent_elsewhere_then_back_to_the_terminal(capsys):
    seen = []
    with report.echo_to(seen.append):
        report.say("fetch_rss: skipped")
    report.say("back")
    assert seen == ["fetch_rss: skipped"] and capsys.readouterr().out == "back\n"


def test_node_and_llm_lines_are_unchanged_and_in_the_journal(capsys, monkeypatch):
    import json
    from job_watch import llm
    from job_watch.offers import career_sites
    path = report.open_log()
    config.REGISTRY_PATH.write_text(json.dumps({"ICRC": {"status": "blocked", "jobs_url": "https://icrc.example"}}))
    career_sites.fetch_career_sites({"offers": [], "sources": ["career_sites"], "companies": ["ICRC"]})
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)

    def broken():
        raise RuntimeError("overloaded")
    assert llm.call_with_retry(broken, attempts=1) is None
    out = capsys.readouterr().out
    assert out == ("fetch_career_sites: 0 companies\n"
                   "  not collected: ICRC: registry status 'blocked' (only 'ok' is collected)\n"
                   "          LLM error (all models), attempt 1/1: RuntimeError: overloaded\n")
    assert journal(path) == out.splitlines()


def test_unjournaled_lines_are_shown_but_only_notes_are_written(capsys):
    path = report.open_log()
    with report.unjournaled():
        report.say("      local call: L18 - a line of the profile")          # a matching line: shown only
        try:
            raise ValueError("a reason of the comparison")
        except ValueError:
            report.failure("comparison: FAILED")
        report.note("match: Bank | Dev -> Apply 80%")                          # built by the run: written
    report.say("after: written")
    assert journal(path) == ["match: Bank | Dev -> Apply 80%", "after: written"]
    assert "L18" in capsys.readouterr().out


def test_model_status_lines_are_written_during_a_match_but_not_a_free_text_llm_error(capsys, monkeypatch):
    from job_watch import llm
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    path = report.open_log()
    with report.unjournaled():
        llm.status("kie down", cause=llm.cause_text("kie credits"))
        llm.status("kie unavailable", model="gemini-3-flash", why="maintenance")
        llm.status("overload wait", wait="30 s", retry=1)
        llm.status("kie takes over")
        llm.status("billing")
        llm.status("local model", model="ollama:qwen3:8b", why=llm.CAUSES["daily"] + " (2.5-flash)")
        llm.status("local model", model="ollama:qwen3:8b", why="x" * (llm.STATUS_FIELD_MAX + 1))   # not built by code

        def broken():
            raise RuntimeError("Python skills: L18 a line of the profile")
        assert llm.call_with_retry(broken, attempts=1) is None
    written = journal(path)
    assert written == [
        "  Kie: Kie credits used up (code 402), not used for the rest of this run",
        "  Kie gemini-3-flash: Kie unavailable (maintenance), not used for the rest of this run",
        "  Gemini overloaded, waiting 30 s (retry 1)",
        "  Gemini overloaded for a long time: Kie takes over for the rest of this run",
        "  Gemini billing: prepaid credits are used up (HTTP 402); the local model takes over",
        "  Local model ollama:qwen3:8b used instead of Gemini, slower: Gemini daily quota spent (2.5-flash)"]
    shown = capsys.readouterr().out
    assert "LLM error (all models)" in shown and "L18" in shown and "x" * 50 in shown   # shown, never written
    assert set(llm.STATUS_LINES) == {"kie down", "kie unavailable", "overload wait", "kie takes over", "billing",
                                     "local model"}                     # a new type: check its fields first
