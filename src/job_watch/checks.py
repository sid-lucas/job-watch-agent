"""What job-watch needs outside Python, checked without using it: Chromium of Playwright (career sites,
ad pages, adding a company), the local Ollama server and its models (matching, CV, letter), the Typst CLI
(CV and letter PDFs) and the API keys.

`job-watch doctor` shows every check; each step checks what it needs before it starts: on the command
line it stops with the fix, in the app its key is greyed with the reason. Never one global stop: a step
runs as soon as what it needs is there. A missing Gemini key only warns (the chains end with a local
model); the Serper key is optional: without it only adding a company is off (no other way to search the web).

Nothing here starts a browser or calls a model: Playwright gives the path of its Chromium, Ollama the list
of its models, the PATH the Typst CLI, the environment the keys (the .env of the job-watch folder). The
Gemini key is tested for real: Google lists its models with it (no generation, nothing spent on the quota).
"""
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import BaseModel

from job_watch import config, paths, quota
from job_watch.llm import CAUSES, gemini_off, kie_client_installed, runs_in_the_cloud


class Check(BaseModel):
    name: str                   # what is checked, as shown: "Chromium", "Ollama", "qwen3:8b", "Typst"...
    ok: bool
    detail: str                 # what was found
    fix: str = ""               # how to fix it, when not ok
    cause: str = ""             # Gemini only: why it cannot answer (a key of llm.CAUSES)
    optional: bool = False      # job-watch is complete without it: a warning only, never a failure of doctor


KEYS = {"gemini": ("GEMINI_API_KEY", "Gemini key",
                   "collecting, scoring, requirements, public texts of the letter"),
        "serper": ("SERPER_API_KEY", "Serper key", "adding a company (one web search each)")}


def chromium() -> Check:
    """The Chromium of Playwright is installed (its executable exists); it is not started."""
    fix = "run: job-watch setup-browser"
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
    except Exception as error:              # driver missing or broken
        return Check(name="Chromium", ok=False, detail=f"Playwright failed ({type(error).__name__})", fix=fix)
    if not executable.exists():
        return Check(name="Chromium", ok=False, detail="not installed", fix=fix)
    return Check(name="Chromium", ok=True, detail=paths.shown(executable))


def _installed_models() -> list[str]:
    """The models of the local Ollama server that run on this computer (cloud ones left out)."""
    import ollama
    return [m.model for m in ollama.list().models if m.size and not runs_in_the_cloud("ollama", m.model)]


UNKNOWN_MODEL = "unknown until Ollama answers"


def ollama_checks(names: list[str]) -> list[Check]:
    """The server answers, then each model is installed ("qwen3" also matches "qwen3:latest")."""
    try:
        installed = _installed_models()
    except Exception:                       # server down, connection refused
        server = (Check(name="Ollama", ok=False, detail="not running", fix="run: ollama serve") if shutil.which("ollama")
                  else Check(name="Ollama", ok=False, detail="not installed",
                             fix=f"install it (https://ollama.com/download), then run: ollama pull {' '.join(names[:1])}"))
        return [server, *(Check(name=n, ok=False, detail=UNKNOWN_MODEL, fix=server.fix) for n in names)]
    checks = [Check(name="Ollama", ok=True, detail=f"running, {len(installed)} local models")]
    for name in names:
        if runs_in_the_cloud("ollama", name):       # pulling it would not help: it is refused
            checks.append(Check(name=name, ok=False, detail="an Ollama cloud model, refused",
                                fix="choose a local model in settings.toml, [local_models]"))
            continue
        found = name in installed or f"{name}:latest" in installed
        checks.append(Check(name=name, ok=found, detail="installed" if found else "not installed",
                            fix="" if found else f"run: ollama pull {name}"))
    return checks


def typst() -> Check:
    found = shutil.which(config.TYPST_BIN)
    if found:
        return Check(name="Typst", ok=True, detail=paths.shown(Path(found)))
    return Check(name="Typst", ok=False, detail=f"{config.TYPST_BIN!r} not found",
                 fix="install the Typst CLI (https://typst.app, e.g. snap install typst), or set [tools] typst in "
                     "settings.toml")


def key(which: str) -> Check:
    variable, name, used_for = KEYS[which]
    if os.environ.get(variable, "").strip():
        return Check(name=name, ok=True, detail="set")
    return Check(name=name, ok=False, detail=f"missing: used for {used_for}",
                 fix=f"add {variable}=... to {paths.shown(paths.ENV_FILE)}", optional=which == "serper")


GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
KEY_TEST_TIMEOUT = 5            # seconds


def gemini() -> Check:
    """The Gemini key is set and accepted: Google lists its models with it. An answer that says nothing
    about the key (busy, slow) counts as ok. The key goes in a header, never in an address or a message."""
    check = key("gemini")
    if not check.ok:
        return check.model_copy(update={"cause": "no key"})
    only = os.environ.get("LLM_ONLY")
    if only and only != "gemini":
        return Check(name=check.name, ok=False, detail=f"not used: LLM_ONLY={only} is set in the environment",
                     fix="run: unset LLM_ONLY")
    try:
        answer = httpx.get(GEMINI_MODELS_URL, timeout=KEY_TEST_TIMEOUT,
                           headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip()})
    except httpx.ConnectError:
        return Check(name=check.name, ok=False, detail="not tested: Google is not reachable", cause="network",
                     fix="check the network, the proxy or the firewall")
    except (httpx.HTTPError, ValueError) as error:      # too slow, or a key no header can hold
        if isinstance(error, httpx.HTTPError):
            return Check(name=check.name, ok=True, detail=f"set, not tested ({type(error).__name__})")
        return _key_refused(check.name)
    if "location is not supported" in answer.text:
        return Check(name=check.name, ok=False, detail=CAUSES["region"], cause="region",
                     fix="see https://ai.google.dev/gemini-api/docs/available-regions")
    if answer.status_code in (400, 401, 403):
        return _key_refused(check.name)
    if answer.status_code != 200:
        return Check(name=check.name, ok=True, detail=f"set, not tested (Google answered {answer.status_code})")
    return Check(name=check.name, ok=True, detail="accepted by Google")


def _key_refused(name: str) -> Check:
    return Check(name=name, ok=False, detail="refused by Google", cause="key",
                 fix="check GEMINI_API_KEY (environment or .env), https://aistudio.google.com/apikey")


def kie() -> Check:
    """Kie, the paid relay (optional): its key, its daily budget, its client; the key is not tested (no call)."""
    name, budget = "Kie (paid relay)", config.KIE_DAILY_BUDGET_USD
    key_set = bool(os.environ.get("KIE_API_KEY", "").strip())
    if not key_set and not budget:
        return Check(name=name, ok=True, detail="off (KIE_API_KEY in .env and [kie] daily_budget_usd to use it)")
    if not key_set:
        return Check(name=name, ok=False, optional=True, detail=f"budget {budget:.2f} USD/day, key missing: off",
                     fix=f"add KIE_API_KEY=... to {paths.shown(paths.ENV_FILE)}")
    if not budget:
        return Check(name=name, ok=True, detail="key set, off ([kie] daily_budget_usd = 0 in settings.toml)")
    if not kie_client_installed():
        return Check(name=name, ok=False, optional=True, detail="langchain-openai not installed: off",
                     fix='run: pip install -e . (or pipx reinstall job-watch)')
    return Check(name=name, ok=True, detail=f"key set, budget {budget:.2f} USD/day, "
                                            f"{quota.kie_today()['usd']:.2f} spent today; after the free Gemini models")


def skip_gemini(found: dict[str, Check]) -> None:
    """A collection starts with Gemini already known not to answer: its models are not even tried."""
    check = found.get("gemini")
    if check is not None and not check.ok and check.cause:
        gemini_off(check.cause)


def local_names(*chains: list) -> list[str]:
    """The enabled local models of chains, each once, in order."""
    names = []
    for chain in chains:
        names += [model for provider, model, enabled in chain
                  if enabled and provider in config.LOCAL_PROVIDERS and model not in names]
    return names


# Models measured for each local task and good enough, the best first (docs/design-notes.md, Local models)
RECOMMENDED_MODELS = {"matching and the CV": ("gemma4:12b", "qwen3:8b"), "letter": ("gemma4:12b",)}


def untested_models() -> list[str]:
    """One warning per local model chosen that is not a recommended one for its task; it never blocks."""
    return [f"{name}: not recommended for the {task} (recommended: {' or '.join(RECOMMENDED_MODELS[task])}), "
            f"check its results"
            for task, chain in (("matching and the CV", config.MATCH_CHAIN), ("letter", config.LETTER_LOCAL_CHAIN))
            for name in local_names(chain) if name not in RECOMMENDED_MODELS[task]]


