"""What job-watch needs outside Python (checks.py): each check, what each step needs, the command line
(require, doctor) and the app (Home line, keys greyed with the reason). Nothing real is checked here."""
import asyncio

import pytest

from job_watch import checks, config


def fake(failing: dict[str, tuple[str, str]]):
    """A probe: every check ok, except the failing ones (name -> (detail, fix))."""
    def probe(names):
        return {n: checks.Check(name=n.removeprefix("model:"), ok=n not in failing,
                                detail=failing.get(n, ("found", ""))[0], fix=failing.get(n, ("", ""))[1],
                                optional=n == "serper")
                for n in names}
    return probe


@pytest.fixture
def chains(monkeypatch):
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(config, "LETTER_LOCAL_CHAIN", [("ollama", "gemma4:12b", True), ("ollama", "off:1b", False)])


def test_each_step_needs_only_what_it_uses(chains):
    assert checks.needs("collect") == (["chromium"], ["gemini"])
    assert checks.needs("collect", career_sites=False) == ([], ["gemini"])              # RSS only
    assert checks.needs("match") == (["ollama", "model:qwen3:8b"], ["gemini"])
    assert checks.needs("generate", what="cv") == (["ollama", "model:qwen3:8b", "typst"], [])
    assert checks.needs("generate", what="letter", compile_pdf=False) == (["ollama", "model:gemma4:12b"], ["gemini"])
    assert checks.needs("add_company") == (["serper", "chromium"], ["gemini"])


def test_ollama_typst_and_keys_are_read_without_using_them(chains, monkeypatch, tmp_path):
    monkeypatch.setattr(checks, "_installed_models", lambda: ["qwen3:8b", "gemma4:latest"])
    found = checks.probe(["ollama", "model:qwen3:8b", "model:gemma4", "model:mistral:7b"])
    assert found["ollama"].ok and found["model:qwen3:8b"].ok and found["model:gemma4"].ok      # gemma4:latest
    assert found["model:mistral:7b"].fix == "run: ollama pull mistral:7b"
    cloud = checks.probe(["model:gpt-oss:120b-cloud"])["model:gpt-oss:120b-cloud"]
    assert not cloud.ok and "pull" not in cloud.fix and "[local_models]" in cloud.fix

    def down():
        raise ConnectionError("refused")
    monkeypatch.setattr(checks, "_installed_models", down)
    monkeypatch.setattr(checks.shutil, "which", lambda name: f"/usr/bin/{name}")
    found = checks.probe(["ollama", "model:qwen3:8b"])
    assert (found["ollama"].detail, found["ollama"].fix) == ("not running", "run: ollama serve")
    assert not found["model:qwen3:8b"].ok and checks.missing(found) == [found["ollama"]]       # one cause, said once
    assert checks.reason("match", found) == "Ollama: not running. Run: ollama serve"
    assert checks.reason("match", found, short=True) == "Ollama not running, run: ollama serve"

    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    absent = checks.probe(["ollama", "model:qwen3:8b"])["ollama"]
    assert absent.detail == "not installed" and absent.fix.endswith("then run: ollama pull qwen3:8b")
    monkeypatch.setenv("GEMINI_API_KEY", " ")
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    found = checks.probe(["typst", "gemini", "serper"])
    assert [c.ok for c in found.values()] == [False, False, False]
    assert "[tools] typst" in found["typst"].fix and found["serper"].fix.startswith("add SERPER_API_KEY=... to ")


def test_a_step_stops_on_what_blocks_it_and_warns_for_the_rest(chains, monkeypatch, capsys):
    monkeypatch.setattr(checks, "_probe", fake({"gemini": ("missing", "add GEMINI_API_KEY"),
                                                "typst": ("'typst' not found", "install the Typst CLI")}))
    checks.require("match")                                                     # Gemini only warns
    assert capsys.readouterr().out == "warning: gemini missing (add GEMINI_API_KEY)\n"
    with pytest.raises(SystemExit, match="Cannot start: missing for this step:\n- typst: 'typst' not found. "
                                         "install the Typst CLI"):
        checks.require("generate", what="cv")
    checks.require("generate", what="cv", compile_pdf=False)                   # a dry run compiles nothing
    found = checks.run(checks.all_names())
    assert checks.reason("generate", found, what="cv") == "typst: 'typst' not found. Install the Typst CLI"
    assert checks.reason("generate", found, short=True, what="cv") == "typst 'typst' not found, see job-watch doctor"
    assert checks.reason("match", found) == "" and checks.reason("match", None) == ""


