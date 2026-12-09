"""Shared LLM access. Public web data: the models of config.PUBLIC_CHAIN in order, cloud models first,
a local model as last resort. Personal data (the profile, the matching): only through local_call
on config.MATCH_CHAIN, checked to hold local models only.

Kie, a paid relay of Gemini (provider "kie", config.KIE_*), is in PUBLIC_CHAIN after the free Gemini models:
it answers only once every free model of the chain is out for the run (daily quota, billing, key refused,
overload cap), within a daily budget in USD (settings.toml, [kie]); without its key or with a budget of 0 it
is left out of the chain. Its answers are cloud answers. Two Kie models: 3.6 Flash answers when 3.8 Flash is
unavailable (maintenance, a 5xx code, a paused channel), after a few short waits; the budget is shared. The tokens
of every answer are counted (usage_line)."""
import importlib.util
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import os
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from functools import cache
from typing import Literal

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import (ModelAuthenticationError, ModelConnectionError, ModelPermissionDeniedError,
                                       ModelRateLimitError)
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_ollama import ChatOllama

import httpx

from job_watch import config, quota, stopping
from job_watch import config as settings      # inside _guarded, "config" is the one of the runnable
from job_watch.report import say, status_line


GEMINI_TIMEOUT = 30     # seconds per request; an overloaded cloud model is replaced by the next one in the chain
OLLAMA_TIMEOUT = 180    # seconds per request; the local model is the last one, and slow on a long page


