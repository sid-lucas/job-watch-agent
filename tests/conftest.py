"""Test session setup: the real data/ directory is out of reach of every test.

config.DB_PATH, config.REGISTRY_PATH, config.MATCH_DB_PATH and config.LOG_DIR point to a temporary directory from
the start of the session, config.PROFILE_PATH to the fictitious profile, the personal settings to
user_config.example.toml, before any monkeypatch: restoring a patched value (monkeypatch.undo()) can only lead
back to these temporary paths, never to data/.
"""
import json
import os
import tempfile
from pathlib import Path

import pytest

# The settings of the tests: the example, never the user's own user_config.toml (set before config is read)
os.environ["JOB_WATCH_USER_CONFIG"] = str(Path(__file__).parent.parent / "src" / "job_watch" / "examples"
                                           / "user_config.example.toml")

from job_watch import config, quota, report  # noqa: E402

_SESSION_DIR = Path(tempfile.mkdtemp(prefix="job-watch-tests-"))
_REAL_DATA = config.DATA_DIR
config.DB_PATH = _SESSION_DIR / "offers.db"
config.REGISTRY_PATH = _SESSION_DIR / "career_sites.json"
config.MATCH_DB_PATH = _SESSION_DIR / "personal" / "matching.db"
_FIXTURES = config.EXAMPLES_DIR                                                          # fictitious examples
config.PROFILE_PATH = _FIXTURES / "profile_example.md"
config.TEMPLATES_DIR = _FIXTURES / "templates"                                          # fictitious
config.CV_TEMPLATE_PATH = config.TEMPLATES_DIR / "CV.typ"
config.CATALOG_PATH = _FIXTURES / "catalog_example.md"
config.OLD_CATALOG_PATH = _SESSION_DIR / "personal" / "cv_catalog.md"
config.APPLICATIONS_DIR = _SESSION_DIR / "personal" / "applications"
config.GEMINI_USAGE_PATH = _SESSION_DIR / "gemini_usage.json"                         # Gemini requests today
config.LINK_CHECK_PER_RUN = 0                   # no link of a test offer checked on the network by a collection
config.MISSING_DETAILS_PER_RUN = 0              # no page of a test offer opened by a collection
config.LOG_DIR = _SESSION_DIR / "logs"                                                  # journal of the runs


@pytest.fixture(autouse=True)
def data_stays_out_of_reach():
    yield
    report.close_log()                          # a test that opened the run journal leaves it closed
    quota.forget_current()                      # no Gemini model "used now" left for the next test
    assert Path(config.LOG_DIR).resolve() != (config.BASE_DIR / "logs").resolve(), "a test used the real journal"
    for path in (config.DB_PATH, config.REGISTRY_PATH, config.MATCH_DB_PATH, config.GEMINI_USAGE_PATH, config.PROFILE_PATH,
                 config.CV_TEMPLATE_PATH, config.TEMPLATES_DIR, config.CATALOG_PATH, config.OLD_CATALOG_PATH,
                 config.APPLICATIONS_DIR):
        assert _REAL_DATA not in Path(path).resolve().parents, f"a test left a path in data/: {path}"


@pytest.fixture(autouse=True)
def no_real_llm(request, monkeypatch):
    """Tests never call a real model: building an LLM client fails, unless the test is marked
    allow_llm_client (it only builds a client, never calls it). Cached chains are cleared."""
    from job_watch import llm
    llm.structured_llm.cache_clear()
    llm.tool_llm.cache_clear()
    if request.node.get_closest_marker("allow_llm_client") is None:
        def refuse(provider, model, *args, **kwargs):
            raise RuntimeError(f"a test tried to build a real LLM client ({provider}:{model}): use a fake")
        monkeypatch.setattr(llm, "_client", refuse)
    yield
    llm.structured_llm.cache_clear()
    llm.tool_llm.cache_clear()


# ---------- Terminal app: temporary databases and the offers waiting for Match ----------

@pytest.fixture
def databases(tmp_path, monkeypatch):
    from job_watch.matching import store
    from job_watch.offers import storage
    from tests.tui_helpers import _offer
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    monkeypatch.setattr(config, "MATCH_DB_PATH", tmp_path / "personal" / "matching.db")
    monkeypatch.setattr(config, "MIN_SCORE", 20)
    monkeypatch.setattr(config, "UI_SETTINGS_PATH", tmp_path / "ui_settings.json")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "career_sites.json")
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    monkeypatch.setattr(config, "TUI_PREVIEW_MIN_WIDTH", 10_000)                 # the table alone (see preview tests)
    from job_watch import quota
    quota.forget_current()
    config.REGISTRY_PATH.write_text(json.dumps({                                   # 2 career sites to collect
        "Bank": {"status": "ok", "jobs_url": "https://bank.example/jobs", "aliases": ["Banque de Genève"]},
        "Gone": {"status": "blocked", "jobs_url": "https://gone.example/jobs"},
        "Watch": {"status": "ok", "jobs_url": "https://watch.example/jobs"}}))
    storage.save_offers([_offer("a", "Bank", 50, "2026-11-01T10:00:00"), _offer("b", "Bank", 40, "2026-11-02T10:00:00"),
                         _offer("c", "Watch", 30, "2026-11-28T09:30:00", source="swissdevjobs"),
                         _offer("d", "Bank", 10, "2026-11-03"), _offer("e", "Bank", 90, "2026-11-04", status="rejected")])
    store.save("Bank", "b", {}, "m", "p", 80.0, [])
    store.save("Watch", "c", {}, "m", "p", 60.0, ["German B2: missing"])


@pytest.fixture
def three_waiting(monkeypatch):
    """Match sees the 3 shown offers as waiting (the fake match of the tests does not read their ad text)."""
    from job_watch.offers import storage
    from job_watch.tui import match as tui_match
    monkeypatch.setattr(tui_match, "waiting_offers", lambda: (storage.kept_offers(min_score=config.MIN_SCORE)[:3], 0))
