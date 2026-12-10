"""Test session setup: the user's job-watch folder (~/job-watch/) is out of reach of every test.

JOB_WATCH_HOME points to a temporary folder holding the example settings before config is read, so every
path of config (databases, registry, journal, .env) is temporary from the start of the session; the
profile, catalog and templates are the fictitious examples of the package. Restoring a patched value
(monkeypatch.undo()) can only lead back to these temporary paths. Each pytest-xdist worker has its own.
"""
import json
import os
import tempfile
from pathlib import Path

import shutil

import pytest

from job_watch import paths

# The job-watch folder of the tests: temporary, with the example settings (set before config is read)
_SESSION_DIR = Path(tempfile.mkdtemp(prefix="job-watch-tests-"))
_HOME = _SESSION_DIR / "home"
_HOME.mkdir()
for _name in ("settings", "criteria"):
    shutil.copyfile(paths.EXAMPLES_DIR / f"{_name}.example.toml", _HOME / f"{_name}.toml")
os.environ[paths.ENV_HOME] = str(_HOME)
paths.HOME, paths.ENV_FILE = _HOME, _HOME / ".env"
paths.SETTINGS_PATH, paths.CRITERIA_PATH = _HOME / "settings.toml", _HOME / "criteria.toml"
paths.OLD_CONFIG_PATH = _HOME / "user_config.toml"
paths.DATA_DIR, paths.LOG_DIR = _HOME / "data", _HOME / "logs"

from job_watch import config, quota, report  # noqa: E402
from job_watch import checks  # noqa: E402

# Nothing outside Python is checked in the tests (Chromium, Ollama, Typst, keys): every check is ok,
# unless a test replaces checks._probe (tests/test_checks.py)
# (and a fake Gemini key: without one the Gemini models are skipped; no request can be made with it)
os.environ["GEMINI_API_KEY"] = "key-of-the-tests"
os.environ.pop("LLM_ONLY", None)
os.environ.pop("KIE_API_KEY", None)              # Kie (paid relay) off, unless a test sets a fake key
checks._probe = lambda names: {name: checks.Check(name=name, ok=True, detail="test") for name in names}

_CHECKOUT = Path(__file__).resolve().parents[1]
# The user's real files: the default job-watch folder, and the data a checkout may still hold
_REAL_DATA = (paths.DEFAULT_HOME / "data", _CHECKOUT / "data")
_REAL_LOGS = (paths.DEFAULT_HOME / "logs", _CHECKOUT / "logs")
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
config.KIE_USAGE_PATH = _SESSION_DIR / "kie_usage.json"                               # Kie spend today
config.LINK_CHECK_PER_RUN = 0                   # no link of a test offer checked on the network by a collection
config.MISSING_DETAILS_PER_RUN = 0              # no page of a test offer opened by a collection
config.ROBOTS_CACHE_PATH = _SESSION_DIR / "robots_cache.json"                       # robots.txt read
config.LOG_DIR = _SESSION_DIR / "logs"                                                  # journal of the runs


@pytest.fixture(autouse=True)
def data_stays_out_of_reach():
    yield
    report.close_log()                          # a test that opened the run journal leaves it closed
    quota.forget_current()                      # no Gemini model "used now" left for the next test
    assert Path(config.LOG_DIR).resolve() not in [p.resolve() for p in _REAL_LOGS], "a test used the real journal"
    for path in (config.DB_PATH, config.REGISTRY_PATH, config.MATCH_DB_PATH, config.GEMINI_USAGE_PATH, config.PROFILE_PATH,
                 config.CV_TEMPLATE_PATH, config.TEMPLATES_DIR, config.CATALOG_PATH, config.OLD_CATALOG_PATH,
                 config.APPLICATIONS_DIR, config.ROBOTS_CACHE_PATH, config.KIE_USAGE_PATH):
        assert not any(real.resolve() in Path(path).resolve().parents for real in _REAL_DATA), \
            f"a test left a path in the user's data: {path}"


@pytest.fixture(autouse=True)
def no_real_llm(request, monkeypatch):
    """Tests never call a real model: building an LLM client fails, unless the test is marked
    allow_llm_client (it only builds a client, never calls it). Cached chains are cleared."""
    from job_watch import llm
    llm.new_task()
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
    monkeypatch.setattr(config, "DETAIL_PAUSE_SECONDS", 0)                       # link checks: no pause per site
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