class _UnsupportedSchemaKey(logging.Filter):
    """Drop the 'Key ... is not supported in schema, ignoring' warning of langchain_google_genai.

    Gemini ignores keys such as additionalProperties (extra="forbid"): the code validates every
    answer again, so the warning carries no information. Other warnings of that logger stay.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return "is not supported in schema" not in record.getMessage()


logging.getLogger("langchain_google_genai._function_utils").addFilter(_UnsupportedSchemaKey())


_calls: Counter[str] = Counter()     # "provider:model" -> answers; "... failed", "... waited", "... skipped"
_calls_lock = threading.Lock()
_tokens: Counter[str] = Counter()    # "provider:model in" / "provider:model out" -> tokens of the answers


def _usage(response) -> tuple[int, int]:
    """(input, output) tokens of an answer (LangChain LLMResult): the usage_metadata of its messages, else
    the token_usage of the provider; (0, 0) when the answer says nothing."""
    tokens_in = tokens_out = 0
    for generations in getattr(response, "generations", None) or []:
        for generation in generations:
            usage = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
            tokens_in += int(usage.get("input_tokens") or 0)
            tokens_out += int(usage.get("output_tokens") or 0)
    if not tokens_in and not tokens_out:
        usage = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
        tokens_in, tokens_out = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    return tokens_in, tokens_out


def kie_cost(tokens_in: int, tokens_out: int) -> float:
    """USD of a Kie answer, at the prices of config (per million tokens)."""
    return (tokens_in * config.KIE_PRICE_IN_USD + tokens_out * config.KIE_PRICE_OUT_USD) / 1_000_000


class _CallCounter(BaseCallbackHandler):
    """Counts the calls answered (and failed) by one model of the chain; a Gemini call answered also goes to
    the count of today (quota.py). A failed call (overload, billing, network...) is not counted there."""

    def __init__(self, name: str):
        self.name = name

    def _gemini_request(self) -> None:
        provider, _, model = self.name.partition(":")
        if provider == "gemini":
            quota.record(model)

    def on_llm_end(self, response, **kwargs) -> None:
        tokens_in, tokens_out = _usage(response)
        with _calls_lock:
            _calls[self.name] += 1
            _tokens[f"{self.name} in"] += tokens_in
            _tokens[f"{self.name} out"] += tokens_out
        self._gemini_request()
        if self.name.startswith("kie:"):
            quota.record_kie(kie_cost(tokens_in, tokens_out), tokens_in, tokens_out)

    def on_llm_new_token(self, token, **kwargs) -> None:
        """Each piece of an answer read as a stream (ChatOllama always reads it so): a request to stop
        now ends the call there, and the stream closed stops the local model."""
        stopping.check()

    def on_llm_error(self, error, **kwargs) -> None:
        if isinstance(error, stopping.Cancelled):   # stopped by the user: not a failure of the model
            return
        with _calls_lock:
            _calls[f"{self.name} failed"] += 1


# ---------- rate limits and quotas ----------

# A per-minute limit (or a 429 that cannot be read) waits, then tries the same model again: the minute
# window passes. Only a daily quota read in the error skips the model for the task.
RATE_LIMIT_MAX_WAIT = 90        # seconds; a longer retry delay is no per-minute limit: the next model instead
RATE_LIMIT_DEFAULT_WAIT = 60    # seconds, when the error gives no retry delay: one minute window
RATE_LIMIT_TOTAL_WAIT = 180     # seconds waited at most on one model for one call; past it, the next model
                                # takes this call only

# Models skipped for the rest of the task (new_task): daily (or monthly) quota spent, read in the error, or model
# refused. Never for an overload or a rate limit, which pass. ALL_GEMINI: every Gemini model at once (key refused,
# region, network)
_unavailable: dict[str, str] = {}
ALL_GEMINI = "gemini:*"
NETWORK_WAIT = 10               # seconds before the one new attempt after a network error
# Prepaid credits of the Google project at zero (HTTP 402): every key and model of the project is blocked
BILLING = "Gemini billing, prepaid credits are used up (HTTP 402)"
# Why Gemini does not answer, as said to the user
CAUSES = {"no key": "no Gemini key", "key": "Gemini key refused", "region": "Gemini not available in this region",
          "network": "Gemini not reachable (network)", "daily": "Gemini daily quota spent",
          "auth": "Gemini model refused", "billing": BILLING, "overload": "Gemini overloaded for a long time",
          # Kie, the paid relay: "kie budget" is said with the budget (cause_text)
          "kie budget": "Kie daily budget reached", "kie credits": "Kie credits used up (code 402)",
          "kie key": "Kie key refused (code 401)", "kie waits": "free Gemini models first",
          "kie unavailable": "Kie unavailable"}
KIE = "kie:"                    # start of the name of a Kie model ("kie:gemini-3-8-flash")
ALL_KIE = "kie:*"
CHAIN_MODEL = "chain_model"     # key of the response metadata of an answer: "provider:model" of the chain               # every Kie model at once (credits used up, key refused: one account)


# Status lines of the models, by type: written to the run journal even during a matching (report.status_line),
# because each one is built from fixed words and fields set by the code only: a cause of CAUSES (cause_text,
# local_only_cause), a reason of kie_unavailable ("channel paused", "maintenance", "code 503"), a model name
# of the settings, a wait, a count. Never the text of a call, an answer or an error (those stay say() lines).
STATUS_LINES = {
    "kie down": "  Kie: {cause}, not used for the rest of this run",
    "kie unavailable": "  Kie {model}: " + CAUSES["kie unavailable"] + " ({why}), not used for the rest of this run",
    "overload wait": "  Gemini overloaded, waiting {wait} (retry {retry})",
    "kie takes over": "  Gemini overloaded for a long time: Kie takes over for the rest of this run",
    "billing": "  Gemini billing: prepaid credits are used up (HTTP 402); the local model takes over",
    "local model": "  Local model {model} used instead of Gemini, slower: {why}",
}
STATUS_FIELD_MAX = 200          # a field longer than this is not one the code built: the line is not journaled


def status(kind: str, **fields) -> None:
    """One status line of the models, by its type (STATUS_LINES): shown, and written to the journal. A field
    that is not a short one-line value (not built by the code) makes it a plain say() line."""
    line = STATUS_LINES[kind].format(**fields)
    texts = [str(value) for value in fields.values()]
    if any(len(text) > STATUS_FIELD_MAX or "\n" in text for text in texts):
        say(line)
        return
    status_line(line)


def cause_text(cause: str) -> str:
    """A cause as said to the user ("Kie daily budget reached (1.00 USD)")."""
    if cause == "kie budget":
        return f"{CAUSES[cause]} ({config.KIE_DAILY_BUDGET_USD:.2f} USD)"
    return CAUSES.get(cause, cause)
_sleep = stopping.sleep         # replaced in tests

FailureKind = Literal["per_minute", "daily", "unknown_quota", "auth", "billing", "overloaded", "other"]

# Every cloud model of a chain overloaded (503, 504) for one call: the call waits, then tries them again, as long
# as needed (the last wait repeats); a stop request ends the wait. Never a skip, never a stop of the task.
OVERLOAD_WAITS = (30, 60, 120, 300)     # seconds
# Overload waits of one company of a collection, added up, at most this long (overload_budget): past it, the
# company is left for the next run (OverloadedTooLong)
OVERLOAD_MAX_WAIT_PER_COMPANY = 600     # seconds
_overload_left: float | None = None     # seconds of overload wait left in the budget, None: no budget


class OverloadedTooLong(BaseException):
    """The overload budget is spent (overload_budget). A BaseException, as stopping.Cancelled: no `except
    Exception` on the way takes it for the failure of one call."""


@contextmanager
def overload_budget(seconds: float = OVERLOAD_MAX_WAIT_PER_COMPANY) -> Iterator[None]:
    """The overload waits in this block add up to at most `seconds`; then OverloadedTooLong."""
    global _overload_left
    with _calls_lock:
        previous, _overload_left = _overload_left, seconds
    try:
        yield
    finally:
        with _calls_lock:
            _overload_left = previous


def _overload_wait(wait: float) -> float:
    """The wait allowed by the overload budget (the whole wait without a budget); OverloadedTooLong when spent."""
    global _overload_left
    with _calls_lock:
        if _overload_left is None:
            return wait
        if _overload_left <= 0:
            raise OverloadedTooLong()
        wait = min(wait, _overload_left)
        _overload_left -= wait
        return wait
# Failure kinds of the cloud models during one round of a chain (_cloud_rounds), filled by _guarded
_round: ContextVar[list[str] | None] = ContextVar("round", default=None)
# The real failures (model name, error) of one attempt of call_with_retry, skips left out: the last one is
# logged, not the skip of the first model that the fallbacks raise (a list: LangChain runs each runnable in a
# copy of the context, where a new value would be lost)
_failures_seen: ContextVar[list[tuple[str, BaseException]] | None] = ContextVar("failures_seen", default=None)

# Optional line per attempt of a model of a chain ("trying ...", "done in 3s", "failed (504) after
# 90s, next model"), set by the caller around one call (attempts_logged)
_attempt_log: ContextVar[Callable[[str], None] | None] = ContextVar("attempt_log", default=None)


@contextmanager
def attempts_logged(log: Callable[[str], None] | None):
    """Within this block, each attempt of a model of a chain is reported to log."""
    token = _attempt_log.set(log)
    try:
        yield
    finally:
        _attempt_log.reset(token)


# Spacing of the Gemini requests (paced): the time from which each model may get its next request
_paced = 0                      # paced blocks open (an import, a collection)
_next_request: dict[str, float] = {}
_pace_lock = threading.Lock()
_clock = time.monotonic         # replaced in tests


@contextmanager
def paced():
    """Within this block (an import, a collection: many calls in a row), the requests to one Gemini model
    are spaced by 60 / its limit per minute (config.GEMINI_MINUTE_LIMITS), so that the limit is not reached."""
    global _paced
    with _pace_lock:
        _paced += 1
    try:
        yield
    finally:
        with _pace_lock:
            _paced -= 1


def _space(model: str) -> None:
    """Wait for the turn of the next request to this Gemini model, when paced; its turn is taken at once
    (two threads never get the same one)."""
    with _pace_lock:
        if not _paced:
            return
        now = _clock()
        gap = 60 / config.GEMINI_MINUTE_LIMITS.get(model, config.GEMINI_MINUTE_DEFAULT)
        start = max(now, _next_request.get(model, now))
        _next_request[model] = start + gap
    if start > now:
        _sleep(start - now)


class ModelSkipped(Exception):
    """Raised instead of calling a model already unavailable; the fallback takes the call."""


_local_allowed = False                      # the user lets a collection go on with the local model
_unmeasured_allowed = False                 # an evaluation measures any local model


def new_task() -> None:
    """A task of the app starts (a collection, a match, one action): the models skipped are tried again.
    A command is one task: nothing to reset."""
    global _local_allowed, _unmeasured_allowed
    with _calls_lock:
        _unavailable.clear()
        _told.clear()
        _local_allowed = _unmeasured_allowed = False


def allow_local(unmeasured: bool = False) -> None:
    """The collection of this task goes on when only local models are left (continue_local in
    settings.toml, or job-watch collect --continue-local), with a measured model (config.MEASURED_LOCAL_MODELS); unmeasured: any one, for the evaluations."""
    global _local_allowed, _unmeasured_allowed
    _local_allowed, _unmeasured_allowed = True, unmeasured


def local_allowed() -> bool:
    return _local_allowed


def is_local(name: str | None) -> bool:
    """Whether a model name stored or counted ("ollama:gemma4:12b") is the one of a local model."""
    return (name or "").partition(":")[0] in config.LOCAL_PROVIDERS


def measured_local_models() -> tuple[tuple[str, str], ...]:
    """The local models of config.PUBLIC_CHAIN that may take decisions in place of Gemini."""
    return tuple((p, m) for p, m, enabled in config.PUBLIC_CHAIN if enabled and p in config.LOCAL_PROVIDERS
                 and (m in config.MEASURED_LOCAL_MODELS or _unmeasured_allowed))


def local_decides() -> bool:
    """Whether a local model may take decisions in this task: allowed by the user, and measured."""
    return _local_allowed and bool(measured_local_models())


def decision_models() -> tuple[tuple[str, str], ...]:
    """The models of config.PUBLIC_CHAIN for the decisions about public data (list agent, extraction,
    triage, criteria): the cloud ones, and a local one only when local_decides(). Empty when none may
    answer: the caller leaves its offers for the next run. A local answer stays provisional."""
    local = [m for m in llm_chain() if m[0] in config.LOCAL_PROVIDERS and m in measured_local_models()]
    return cloud_models() + (tuple(local) if _local_allowed else ())


def gemini_off(cause: str) -> None:
    """Every Gemini model is skipped for the rest of the task (cause: a key of CAUSES)."""
    with _calls_lock:
        _unavailable[ALL_GEMINI] = cause


def _skip_cause(name: str) -> str:
    """Why a model is not called now (a key of CAUSES), "" when it can be. Kie: its budget of today spent,
    or a free Gemini model of the chain still able to answer ("kie waits")."""
    if name.startswith("gemini:"):
        if not os.environ.get("GEMINI_API_KEY", "").strip():
            return "no key"
        if ALL_GEMINI in _unavailable:
            return _unavailable[ALL_GEMINI]
    if name.startswith(KIE):
        if ALL_KIE in _unavailable:
            return _unavailable[ALL_KIE]
        if name in _unavailable:
            return _unavailable[name]
        if quota.kie_today()["usd"] >= config.KIE_DAILY_BUDGET_USD:
            return "kie budget"
        if not all(_skip_cause(f"{p}:{m}") for p, m in llm_chain() if p == "gemini"):
            return "kie waits"
    return _unavailable.get(name, "")


def skip_cause(model: tuple[str, str]) -> str:
    """Why a model (provider, model) is not called now, "" when it can be (_skip_cause): for a caller that
    tries the models one by one, to pass over those already out for the run before any call."""
    with _calls_lock:
        return _skip_cause(f"{model[0]}:{model[1]}")


class NoStructuredAnswer(ValueError):
    """A model answered without the tool call that carries the structured answer."""


def _answered(value):
    if value is None:
        raise NoStructuredAnswer("no tool call in the answer (structured output)")
    return value


def kie_client_installed() -> bool:
    """The client of Kie (langchain-openai) is installed."""
    return importlib.util.find_spec("langchain_openai") is not None


def kie_configured() -> bool:
    """Kie may be used: its key is set, its daily budget is above 0, and its client is installed."""
    return (bool(os.environ.get("KIE_API_KEY", "").strip()) and config.KIE_DAILY_BUDGET_USD > 0
            and kie_client_installed())


class KieError(Exception):
    """An error of Kie, given in the body of an HTTP 200 ({"code": 402, "msg": ...}). status_code: as the
    other providers say it (455, maintenance: 503, an overload)."""

    def __init__(self, code: int, message: str):
        super().__init__(f"Kie code {code}: {message}")
        self.code = code
        self.status_code = 503 if code == 455 else code
        self.message = message


def _kie_answer_code(response: httpx.Response) -> None:
    """Hook of the Kie HTTP client: an answer whose body says an error raises KieError."""
    response.read()
    try:
        body = response.json()
    except ValueError:
        return
    if isinstance(body, dict) and "choices" not in body and isinstance(body.get("code"), int) and body["code"] != 200:
        raise KieError(body["code"], str(body.get("msg", ""))[:200])


def kie_down(error: BaseException) -> str:
    """A failure that keeps Kie out for the rest of the task: "kie credits" (402, no retry) or "kie key" (401)."""
    for item in _error_chain(error):
        if isinstance(item, KieError) and item.code in (401, 402):
            return "kie credits" if item.code == 402 else "kie key"
    return ""


def kie_unavailable(error: BaseException) -> str:
    """What makes a Kie model unavailable now, as said to the user ("channel paused", "maintenance",
    "code 503"), "" for another failure: maintenance (455), a 5xx code in the body or in the HTTP status."""
    for item in _error_chain(error):
        code = item.code if isinstance(item, KieError) else getattr(item, "status_code", None)
        if not isinstance(code, int) or not (code == 455 or 500 <= code < 600):
            continue
        text = f"{getattr(item, 'message', '')} {item}".lower()
        if "channel_paused" in text or "channel paused" in text:
            return "channel paused"
        return "maintenance" if code == 455 else f"code {code}"
    return ""


def _kie_wait(waited: int) -> float | None:
    """The next wait before a new attempt on an unavailable Kie model (KIE_UNAVAILABLE_WAITS, within the
    overload budget of the block), None when the model is out for the run."""
    if waited >= len(config.KIE_UNAVAILABLE_WAITS):
        return None
    try:
        return _overload_wait(config.KIE_UNAVAILABLE_WAITS[waited])
    except OverloadedTooLong:
        return None


def _error_chain(error: BaseException):
    """The error and its causes (provider errors are wrapped by the LangChain clients)."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


