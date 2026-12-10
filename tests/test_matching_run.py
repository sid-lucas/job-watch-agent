"""The matching run of several offers (job_watch/matching/run.py): job-watch match prints
exactly what it printed before the loop moved to job_watch, and the loop stops between offers."""
import pytest

from job_watch import config, llm
from job_watch.offers import storage
from tests.test_matching_compare import Clients


@pytest.fixture
def two_offers(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "REQUIREMENTS_CHAIN", [("gemini", "g", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", Clients())
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "Dev", "location": "Geneva",
                          "description": "Strong Python skills. German is a plus.", "source": "career_site",
                          "score": 90, "status": "new", "reasons": []},
                         {"company": "Watch", "key": "b", "link": "", "title": "Ops [x]", "location": "Bienne",
                          "description": "", "source": "career_site", "score": 80, "status": "new", "reasons": []}])


def script_output(capsys, argv):
    from job_watch.cli import match as match_offers
    match_offers.main(argv)
    return capsys.readouterr().out


# Output of the former scripts/match_offers.py (its own loop) for each run, in this order
EXPECTED = [
    (['--top', '2', '--requirements-only'], (
        '2 offer(s); requirements: g, qwen3:8b\n'
        '\n'
        '#1  90  Dev @ Bank  [career_site]\n'
        '      focus: no requirements heading, whole ad\n'
        '      trying g...\n'
        '      g done in 0s\n'
        '      1 requirements, 0 dropped |  0s\n'
        "      must skill         Python                                   'Strong Python skills'\n"
        '\n'
        '#2  80  Ops [x] @ Watch  [career_site]\n'
        '      no ad text stored: nothing to extract\n'
    )),
    (['--top', '2'], (
        '2 offer(s); requirements: g, qwen3:8b; profile: qwen3:8b (local only, reasoning on)\n'
        '\n'
        '#1  90  Dev @ Bank  [career_site]\n'
        '      1 requirements, 0 dropped |  stored, checked again\n'
        '      local call (reasoning, 1 requirements) started\n'
        '      local call (reasoning) done | ollama:qwen3:8b\n'
        '      compared with the profile | ollama:qwen3:8b 0s\n'
        '      Check | match 75% | step 1 score 90\n'
        '      must: 1 covered, 0 partial, 0 missing, 0 unknown\n'
        '      nice: 0 covered, 0 partial, 0 missing, 0 unknown\n'
        '      strengths: Python\n'
        '      must gaps: -\n'
        '      nice gaps: -\n'
        '\n'
        '#2  80  Ops [x] @ Watch  [career_site]\n'
        '      no ad text stored: nothing to extract\n'
    )),
    (['--top', '2', '--details'], (
        '2 offer(s); requirements: g, qwen3:8b; profile: qwen3:8b (local only, reasoning on)\n'
        '\n'
        '#1  90  Dev @ Bank  [career_site]\n'
        '      1 requirements, 0 dropped |  stored, checked again\n'
        '      compared with the profile | ollama:qwen3:8b stored, checked again\n'
        '      Check | match 75% | step 1 score 90\n'
        '      must: 1 covered, 0 partial, 0 missing, 0 unknown\n'
        '      nice: 0 covered, 0 partial, 0 missing, 0 unknown\n'
        '      strengths: Python\n'
        '      must gaps: -\n'
        '      nice gaps: -\n'
        "      must covered  [Pro]              Python                                   L18 - Scripts d'automatisation en Python [Pro]\n"
        '           r\n'
        '\n'
        '#2  80  Ops [x] @ Watch  [career_site]\n'
        '      no ad text stored: nothing to extract\n'
    )),
    (['--offer-id', '1', '--refresh'], (
        '1 offer(s); requirements: g, qwen3:8b; profile: qwen3:8b (local only, reasoning on)\n'
        '\n'
        '#1  90  Dev @ Bank  [career_site]\n'
        '      1 requirements, 0 dropped |  stored, checked again\n'
        '      local call (reasoning, 1 requirements) started\n'
        '      local call (reasoning) done | ollama:qwen3:8b\n'
        '      compared with the profile | ollama:qwen3:8b 0s\n'
        '      Check | match 75% | step 1 score 90\n'
        '      must: 1 covered, 0 partial, 0 missing, 0 unknown\n'
        '      nice: 0 covered, 0 partial, 0 missing, 0 unknown\n'
        '      strengths: Python\n'
        '      must gaps: -\n'
        '      nice gaps: -\n'
    )),
]


def test_the_script_prints_exactly_what_it_printed_before(two_offers, capsys):
    for argv, expected in EXPECTED:
        assert script_output(capsys, argv) == expected, argv


def test_callbacks_in_order_and_the_run_stops_between_offers(two_offers):
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers
    offers = storage.kept_offers()
    events = []
    runs = match_offers(offers, read_profile(), on_start=lambda i, o: events.append(("start", i, o["key"])),
                        on_requirements=lambda i, r: events.append(("requirements", i, r.status)),
                        on_done=lambda i, r: events.append(("done", i, r.status)))
    assert events == [("start", 0, "a"), ("requirements", 0, "requirements_only"), ("done", 0, "matched"),
                      ("start", 1, "b"), ("done", 1, "no_text")]
    assert runs[0].matching.score.percent == 75.0
    asked = []
    runs = match_offers(offers, read_profile(), on_done=lambda i, r: asked.append(i), stop=lambda: len(asked) == 1)
    assert len(runs) == 1 and asked == [0]                      # stopped after the current offer


