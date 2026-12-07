"""Gemini requests counted today per model (job_watch/quota.py), reset at midnight Pacific time."""
import json
from datetime import datetime

import pytest

from job_watch import config, llm, quota

LATE = datetime(2026, 12, 1, 23, 59, tzinfo=quota.PACIFIC)
NEXT_DAY = datetime(2026, 12, 2, 0, 1, tzinfo=quota.PACIFIC)


@pytest.fixture(autouse=True)
def usage_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")


def test_requests_are_counted_per_model_and_reset_at_midnight_pacific():
    for model in ("gemini-3.1-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"):
        quota.record(model, now=LATE)
    assert quota.today(now=LATE) == {"gemini-3.1-flash-lite": 2, "gemini-3.8-flash": 1}
    assert quota.today(now=NEXT_DAY) == {}                                        # a new quota day
    quota.record("gemini-3.8-flash", now=NEXT_DAY)
    assert quota.today(now=NEXT_DAY) == {"gemini-3.8-flash": 1}
    assert json.loads(config.GEMINI_USAGE_PATH.read_text()) == {"day": "2026-12-02",
                                                                "counts": {"gemini-3.8-flash": 1}}


def test_the_quota_day_is_the_pacific_date_whatever_the_local_time():
    zurich = datetime(2026, 12, 2, 8, 30, tzinfo=quota.ZoneInfo("Europe/Zurich"))   # 23:30 the day before in LA
    assert quota.pacific_day(zurich) == "2026-12-01"
    assert quota.hours_to_reset(LATE) == 1 and quota.hours_to_reset(NEXT_DAY) == 24


def test_a_missing_or_broken_file_counts_nothing():
    assert quota.today() == {}
    config.GEMINI_USAGE_PATH.write_text("{broken")
    assert quota.today() == {}
    quota.record("gemini-3.8-flash")                                              # and starts again
    assert quota.today() == {"gemini-3.8-flash": 1}


def test_the_usage_of_a_chain_with_its_daily_limits(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_DAILY_LIMITS", {"gemini-a": 500, "gemini-b": 20})
    quota.record("gemini-b")
    chain = [("gemini", "gemini-a", True), ("gemini", "gemini-off", False), ("ollama", "qwen3:8b", True),
             ("gemini", "gemini-b", True), ("gemini", "gemini-new", True)]
    assert quota.chain_usage(chain) == [("gemini-a", 0, 500), ("gemini-b", 1, 20), ("gemini-new", 0, None)]


def test_only_the_gemini_calls_answered_are_counted():
    gemini, local = llm._CallCounter("gemini:gemini-3.8-flash"), llm._CallCounter("ollama:qwen3:8b")
    gemini.on_llm_end(None)
    for failure in (RuntimeError("503 overloaded"), RuntimeError("402 RESOURCE_EXHAUSTED"), ConnectionError("down")):
        gemini.on_llm_error(failure)
    local.on_llm_end(None)
    assert quota.today() == {"gemini-3.8-flash": 1}


def test_the_model_to_show_used_now_else_the_first_with_quota(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_DAILY_LIMITS", {"gemini-a": 2, "gemini-b": 20})
    chain = [("ollama", "qwen3:8b", True), ("gemini", "gemini-a", True), ("gemini", "gemini-b", True)]
    quota.forget_current()
    assert quota.active_model(chain) == ("gemini-a", 0, 2)
    quota.record("gemini-a")
    quota.record("gemini-a")
    assert quota.active_model(chain) == ("gemini-b", 0, 20)                     # a spent: the next one
    quota.using("gemini-a")
    assert quota.active_model(chain) == ("gemini-a", 2, 2)                      # used now
    quota.forget_current()
    assert quota.active_model([("ollama", "qwen3:8b", True)]) is None
    assert quota.short_name("gemini-3.5-flash-lite") == "3.5-lite" and quota.short_name("gemini-3.8-flash") == "3.8-flash"