_KEY_REFUSED = re.compile(r"API_KEY_INVALID|API_KEY_EXPIRED|API key (?:not valid|expired)|reported as leaked"
                          r"|API_KEY_SERVICE_BLOCKED|SERVICE_DISABLED|CONSUMER_SUSPENDED", re.IGNORECASE)


def _billing(error: BaseException) -> bool:
    """HTTP 402 (payment required), or Google's words for prepaid credits at zero."""
    chain = list(_error_chain(error))
    if any(402 in (getattr(e, "code", None), getattr(e, "status_code", None)) for e in chain):
        return True
    text = " ".join(str(e) for e in chain)
    return bool(re.search(r"prepayment credits are depleted|payment required", text, re.IGNORECASE)
                or re.search(r"\b402\b", text) and "RESOURCE_EXHAUSTED" in text)


def gemini_down(error: BaseException) -> str:
    """A failure that concerns every Gemini model, not this one only: "billing" (prepaid credits of the
    project used up: no retry, no other Gemini model), "key" (Google answers 400 to an invalid key, not 401),
    "region" or "network"; "" for any other failure."""
    if _billing(error):
        return "billing"
    chain = list(_error_chain(error))
    if any(isinstance(e, ModelAuthenticationError) for e in chain):
        return "key"
    # The words are read in an answer 400 or 403 of Google only, never in an error that quotes a web page
    refused = " ".join(str(e) for e in chain if getattr(e, "code", None) in (400, 403))
    if _KEY_REFUSED.search(refused):
        return "key"
    if "location is not supported" in refused:
        return "region"
    if any(isinstance(e, (ConnectionError, ModelConnectionError)) or type(e).__name__ in ("ConnectError", "ConnectTimeout")
           for e in chain):
        return "network"
    return ""