def test_doctor_shows_every_check_then_the_steps(chains, monkeypatch, capsys):
    from job_watch.cli import doctor
    monkeypatch.setattr(checks, "_probe", fake({"chromium": ("not installed", "run: job-watch setup-browser"),
                                                "serper": ("missing", "add SERPER_API_KEY=...")}))
    with pytest.raises(SystemExit) as raised:
        doctor.main([])
    out = capsys.readouterr().out
    assert raised.value.code == 1 and "✓ job-watch folder" in out and "✗ chromium" in out
    assert "→ run: job-watch setup-browser" in out and "✓   qwen3:8b" in out
    assert "✓ Match                           ready" in out
    assert "✗ Add a company                   blocked: chromium" in out


def test_doctor_names_the_facts_of_the_profile_that_cannot_be_read_without_blocking(chains, monkeypatch, capsys,
                                                                                    tmp_path):
    from job_watch import config
    from job_watch.cli import doctor
    monkeypatch.setattr(checks, "_probe", fake({}))
    doctor.main([])
    assert "✓   facts" + " " * 11 + "every one read" in capsys.readouterr().out          # the fictitious profile
    profile = tmp_path / "profile.md"
    profile.write_text("## 0. Résumé\n- Diplôme le plus élevé : licence\n- Expérience totale : 2 ans\n")
    monkeypatch.setattr(config, "PROFILE_PATH", profile)
    doctor.main([])                                                             # no SystemExit: exit status 0
    out = capsys.readouterr().out
    assert "✓ Profile" in out and "!   facts" + " " * 11 + "1 line(s) cannot be read, not given: " in out
    assert '→ L1 "- Diplôme le plus élevé : licence": expected secondaire, bachelor, master or doctorat' in out
    monkeypatch.setattr(config, "PROFILE_PATH", tmp_path / "none.md")
    doctor.main([])
    assert "! Profile" + " " * 11 + "missing\n      → run: job-watch init" in capsys.readouterr().out


def test_doctor_only_warns_when_the_serper_key_alone_is_missing(chains, monkeypatch, capsys):
    from job_watch.cli import doctor
    monkeypatch.setattr(checks, "_probe", fake({"serper": ("missing", "add SERPER_API_KEY=...")}))
    doctor.main([])                                                             # no SystemExit: exit status 0
    out = capsys.readouterr().out
    assert "! serper" in out and "→ add SERPER_API_KEY=..." in out and "✗" not in out
    assert "! Add a company                   off without serper (optional)" in out


def test_doctor_warns_about_a_model_not_recommended_without_blocking(chains, monkeypatch, capsys):
    from job_watch.cli import doctor
    assert checks.untested_models() == []
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "mistral:7b", True)])
    doctor.main([])                                                             # no SystemExit
    out = capsys.readouterr().out
    assert "! mistral:7b: not recommended for the matching and the CV (recommended: gemma4:12b or qwen3:8b)" in out
    assert "gemma4:12b: not recommended" not in out and "✓ Match                           ready" in out


def test_the_app_says_what_is_missing_and_greys_only_the_keys_that_need_it(databases, chains, monkeypatch):
    from job_watch.tui.app import JobWatchApp
    from tests.test_tui_offers import _actions
    monkeypatch.setattr(checks, "_probe", fake({"chromium": ("not installed", "run: job-watch setup-browser"),
                                                "model:gemma4:12b": ("not installed", "run: ollama pull gemma4:12b")}))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            home = str(app.screen.query_one("#numbers").render())
            assert "something is missing: fix it, then restart job-watch" in home
            assert "chromium: not installed → run: job-watch setup-browser" in home
            assert "gemma4:12b: not installed → run: ollama pull gemma4:12b" in home
            await pilot.press("3")                                              # Collect: career sites ticked
            await pilot.pause()
            collect = app.screen
            assert collect.check_action("collect", ()) is None
            assert str(collect.query_one("#run-blocked").render()) == \
                "chromium: not installed. Run: job-watch setup-browser (or untick Career sites)"
            assert collect.check_action("add", ()) is None                     # Chromium too
            collect.query_one("#source-sites").value = False                    # RSS only: needs nothing
            await pilot.pause()
            assert collect.check_action("collect", ()) is True
            await pilot.press("4")
            await pilot.pause()
            assert app.screen.check_action("match", ()) is None or app.screen.nothing_to_do()   # not for setup
            assert app.screen.setup_reason() == ""
            await pilot.press("2", "enter")                                     # the detail of the best offer
            await pilot.pause()
            assert "[a] Fetch ad text (chromium not installed, run: job-watch setup-browser)" in _actions(app.screen)
            assert "[t] Letter (Match first)" in _actions(app.screen)          # the step before, said first
            assert app.screen.setup_reason("letter") == "gemma4:12b not installed, run: ollama pull gemma4:12b"
            assert app.screen.setup_reason("cv") == ""                          # the CV needs no letter model
            await pilot.press("escape", "5")                                    # Generate: t and b only
            await pilot.pause()
            generate = app.screen
            assert generate.setup_reason() == ""
            assert generate.what_reason("both").startswith("gemma4:12b: not installed")
            assert generate.key_reason("t") and generate.check_action("letter", ()) is None
    asyncio.run(run())


