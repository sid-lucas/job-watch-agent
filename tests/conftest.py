"""Test session setup: the real data/ directory is out of reach of every test.

config.DB_PATH, config.REGISTRY_PATH, config.MATCH_DB_PATH and config.LOG_DIR point to a temporary directory from
the start of the session, config.PROFILE_PATH to the fictitious profile, before any monkeypatch: restoring a patched value (monkeypatch.undo()) can only lead
back to these temporary paths, never to data/.
"""
import tempfile
from pathlib import Path

import pytest

from job_watch import config, quota, report

_SESSION_DIR = Path(tempfile.mkdtemp(prefix="job-watch-tests-"))
_REAL_DATA = config.BASE_DIR / "data"
config.DB_PATH = _SESSION_DIR / "offers.db"
config.REGISTRY_PATH = _SESSION_DIR / "career_sites.json"
config.MATCH_DB_PATH = _SESSION_DIR / "personal" / "matching.db"
config.PROFILE_PATH = config.BASE_DIR / "tests" / "fixtures" / "profile_example.md"     # fictitious
_FIXTURES = config.BASE_DIR / "tests" / "fixtures"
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