def _quota_ids(error: BaseException) -> list[str]:
    """quotaId values of a Google 429 (structured details first, then the error text)."""
    ids = []
    for item in _error_chain(error):
        details = getattr(item, "details", None)
        if isinstance(details, dict):
            for detail in details.get("error", {}).get("details", []):
                ids += [v.get("quotaId", "") for v in detail.get("violations", []) if isinstance(v, dict)]
    return ids or re.findall(r"""['"]quotaId['"]\s*:\s*['"]([^'"]+)""", str(error))


def _retry_delay(error: BaseException) -> float | None:
    """Seconds to wait as given by the error: Google RetryInfo.retryDelay, or an HTTP Retry-After header."""
    for item in _error_chain(error):
        details = getattr(item, "details", None)
        if isinstance(details, dict):
            for detail in details.get("error", {}).get("details", []):
                if delay := re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay", ""))):
                    return float(delay.group(1))
        response = getattr(item, "response", None)
        header = getattr(getattr(response, "headers", None), "get", lambda name: None)("retry-after")
        if header and re.fullmatch(r"\d+(?:\.\d+)?", header.strip()):
            return float(header)
    if found := re.search(r"""['"]retryDelay['"]\s*:\s*['"](\d+(?:\.\d+)?)s""", str(error)):
        return float(found.group(1))
    return None


def classify_failure(error: BaseException) -> tuple[FailureKind, float | None]:
    """What a failed call means for the model, and the delay to wait when it says so.

    per_minute: wait, then the same model again. daily: quota spent for the day (or month), skip
    the model for the run (only when the error says so). auth: key or model refused (401, 403), skip.
    billing: payment required (402, prepaid credits used up), skip (for Gemini: every model, gemini_down). unknown_quota: a 429 that cannot be read, waited for as
    a per-minute limit (when it lasts, the next model takes this call only). overloaded: 503 or 504
    (model busy, deadline expired): the next model takes this call; when every cloud model of the chain
    is overloaded, the call waits and tries them again (_cloud_rounds). other: client timeout, bad
    answer... the next model takes this call only.
    """
    if _billing(error):
        return "billing", None
    if any(isinstance(e, (ModelAuthenticationError, ModelPermissionDeniedError)) for e in _error_chain(error)):
        return "auth", None
    text = " ".join(str(e) for e in _error_chain(error))
    if (any({503, 504} & {getattr(e, "code", None), getattr(e, "status_code", None)} for e in _error_chain(error))
            or re.search(r"\b50[34]\b|UNAVAILABLE|DEADLINE_EXCEEDED", text)):
        return "overloaded", None
    rate_limited = (any(isinstance(e, ModelRateLimitError) for e in _error_chain(error))
                    or any(getattr(e, "code", None) == 429 for e in _error_chain(error))
                    or "RESOURCE_EXHAUSTED" in text or re.search(r"\b429\b", text) is not None)
    if not rate_limited:
        return "other", None
    ids = " ".join(_quota_ids(error))
    lowered = text.lower()
    if re.search(r"PerDay|PerMonth", ids) or re.search(r"per day|daily|per month|monthly", lowered):
        return "daily", None
    if re.search(r"PerMinute|PerSecond", ids) or re.search(r"per minute|per second|rate limit", lowered):
        return "per_minute", _retry_delay(error)
    return "unknown_quota", _retry_delay(error)


def _error_label(error: BaseException) -> str:
    """Short name of a failure for the attempt lines: the HTTP code when there is one, else the type."""
    for item in _error_chain(error):
        for name in ("code", "status_code"):
            code = getattr(item, name, None)
            if isinstance(code, int) and 400 <= code < 600:
                return str(code)
    found = re.search(r"\b([45]\d\d)\b", str(error))
    return found.group(1) if found else type(error).__name__