def all_names() -> list[str]:
    """Every check, for job-watch doctor and the status line of the app."""
    models = local_names(config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN, config.REQUIREMENTS_CHAIN,
                         config.PUBLIC_CHAIN, config.LETTER_PUBLIC_CHAIN)
    return ["chromium", "ollama", *(f"model:{m}" for m in models), "typst", "gemini", "kie", "serper"]


def needs(step: str, career_sites: bool = True, what: str = "both",
          compile_pdf: bool = True) -> tuple[list[str], list[str]]:
    """(blocking, warning) checks of a step. career_sites: a collection reads career sites (Chromium).
    what: "cv", "letter" or "both" (the CV reads MATCH_CHAIN, the letter LETTER_LOCAL_CHAIN); compile_pdf:
    Typst is needed (not for a dry run)."""
    match = ["ollama", *(f"model:{m}" for m in local_names(config.MATCH_CHAIN))]
    if step == "generate":
        chains = (([config.MATCH_CHAIN] if what != "letter" else [])
                  + ([config.LETTER_LOCAL_CHAIN] if what != "cv" else []))
        blocking = ["ollama", *(f"model:{m}" for m in local_names(*chains))] + (["typst"] if compile_pdf else [])
        return blocking, ["gemini"] if what != "cv" else []
    return {"collect": (["chromium"] if career_sites else [], ["gemini"]),
            "match": (match, ["gemini"]),
            "add_company": (["serper", "chromium"], ["gemini"]),
            "registry_add": (["chromium"], ["gemini"]),
            "fetch_ad": (["chromium"], ["gemini"]),
            "score": ([], ["gemini"])}[step]


def probe(names: list[str]) -> dict[str, Check]:
    """The checks named, Ollama asked once for every model."""
    found: dict[str, Check] = {}
    models = [n.removeprefix("model:") for n in names if n.startswith("model:")]
    if "ollama" in names or models:
        server, *each = ollama_checks(models)
        found["ollama"] = server
        found.update({f"model:{c.name}": c for c in each})
    single: dict[str, Callable[[], Check]] = {"chromium": chromium, "typst": typst,
                                              "gemini": gemini, "kie": kie, "serper": lambda: key("serper")}
    for name in names:
        if name in single:
            found[name] = single[name]()
    return {name: found[name] for name in names if name in found}


_probe = probe          # replaced in the tests: nothing outside Python is checked there


def run(names: list[str]) -> dict[str, Check]:
    return _probe(list(dict.fromkeys(names)))


def missing(found: dict[str, Check]) -> list[Check]:
    """The checks that failed, each cause once: with Ollama down, its models are unknown, not missing."""
    return [check for check in found.values() if not check.ok and check.detail != UNKNOWN_MODEL]


def problems(step: str, found: dict[str, Check], **options) -> tuple[list[Check], list[Check]]:
    """(blocking, warnings) of a step among checks already made (a name not checked yet counts as ok)."""
    blocking, warning = needs(step, **options)
    failed = missing({name: found[name] for name in blocking if name in found})
    return failed, [found[name] for name in warning if name in found and not found[name].ok]


def reason(step: str, found: dict[str, Check] | None, short: bool = False, **options) -> str:
    """Why a step cannot start, in one line for the app ("" when it can, or before the checks are done);
    short: for a line of actions, with the command when there is one ("gemma4:12b not installed, run: ollama
    pull gemma4:12b"), else "see job-watch doctor"."""
    if not found:
        return ""
    failed, _warnings = problems(step, found, **options)
    if not failed:
        return ""
    first = failed[0]
    if short:
        fix = first.fix if first.fix.startswith("run: ") else "see job-watch doctor"
        return f"{first.name} {first.detail.split(' (')[0]}, {fix}"
    more = f" (and {len(failed) - 1} more: job-watch doctor)" if len(failed) > 1 else ""
    return f"{first.name}: {first.detail}. {first.fix[0].upper() + first.fix[1:]}{more}"


def require(step: str, **options) -> dict[str, Check]:
    """Before a command-line step: a blocking problem stops it with every fix; a warning is printed.
    Returns the checks made."""
    blocking, warning = needs(step, **options)
    found = run(blocking + warning)
    failed, warnings = problems(step, found, **options)
    for check in warnings:
        print(f"warning: {check.name} {check.detail} ({check.fix})")
    if failed:
        lines = "\n".join(f"- {c.name}: {c.detail}. {c.fix}" for c in failed)
        raise SystemExit(f"Cannot start: missing for this step:\n{lines}\n(job-watch doctor shows every check)")
    return found