def test_the_offers_waiting_to_be_matched(two_offers, monkeypatch):
    """a: ad text, not matched yet; b: no ad text (can never be matched); then a is matched."""
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers, waiting_offers
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    waiting, without_text = waiting_offers()
    assert [o["key"] for o in waiting] == ["a"] and without_text == 1
    match_offers(waiting, read_profile())
    assert waiting_offers() == ([], 1)
    monkeypatch.setattr(config, "MIN_SCORE", 95)                                # both below the score now
    assert waiting_offers() == ([], 0)


def test_the_stored_matching_of_an_offer_without_any_call(two_offers, monkeypatch):
    from job_watch import llm
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers, stored_matching
    offer = storage.kept_offers()[0]
    assert stored_matching(offer) == (None, "not matched yet")                   # no requirements yet
    match_offers([offer], read_profile())
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("no LLM call"))
    results, why = stored_matching(storage.kept_offers()[0])
    assert why == "" and [(r.label, r.kind, r.verdict) for r in results] == [("Python", "must", "covered")]


def test_job_watch_match_writes_its_run_to_the_journal_without_personal_data(two_offers, capsys, tmp_path,
                                                                             monkeypatch):
    from job_watch import report
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    script_output(capsys, ["--top", "2"])
    report.close_log()
    lines = [line.split(" ", 2)[2] for line in report.log_path().read_text(encoding="utf-8").splitlines()]
    assert lines[0] == ("run: job-watch match --top 2: 2 offers; requirements: g, qwen3:8b; "
                        "comparison: qwen3:8b (local)")
    assert lines[1] == "match: Bank | Dev -> Check 75%, comparison ollama:qwen3:8b, 0s"   # fakes: no requirements model
    assert lines[2:4] == ["match: Watch | Ops [x] -> skipped: no ad text stored",
                          "match: 2 of 2 offers done; matched: Check 1; skipped 1; failed 0"]
    assert lines[4].startswith("LLM calls: ") and len(lines) == 5          # the calls per model (fakes: none counted)
    text = "\n".join(lines)
    assert "L18" not in text and "automatisation" not in text and "local call" not in text   # no profile, no log line


def test_each_offer_of_a_run_in_one_journal_line_with_its_cause():
    from job_watch.matching.compare import Matching, Parts, Score
    from job_watch.matching.requirements import Extraction
    from job_watch.matching.run import OfferRun, end_line, offer_line
    offer = {"company": "Bank", "title": "Dev"}
    extraction = Extraction(requirements=[], dropped=[], model="gemini:g", reused=True)
    failed = OfferRun(offer=offer, status="requirements_failed", requirements_seconds=4.2,
                      extraction=extraction.model_copy(update={"failure": "timeout", "reused": False}))
    compared = OfferRun(offer=offer, status="comparison_failed", extraction=extraction, match_seconds=61,
                        matching=Matching(results=[], failure="too long", model="ollama:q"))
    excluded = OfferRun(offer=offer, status="matched", extraction=extraction, match_seconds=9,
                        matching=Matching(results=[], model="ollama:q", score=Score(
                            percent=58, blocking=[], excluded=["5 years asked, 1 in the profile"], parts=Parts())))
    assert [offer_line(run) for run in (failed, compared, excluded)] == [
        "match: Bank | Dev -> requirements failed (timeout), requirements gemini:g, 4s",
        "match: Bank | Dev -> comparison failed (too long), requirements gemini:g stored, comparison ollama:q, 61s",
        "match: Bank | Dev -> Not eligible 58%, requirements gemini:g stored, comparison ollama:q, 9s"]
    assert "5 years" not in offer_line(excluded)                         # the reason (profile facts) left out
    assert end_line([failed, compared, excluded], 4) == \
        "match: 3 of 4 offers done; matched: Not eligible 1; skipped 0; failed 2"


def test_a_run_that_fails_says_only_the_type_of_an_unexpected_error(tmp_path, monkeypatch):
    from job_watch import report
    from job_watch.matching.run import journal_end
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    report.open_log()
    journal_end([], 2, {}, error=SystemExit("No profile: run job-watch init"))
    journal_end([], 2, {}, error=ValueError("a line of the profile"))
    report.close_log()
    text = report.log_path().read_text(encoding="utf-8")
    assert "match failed: SystemExit: No profile: run job-watch init" in text
    assert "match failed: ValueError\n" in text and "a line of the profile" not in text


def test_a_match_on_requirements_of_an_older_schema_is_to_redo_and_extracted_again(two_offers):
    from job_watch.matching import requirements as req
    from job_watch.matching.profile import read_profile
    from job_watch.matching.run import match_offers, offers_to_redo, redo_checker
    offers = storage.kept_offers()
    match_offers(offers[:1], read_profile())                            # requirements and match stored, current
    stored = storage.offer_by_id(1)
    assert stored["ad_requirements_prompt"] == req.prompt_id() and not redo_checker()(stored)
    storage.save_requirements("Bank", "a", stored["ad_requirements"], "g", "schema 1")    # an older extraction
    old = storage.offer_by_id(1)
    assert redo_checker()(old) and [o["key"] for o in offers_to_redo()] == ["a"]
    runs = match_offers([old], read_profile())                         # the next match run
    assert not runs[0].extraction.reused                               # extracted again (Gemini chain)
    assert storage.offer_by_id(1)["ad_requirements_prompt"] == req.prompt_id() and not offers_to_redo()