def test_setup_browser_installs_in_its_own_environment_then_starts_chromium(monkeypatch, capsys):
    from types import SimpleNamespace
    from job_watch.cli import setup_browser
    calls = []
    monkeypatch.setattr(setup_browser.subprocess, "run",
                        lambda args, check: calls.append(args) or SimpleNamespace(returncode=1))
    with pytest.raises(SystemExit, match="The installation failed"):
        setup_browser.main([])
    assert calls == [[setup_browser.sys.executable, "-m", "playwright", "install", "chromium"]]
    monkeypatch.setattr(setup_browser.subprocess, "run", lambda args, check: SimpleNamespace(returncode=0))
    import playwright.sync_api

    def broken():
        raise RuntimeError("libnss3.so missing")
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", broken)
    with pytest.raises(SystemExit, match="does not start .*playwright install-deps chromium"):
        setup_browser.main([])


def test_home_is_ready_without_the_optional_serper_key_and_says_what_it_is_for(databases, monkeypatch):
    from job_watch.tui.app import JobWatchApp
    monkeypatch.setattr(checks, "_probe", fake({"serper": ("missing: used for adding a company", "add SERPER_API_KEY=...")}))

    async def run():
        app = JobWatchApp()
        async with app.run_test(size=(160, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            home = str(app.screen.query_one("#numbers").render())
            assert "Setup                           ready" in home and "something is missing" not in home
            assert "serper: missing: used for adding a company → add SERPER_API_KEY=..." in home
    asyncio.run(run())


# ---------- the Gemini key, tested with the list of Google's models ----------

@pytest.mark.parametrize("status, body, ok, detail, cause", [
    (200, "{}", True, "accepted by Google", ""),
    (400, "API key not valid", False, "refused by Google", "key"),
    (403, "reported as leaked", False, "refused by Google", "key"),
    (400, "User location is not supported for the API use.", False, "Gemini not available in this region", "region"),
    (503, "busy", True, "set, not tested (Google answered 503)", "")])
def test_the_gemini_key_is_tested_without_any_generation(monkeypatch, status, body, ok, detail, cause):
    asked = []

    def get(url, headers, timeout):
        asked.append((url, headers))
        return checks.httpx.Response(status, text=body)
    monkeypatch.setattr(checks.httpx, "get", get)
    check = checks.gemini()
    assert (check.ok, check.detail, check.cause) == (ok, detail, cause)
    assert cause != "key" or check.fix.startswith("check GEMINI_API_KEY (environment or .env)")   # its source is not known
    (url, headers), = asked
    assert url == checks.GEMINI_MODELS_URL and "generate" not in url.replace("generativelanguage", "")
    assert headers == {"x-goog-api-key": "key-of-the-tests"} and "key-of-the-tests" not in url + str(check)


def test_the_gemini_key_without_network_or_not_used(monkeypatch):
    from job_watch import llm

    def failing(error):
        def get(*args, **kwargs):
            raise error
        return get
    monkeypatch.setattr(checks.httpx, "get", failing(checks.httpx.ConnectError("refused")))
    check = checks.gemini()
    assert not check.ok and check.detail == "not tested: Google is not reachable"
    checks.skip_gemini({"gemini": check})
    assert llm.stop_cause() == "Gemini not reachable (network)"
    monkeypatch.setattr(checks.httpx, "get", failing(checks.httpx.ReadTimeout("slow")))
    assert checks.gemini().ok and checks.gemini().detail == "set, not tested (ReadTimeout)"
    monkeypatch.setenv("LLM_ONLY", "ollama")
    assert checks.gemini().detail == "not used: LLM_ONLY=ollama is set in the environment"
    monkeypatch.delenv("GEMINI_API_KEY")
    assert checks.gemini().cause == "no key"


def test_doctor_says_that_a_collection_stops_without_gemini(chains, monkeypatch, capsys):
    from job_watch.cli import doctor
    monkeypatch.setattr(checks, "_probe", fake({"gemini": ("refused by Google", "check GEMINI_API_KEY")}))
    doctor.main([])
    out = capsys.readouterr().out
    assert "stops without Gemini (continue_local = true in settings.toml: local model, slow)" in out
    assert "✓ Match                           ready (without gemini)" in out