def _guarded(name: str, runnable: Runnable) -> Runnable:
    """One model of the chain, with the rate-limit policy of classify_failure(). A failure that concerns
    every Gemini model (gemini_down) skips them all for the rest of the task: at once for a refused key,
    after one new attempt for the network."""
    shown = name.split(":", 1)[-1]
    provider, _, model = name.partition(":")

    def call(value, config):                        # config: the one of the runnable (settings: job_watch.config)
        attempts, waited = 0, 0.0                   # network attempts; seconds waited for rate limits
        kie_waits = 0                               # waits of a Kie model unavailable
        log = _attempt_log.get()
        while True:
            stopping.check()                        # stop now: no new request
            with _calls_lock:
                cause = _skip_cause(name)
                if cause and cause != "kie waits":      # Kie behind free models that answer: not a skip
                    _calls[f"{name} skipped"] += 1
            if cause:
                if log and cause != "kie waits":
                    log(f"{shown} skipped ({cause} for this run)")
                raise ModelSkipped(f"{name} unavailable for this run ({cause})")
            if log:
                log(f"trying {shown}...")
            if provider == "gemini":
                _space(model)                       # paced: its turn (stop now ends the wait)
                stopping.check()
                quota.using(model)                  # the model "used now", shown by the app
            elif provider in settings.LOCAL_PROVIDERS:
                local_takes_over(model)
            start = time.monotonic()
            try:
                result = runnable.invoke(value, config)
            except Exception as error:
                if (seen := _failures_seen.get()) is not None:
                    seen.append((name, error))
                kind, delay = classify_failure(error)
                took = f"after {time.monotonic() - start:.0f}s"
                if provider == "kie" and (down := kie_down(error)):
                    with _calls_lock:
                        _unavailable[ALL_KIE] = down    # no new attempt: no credit, or the key refused (one account)
                    status("kie down", cause=cause_text(down))
                    raise
                if provider == "kie" and (why := kie_unavailable(error)):
                    # Waited here, not by the overload rounds of Gemini: then the next Kie model
                    if (wait := _kie_wait(kie_waits)) is not None:
                        kie_waits += 1
                        with _calls_lock:
                            _calls[f"{name} waited"] += 1
                        if log:
                            log(f"{shown} unavailable ({why}), waiting {_waiting_time(wait)}")
                        _sleep(wait)
                        continue
                    with _calls_lock:
                        _unavailable[name] = "kie unavailable"
                    status("kie unavailable", model=shown, why=why)
                    raise
                if (failures := _round.get()) is not None:
                    failures.append(kind)
                down = gemini_down(error) if provider == "gemini" else ""
                if down == "network" and attempts < 1:
                    attempts += 1
                    if log:
                        log(f"{shown} not reachable ({_error_label(error)}), new attempt in {NETWORK_WAIT}s")
                    _sleep(NETWORK_WAIT)
                    continue
                if down:
                    gemini_off(down)
                    if log:
                        log(f"{shown} failed ({cause_text(down)}) {took}: no Gemini model for this run")
                    raise
                wait = RATE_LIMIT_DEFAULT_WAIT if delay is None else delay
                lasted = waited + wait > RATE_LIMIT_TOTAL_WAIT
                if kind in ("daily", "auth", "billing"):
                    with _calls_lock:
                        _unavailable[name] = kind
                if (kind in ("daily", "auth", "billing", "overloaded", "other") or name in _unavailable
                        or lasted or wait > RATE_LIMIT_MAX_WAIT):
                    if log:
                        log(f"{shown} failed ({_error_label(error)}) {took}, next model")
                    raise
                waited += wait
                with _calls_lock:
                    _calls[f"{name} waited"] += 1
                if log:
                    log(f"{shown} rate limited ({_error_label(error)}), waiting {wait:.0f}s")
                _sleep(wait)
                continue
            if log:
                log(f"{shown} done in {time.monotonic() - start:.0f}s")
            if provider in ("gemini", "kie"):
                quota.gemini_answered()             # a cloud model answers: no local model in its place
            if isinstance(result, AIMessage):       # the model of the chain that answered (the turn lines)
                result.response_metadata[CHAIN_MODEL] = name
            return result

    return RunnableLambda(call, name=f"guarded[{name}]")


def _in_order(guarded: list[Runnable]) -> Runnable:
    return guarded[0].with_fallbacks(guarded[1:]) if len(guarded) > 1 else guarded[0]


