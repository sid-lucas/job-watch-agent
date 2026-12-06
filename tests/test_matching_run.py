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
        '      Check | match 100% | step 1 score 90\n'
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
        '      Check | match 100% | step 1 score 90\n'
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
        '      Check | match 100% | step 1 score 90\n'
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
    assert runs[0].matching.score.percent == 100.0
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