def _waiting_time(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 60 else f"{seconds / 60:.0f} min"


def _cloud_rounds(cloud: Runnable, names: list[str]) -> Runnable:
    """The cloud models of a chain, tried again after a wait while a round fails with an overload among its
    failures (OVERLOAD_WAITS, within the overload budget of the block, if any). Any other failure of the
    round, or every model now skipped (billing...), passes on (to the local models, else the caller)."""
    def call(value, config):
        retry = 0
        while True:
            failures: list[str] = []
            token = _round.set(failures)
            try:
                return cloud.invoke(value, config)
            except Exception:
                with _calls_lock:
                    all_skipped = all(_skip_cause(name) for name in names)
                if "overloaded" not in failures or all_skipped:
                    raise
            finally:
                _round.reset(token)
            try:
                wait = _overload_wait(OVERLOAD_WAITS[min(retry, len(OVERLOAD_WAITS) - 1)])
            except OverloadedTooLong:
                if not _kie_takes_over(names):
                    raise
                continue
            retry += 1
            status("overload wait", wait=_waiting_time(wait), retry=retry)
            if log := _attempt_log.get():
                log(f"every model overloaded, waiting {_waiting_time(wait)} (retry {retry})")
            _sleep(wait)                            # stop now: Cancelled ends the wait

    return RunnableLambda(call, name="cloud_rounds")


def _kie_takes_over(names: list[str]) -> bool:
    """The overload budget is spent: when Kie is in the chain and may answer, every free Gemini model is out
    for the rest of the task, and the call goes on with Kie."""
    kie = [name for name in names if name.startswith(KIE)]
    with _calls_lock:
        if ALL_GEMINI in _unavailable or ALL_KIE in _unavailable or all(name in _unavailable for name in kie):
            return False
        if quota.kie_today()["usd"] >= config.KIE_DAILY_BUDGET_USD:
            return False
        _unavailable[ALL_GEMINI] = "overload"
    status("kie takes over")
    return True


def _chain(runnables: list) -> Runnable:
    """Models in order, each with the rate-limit policy, with fallbacks to the next ones. The cloud models
    come first and wait together when they are all overloaded; the local models follow."""
    names = [name for name, _ in runnables if name.partition(":")[0] not in settings.LOCAL_PROVIDERS]
    cloud = [_guarded(name, r) for name, r in runnables if name in names]
    local = [_guarded(name, r) for name, r in runnables if name not in names]
    if not cloud:
        return _in_order(local)
    rounds = _cloud_rounds(_in_order(cloud), names)
    return rounds.with_fallbacks([_in_order(local)]) if local else rounds


def model_calls() -> dict[str, int]:
    """Calls answered and failed per model since the start of the process (a copy)."""
    with _calls_lock:
        return dict(_calls)


def local_answered(before: dict[str, int]) -> str:
    """The local model that answered a call since an earlier model_calls() snapshot, "" when none did."""
    return next((name for name in calls_since(before) if " " not in name and is_local(name)), "")


def calls_line(before: dict[str, int]) -> str:
    """The calls of a run per model, for its log: "LLM calls: gemini:a 40 (2 failed), ollama:b 3"."""
    calls = calls_since(before)
    names = list(dict.fromkeys(name.split(" ")[0] for name in calls))
    parts = []
    for name in names:
        extra = ", ".join(f"{calls[f'{name} {what}']} {what}" for what in ("failed", "waited", "skipped")
                          if f"{name} {what}" in calls)
        parts.append(f"{name} {calls.get(name, 0)}" + (f" ({extra})" if extra else ""))
    return "LLM calls: " + (", ".join(parts) or "none")


def token_usage() -> dict[str, int]:
    """Tokens of the answers per model since the start of the process (a copy): "provider:model in" / "out"."""
    with _calls_lock:
        return dict(_tokens)


def usage_line(before: dict[str, int]) -> str:
    """The tokens of a run, and what Kie cost: "tokens: in 120400, out 8300; Kie cost 0.0123 USD (today 0.42 /
    cap 1.00)" (no Kie part when Kie is not configured)."""
    now = token_usage()
    spent = {key: now[key] - before.get(key, 0) for key in now}
    total_in = sum(n for key, n in spent.items() if key.endswith(" in"))
    total_out = sum(n for key, n in spent.items() if key.endswith(" out"))
    line = f"tokens: in {total_in}, out {total_out}"
    if kie_configured():
        kie_in = sum(n for key, n in spent.items() if key.startswith(KIE) and key.endswith(" in"))
        kie_out = sum(n for key, n in spent.items() if key.startswith(KIE) and key.endswith(" out"))
        line += (f"; Kie cost {kie_cost(kie_in, kie_out):.4f} USD (today {quota.kie_today()['usd']:.2f} / "
                 f"cap {config.KIE_DAILY_BUDGET_USD:.2f})")
    return line


def calls_since(before: dict[str, int]) -> dict[str, int]:
    """Calls per model made since an earlier model_calls() snapshot."""
    now = model_calls()
    return {name: count - before.get(name, 0) for name, count in sorted(now.items())
            if count - before.get(name, 0)}


def _client(provider: str, model: str, think: bool | None = None, max_tokens: int | None = None,
            timeout: float | None = None, temperature: float | None = None, seed: int | None = None,
            num_ctx: int | None = None):
    """think: reasoning of a local model (None: config.PUBLIC_THINK). max_tokens: limit of the
    generated tokens of a local model, reasoning included (None: no limit). timeout: seconds per
    request of a cloud model (None: the provider's default). temperature, seed: sampling of the
    answer (None: the defaults, 0 and config.OLLAMA_SEED for a local model); a new attempt after a
    refused answer raises the temperature and changes the seed, else it gives the same answer.
    num_ctx: context size of a local model in tokens (None: config.OLLAMA_NUM_CTX)."""
    counter = [_CallCounter(f"{provider}:{model}")]
    if provider == "gemini":
        extra = {} if temperature is None else {"temperature": temperature}
        return ChatGoogleGenerativeAI(model=model, google_api_key=os.environ["GEMINI_API_KEY"],
                                      timeout=timeout or GEMINI_TIMEOUT, max_retries=1, callbacks=counter, **extra)
    if provider == "kie":
        from langchain_openai import ChatOpenAI     # installed with job-watch; imported only when Kie is used
        extra = {} if temperature is None else {"temperature": temperature}
        return ChatOpenAI(model=model, base_url=config.KIE_BASE_URLS[model], api_key=os.environ["KIE_API_KEY"].strip(),
                          timeout=timeout or config.KIE_TIMEOUT, max_retries=0, callbacks=counter,
                          http_client=httpx.Client(event_hooks={"response": [_kie_answer_code]}), **extra)
    if provider == "ollama":
        # Reasoning off by default (config.PUBLIC_THINK): slower, and not always compatible with structured output
        think = config.PUBLIC_THINK if think is None else think
        # Temperature 0 and a fixed seed: the same prompt gives the same answer as far as the GPU allows
        return ChatOllama(model=model, num_ctx=num_ctx or config.OLLAMA_NUM_CTX, temperature=temperature or 0,
                          seed=config.OLLAMA_SEED if seed is None else seed,
                          reasoning=think, num_predict=max_tokens, client_kwargs={"timeout": OLLAMA_TIMEOUT},
                          callbacks=counter)
    raise ValueError(f"Unknown LLM provider: {provider}")


def llm_chain(chain: list[tuple[str, str, bool]] | None = None) -> list[tuple[str, str]]:
    """Enabled models of a chain (config.PUBLIC_CHAIN by default), or only one provider when LLM_ONLY
    is set (e.g. LLM_ONLY=ollama)."""
    only = os.environ.get("LLM_ONLY")
    found = [(p, m) for p, m, enabled in (config.PUBLIC_CHAIN if chain is None else chain)
             if enabled and (not only or p == only) and (p != "kie" or kie_configured())]
    if not found:
        raise ValueError(f"No model left in the chain for LLM_ONLY={only}")
    return found


def cloud_models(chain: list[tuple[str, str, bool]] | None = None) -> tuple[tuple[str, str], ...]:
    """The cloud models of a chain (config.PUBLIC_CHAIN by default), as llm_chain gives them (enabled,
    LLM_ONLY applied), in their order: the part of a chain tried before its local fallback."""
    return tuple((p, m) for p, m in llm_chain(chain) if p not in config.LOCAL_PROVIDERS)


def only_local_left(chain: list[tuple[str, str, bool]] | None = None) -> bool:
    """True when every cloud model of the chain (config.PUBLIC_CHAIN by default) is skipped for the
    rest of the task (no key, key refused, daily quota spent...): only local models can still answer."""
    with _calls_lock:
        return all(_skip_cause(f"{p}:{m}") for p, m in cloud_models(chain))


def _local_by_choice(chain: list[tuple[str, str, bool]] | None) -> bool:
    """A chain with no cloud model enabled in the settings: the local model replaces nothing."""
    return all(p in config.LOCAL_PROVIDERS for p, _, enabled in (config.PUBLIC_CHAIN if chain is None else chain) if enabled)


def local_only_cause(chain: list[tuple[str, str, bool]] | None = None) -> str:
    """Why only local models are left, as said to the user ("Gemini key refused"), "" while a cloud
    model can still answer."""
    if _local_by_choice(chain):
        return "no Gemini model enabled"
    with _calls_lock:
        causes = {f"{p}:{m}": _skip_cause(f"{p}:{m}") for p, m in cloud_models(chain)}
    if not causes:
        return f"LLM_ONLY={os.environ.get('LLM_ONLY')} is set"
    if not all(causes.values()):
        return ""
    models: dict[str, list[str]] = {}
    for name, cause in causes.items():
        models.setdefault(cause, []).append(name.partition(":")[2].removeprefix("gemini-"))
    # The models named for a daily quota only: the one cause a model has alone, and that the user can check
    return ", ".join(cause_text(cause) + (f" ({', '.join(names)})" if cause == "daily" else "")
                     for cause, names in models.items())


OVERLOADED_TOO_LONG = "Gemini overloaded for a long time, run again later"


def special_stop(stopped: str) -> str:
    """The whole stop line of a collection for the causes that need their own words ("" for the others):
    Kie, the paid relay, out (its budget of today, its credits), billing (check the project, not
    continue_local), a long overload (run again later)."""
    if CAUSES["kie budget"] in stopped:
        return f"Stopped: {cause_text('kie budget')}."
    if CAUSES["kie credits"] in stopped:
        return f"Stopped: {CAUSES['kie credits']}. Add credits at kie.ai, or wait for the free quotas."
    if CAUSES["kie key"] in stopped:
        return f"Stopped: {CAUSES['kie key']}. Check KIE_API_KEY in .env."
    if CAUSES["kie unavailable"] in stopped:
        return f"Stopped: {CAUSES['kie unavailable']} (every Kie model), run again later."
    if stopped.startswith(BILLING):
        return f"Stopped: {BILLING}. Check the project billing in AI Studio."
    if stopped == OVERLOADED_TOO_LONG:
        return f"Stopped: {OVERLOADED_TOO_LONG}."
    return ""


def stop_cause() -> str:
    """Why a collection stops here: only local models are left, and none may decide ("" to go on)."""
    cause = local_only_cause()
    if not cause or local_decides():
        return ""
    if _local_allowed:
        cause += "; local model not measured, not used"
    return cause


_told: set[str] = set()         # causes of the local model already written in the log of this task


def local_takes_over(model: str, chain: list[tuple[str, str, bool]] | None = None) -> None:
    """The local model answers a call on public data in place of Gemini: kept for the app (quota.local_now)
    and written once per cause in the log of the run. Nothing for a chain of local models only."""
    if _local_by_choice(chain):
        return
    why = local_only_cause(chain) or "no Gemini model answered this call"
    quota.using_local(model, why)
    if why not in _told:
        _told.add(why)
        if why.startswith(BILLING):
            status("billing")
        else:
            status("local model", model=model, why=why)


@cache
def structured_llm(schema, models: tuple[tuple[str, str], ...] | None = None, timeout: float | None = None,
                   temperature: float | None = None):
    """Models of the chain (or the given models), each returning the Pydantic schema, tried in
    order with the rate-limit policy. timeout: seconds per request of the cloud models (None: default).
    temperature: None for the default of each provider."""
    options = {k: v for k, v in (("timeout", timeout), ("temperature", temperature)) if v is not None}
    def structured(provider: str) -> Callable:
        if provider == "kie":
            # Kie documents function calling, not response_format: the schema goes as a tool. An answer
            # without the tool call is parsed as None, without an error: a failure of the model, said and
            # passed to the next one
            return lambda client: (client.with_structured_output(schema, method="function_calling")
                                   | RunnableLambda(_answered))
        return lambda client: client.with_structured_output(schema)
    return _chain([(f"{provider}:{model}", _built(provider, model, options, structured(provider)))
                   for provider, model in (llm_chain() if models is None else models)])


def _built(provider: str, model: str, options: dict, use: Callable) -> Runnable:
    """The client of one model of a chain, ready to call. Without a Gemini key its client cannot even be
    built: a stand-in, that _guarded never calls (the model is skipped), keeps the rest of the chain."""
    if _skip_cause(f"{provider}:{model}") == "no key":
        def no_client(value):
            raise ModelSkipped(f"{provider}:{model}: no key when the chain was built")
        return RunnableLambda(no_client)
    return use(_client(provider, model, **options))


def plain_tool_history(messages: list[BaseMessage]) -> list[BaseMessage]:
    """The tool calls and tool results of a conversation as plain text (Kie: its OpenAI endpoint takes neither
    an assistant message with tool calls, sent with a null content, nor a tool message): a tool call becomes
    "I call the tool observe({})." said by the assistant, a tool result "Result of observe: ..." said by the
    user. The tools stay bound: the new answer is still a tool call."""
    plain = []
    for message in messages:
        if isinstance(message, AIMessage) and message.tool_calls:
            said = " ".join(f"I call the tool {call['name']}({call['args']})." for call in message.tool_calls)
            text = message.content if isinstance(message.content, str) else ""
            plain.append(AIMessage(content=f"{text}\n{said}".strip()))
        elif isinstance(message, ToolMessage):
            plain.append(HumanMessage(content=f"Result of {message.name or 'the tool'}:\n{message.content}"))
        else:
            plain.append(message)
    return plain


@cache
def tool_llm(tools: tuple, models: tuple[tuple[str, str], ...] | None = None):
    """Models of the chain (or the given models), each bound to the given tools, tried in order.

    Binding is done per model before the fallbacks are chained: a fallback model receives
    the same tool schemas. The answer is an AIMessage; its tool_calls are requests only.
    Kie gets the tool history as plain text (plain_tool_history).
    """
    def bound(provider: str) -> Callable:
        if provider == "kie":
            return lambda client: RunnableLambda(plain_tool_history) | client.bind_tools(list(tools))
        return lambda client: client.bind_tools(list(tools))
    return _chain([(f"{provider}:{model}", _built(provider, model, {}, bound(provider)))
                   for provider, model in (llm_chain() if models is None else models)])


# ---------- local models only (personal data) ----------

class CloudModelRefused(SystemExit):
    """A chain meant for personal data names a cloud model: the program stops."""


# Ollama also serves models run on ollama.com ("gpt-oss:120b-cloud", "qwen3-coder:480b-cloud"): named
# like local ones, but the prompt leaves the machine. A "cloud" part in the name is refused.
_OLLAMA_CLOUD = re.compile(r"(^|[:\-])cloud($|[:\-])", re.IGNORECASE)


def runs_in_the_cloud(provider: str, model: str) -> bool:
    return provider not in config.LOCAL_PROVIDERS or bool(_OLLAMA_CLOUD.search(model))


def local_models(chain: list[tuple[str, str, bool]]) -> tuple[tuple[str, str], ...]:
    """Enabled models of a chain for personal data. Any cloud model in it, enabled or not, stops the
    program: personal data never goes to a cloud model, not even by a fallback or a later toggle.
    An Ollama model run on ollama.com (a "cloud" part in its name) is a cloud model."""
    cloud = [f"{p}:{m}" for p, m, _ in chain if runs_in_the_cloud(p, m)]
    if cloud:
        raise CloudModelRefused(f"MATCH_CHAIN and LETTER_LOCAL_CHAIN may only hold local models ({', '.join(sorted(config.LOCAL_PROVIDERS))}),"
                                f" found: {', '.join(cloud)}. Personal data never goes to a cloud model.")
    models = tuple((p, m) for p, m, enabled in chain if enabled)
    if not models:
        raise CloudModelRefused("this chain for personal data has no enabled local model")
    return models


def _installed_models() -> list:
    """Models of the local Ollama server (name, size on disk)."""
    import ollama
    return [(m.model, m.size) for m in ollama.list().models]


def installed_local_model(name: str) -> str:
    """The full name of a model installed on the local Ollama server ("gemma4:12b"; "qwen3" for
    "qwen3:latest"). A model run on ollama.com stops the program (CloudModelRefused); a name that
    is not installed, or an unreachable server, stops it with the list of the installed ones."""
    if runs_in_the_cloud("ollama", name):
        raise CloudModelRefused(f"{name}: an Ollama cloud model (run on ollama.com), not a local one. "
                                f"Personal data never goes to a cloud model.")
    try:
        installed = _installed_models()
    except Exception as error:          # server down, connection refused
        raise SystemExit(f"Ollama is not reachable ({type(error).__name__}): start it to use {name}") from None
    for model, size in installed:
        if model in (name, f"{name}:latest") and size and not runs_in_the_cloud("ollama", model):
            return model
    names = ", ".join(model for model, size in installed if size and not runs_in_the_cloud("ollama", model))
    raise SystemExit(f"{name} is not a model installed on the local Ollama server (installed: {names or 'none'}; "
                     f"'ollama pull {name}' first)")


class LocalCallFailed(Exception):
    """A local call that gave no usable answer: reason "timeout", "too long", "error (...)", or what to
    run when Ollama is down or the model is not installed."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _ollama_problem(error: Exception, model: str) -> str:
    """What to do when Ollama is not running or the model is not installed, "" for any other error."""
    chain = list(_error_chain(error))
    if any(isinstance(e, ConnectionError) or type(e).__name__ == "ConnectError" for e in chain):
        return "Ollama is not running, run: ollama serve"
    if any(type(e).__name__ == "ResponseError" and getattr(e, "status_code", None) == 404 for e in chain):
        return f"{model} is not installed, run: ollama pull {model}"
    return ""


_monotonic = time.monotonic     # replaced in tests


def local_call(messages: list, max_tokens: int, timeout: float, think: bool = False,
               schema: type | None = None, chain: list[tuple[str, str, bool]] | None = None,
               temperature: float | None = None, seed: int | None = None, num_ctx: int | None = None) -> tuple[str, str]:
    """Text of the answer of the first local model of the chain that answers, and its name.

    chain: config.MATCH_CHAIN by default (personal data); a task on public data passes the local
    models of PUBLIC_CHAIN. Either one goes through local_models(): a cloud model stops the program.

    The answer is read as a stream, against a deadline checked at every piece: the timeout of the
    HTTP client only counts the time between two pieces, so a model that keeps reasoning never hit
    it. Past the deadline the stream is closed (Ollama stops generating) and the call fails with
    "timeout"; an answer cut by max_tokens (reasoning included) fails with "too long". Both end the
    call: the next model would take as long. Other errors pass to the next model of the chain.
    schema: a Pydantic model whose JSON schema constrains the answer (the caller validates it).
    temperature, seed: None for 0 and config.OLLAMA_SEED (the same prompt gives the same answer).
    num_ctx: context size in tokens, None for config.OLLAMA_NUM_CTX.
    """
    failure = LocalCallFailed("error (no model)")
    for provider, model in local_models(config.MATCH_CHAIN if chain is None else chain):
        name = f"{provider}:{model}"
        options = {"format": schema.model_json_schema()} if schema else {}
        deadline = _monotonic() + timeout
        parts, done_reason, stream = [], None, None
        try:
            sampling = {k: v for k, v in (("temperature", temperature), ("seed", seed), ("num_ctx", num_ctx))
                        if v is not None}
            stream = _client(provider, model, think, max_tokens, **sampling).stream(messages, **options)
            for chunk in stream:
                stopping.check()            # stop now: the stream closed below stops Ollama
                if isinstance(chunk.content, str):
                    parts.append(chunk.content)
                done_reason = (chunk.response_metadata or {}).get("done_reason") or done_reason
                if _monotonic() > deadline:
                    raise LocalCallFailed("timeout")
        except LocalCallFailed:
            raise
        except Exception as error:      # any provider error; the type is kept so bugs stay visible
            failure = LocalCallFailed(_ollama_problem(error, model) or f"error ({type(error).__name__})")
            continue
        finally:
            if stream is not None and hasattr(stream, "close"):
                stream.close()
        if done_reason == "length":
            raise LocalCallFailed("too long")
        return "".join(parts), name        # counted by the client's _CallCounter
    raise failure


def call_with_retry(func, *args, attempts: int = 2, wait_seconds: int = 5):
    """Call an LLM function, with one short retry. Return None if every model keeps failing:
    the caller then retries later instead of waiting. The error said is the last real failure of a
    model (not the skip of a model out for the run); no new attempt when every model called or
    skipped is now out for the run."""
    for attempt in range(1, attempts + 1):
        before, seen = model_calls(), []
        token = _failures_seen.set(seen)
        try:
            return func(*args)
        except Exception as error:   # any provider error; the type is printed so bugs stay visible
            name, failure = seen[-1] if seen else ("", error)
            again = attempt < attempts and _worth_retrying(calls_since(before))
            say(f"          LLM error (all models), attempt {attempt}/{attempts}: "
                f"{name + ' ' if name else ''}{type(failure).__name__}: {str(failure)[:80]}"
                + ("" if again or attempt == attempts else "; every model is out for this run, no new attempt"))
            if not again:
                break
            stopping.sleep(wait_seconds)
        finally:
            _failures_seen.reset(token)
    return None


def _worth_retrying(calls: dict[str, int]) -> bool:
    """A new attempt may get an answer: no model of the chain recorded (not a chain of models), or one of the
    models called or skipped still not out for the run."""
    names = {key.split(" ")[0] for key in calls}
    if not names:
        return True
    with _calls_lock:
        return any(not _skip_cause(name) for name in names)