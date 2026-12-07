"""Calls counted per model of the chain, with fake chat models (no network)."""
import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from job_watch import llm


def test_calls_are_counted_per_model_through_fallbacks():
    failing = FakeListChatModel(responses=[], callbacks=[llm._CallCounter("fake:cloud")])
    local = FakeListChatModel(responses=["a", "b"], callbacks=[llm._CallCounter("fake:local")])
    chain = failing.with_fallbacks([local])
    before = llm.model_calls()
    chain.invoke("x")
    chain.invoke("y")
    assert llm.calls_since(before) == {"fake:cloud failed": 2, "fake:local": 2}
    assert llm.calls_since(llm.model_calls()) == {}


# ---------- rate limits and quotas ----------

import httpx
from google.genai.errors import ClientError
from langchain_google_genai.chat_models import GoogleRateLimitError
from langchain_core.exceptions import ModelAuthenticationError, ModelRateLimitError


def google_429(quota_id: str, retry_delay: str | None = "41s"):
    """A Gemini 429 as langchain_google_genai raises it: the google-genai ClientError as cause."""
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaMetric": "generate_content_free_tier_requests", "quotaId": quota_id}]}]
    if retry_delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay})
    cause = ClientError(429, {"error": {"code": 429, "message": "You exceeded your current quota.",
                                        "status": "RESOURCE_EXHAUSTED", "details": details}})
    error = GoogleRateLimitError(f"Error calling model 'gemini-x' (RESOURCE_EXHAUSTED): {cause}")
    error.__cause__ = cause
    return error


class HttpRateLimitError(httpx.HTTPStatusError, ModelRateLimitError):
    """A 429 as a provider client raises it: an HTTP error that is also LangChain's rate limit error."""


class HttpAuthenticationError(httpx.HTTPStatusError, ModelAuthenticationError):
    """A 401 as a provider client raises it."""


def http_error(error_type, status: int, body: str, headers: dict | None = None):
    request = httpx.Request("POST", "https://api.example/v1/chat/completions")
    response = httpx.Response(status, headers=headers or {}, text=body, request=request)
    return error_type(f"Error response {status} while fetching {request.url}: {body}", request=request,
                      response=response)


@pytest.mark.parametrize("error, expected", [
    (google_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), ("per_minute", 41.0)),
    (google_429("GenerateContentInputTokensPerModelPerMinute-FreeTier", None), ("per_minute", None)),
    (google_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"), ("daily", None)),
    (RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'details': [{'quotaId': 'GenerateRequestsPerDayPerProject'}]}}"),
     ("daily", None)),                                                       # text only, no structure
    (RuntimeError("429 RESOURCE_EXHAUSTED. {'quotaId': 'SomethingPerMinute', 'retryDelay': '7s'}"), ("per_minute", 7.0)),
    (http_error(HttpRateLimitError, 429, '{"message":"Requests rate limit exceeded"}', {"retry-after": "2"}),
     ("per_minute", 2.0)),
    (http_error(HttpRateLimitError, 429, '{"message":"Too many requests"}'), ("unknown_quota", None)),
    (http_error(HttpAuthenticationError, 401, '{"message":"Unauthorized"}'), ("auth", None)),
    (http_error(httpx.HTTPStatusError, 402, '{"message":"Payment Required"}'), ("billing", None)),
    (RuntimeError("402 RESOURCE_EXHAUSTED. Your prepayment credits are depleted."), ("billing", None)),
    (RuntimeError("Error response 402 while fetching https://api.example/v1/chat"), ("other", None)),
    (TimeoutError("read timed out"), ("other", None)),
])
def test_classify_failure(error, expected):
    assert llm.classify_failure(error) == expected


class Failing(FakeListChatModel):
    """Raises the next error of the list, then answers like FakeListChatModel."""
    errors: list = []

    def _call(self, *args, **kwargs):
        if self.errors:
            raise self.errors.pop(0)
        return super()._call(*args, **kwargs)


@pytest.fixture
def policy(monkeypatch):
    waits = []
    monkeypatch.setattr(llm, "_unavailable", {})
    monkeypatch.setattr(llm, "_sleep", waits.append)
    return waits


def chain_of(cloud_errors, name="fake:cloud"):
    cloud = Failing(responses=["cloud"] * 5, errors=list(cloud_errors), callbacks=[llm._CallCounter(name)])
    local = FakeListChatModel(responses=["local"] * 5, callbacks=[llm._CallCounter(f"{name}-local")])
    return llm._chain([(name, cloud), (f"{name}-local", local)])


def test_a_per_minute_limit_waits_then_retries_the_same_model(policy):
    chain = chain_of([google_429("RequestsPerMinute"), google_429("RequestsPerMinute", "3s")], "fake:minute")
    assert chain.invoke("x").content == "cloud"          # still the cloud model, after two waits
    assert policy == [41.0, 3.0]
    assert "fake:minute" not in llm._unavailable


def test_a_per_minute_limit_without_delay_waits_one_minute_as_long_as_needed(policy):
    chain = chain_of([google_429("RequestsPerMinute", None)] * 3, "fake:minute")
    assert chain.invoke("x").content == "cloud"          # three minute windows: still the same model
    assert policy == [60, 60, 60] and not llm.only_local_left([("fake", "minute", True)])


def test_a_per_minute_limit_that_lasts_goes_to_the_next_model_for_this_call_only(policy):
    chain = chain_of([google_429("RequestsPerMinute", None)] * 4, "fake:busy")
    assert chain.invoke("x").content == "local"          # past RATE_LIMIT_TOTAL_WAIT
    assert chain.invoke("y").content == "cloud"          # not skipped for the run
    assert policy == [60, 60, 60] and "fake:busy" not in llm._unavailable


def test_a_long_retry_delay_is_not_waited_for(policy):
    chain = chain_of([google_429("RequestsPerMinute", "300s")], "fake:long")
    assert chain.invoke("x").content == "local" and policy == []
    assert chain.invoke("y").content == "cloud"


def test_a_daily_quota_skips_the_model_for_the_run(policy):
    chain = chain_of([google_429("RequestsPerDay")], "fake:daily")
    before = llm.model_calls()
    assert [chain.invoke(v).content for v in "xyz"] == ["local", "local", "local"]
    assert policy == [] and llm._unavailable["fake:daily"] == "daily"
    assert llm.calls_since(before) == {"fake:daily failed": 1, "fake:daily skipped": 2, "fake:daily-local": 3}


def test_an_unreadable_429_is_waited_for_like_a_per_minute_limit(policy):
    unreadable = http_error(HttpRateLimitError, 429, '{"message":"Too many requests"}')
    chain = chain_of([unreadable, unreadable], "fake:unknown")
    assert chain.invoke("x").content == "cloud"          # a minute window passed: never a stop
    assert policy == [60, 60] and "fake:unknown" not in llm._unavailable


def test_an_unreadable_429_that_lasts_goes_to_the_next_model_for_this_call_only(policy):
    unreadable = http_error(HttpRateLimitError, 429, '{"message":"Too many requests"}')
    chain = chain_of([unreadable] * 4, "fake:unknown")
    assert chain.invoke("x").content == "local" and chain.invoke("y").content == "cloud"
    assert policy == [60, 60, 60] and "fake:unknown" not in llm._unavailable


def test_the_requests_are_spaced_only_when_paced(policy, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(llm, "_clock", lambda: now[0])
    monkeypatch.setattr(llm, "_next_request", {})
    monkeypatch.setattr(llm.config, "GEMINI_MINUTE_LIMITS", {"lite": 15})
    llm._space("lite")
    assert policy == []                                  # not paced: no wait
    with llm.paced():
        for _ in range(3):
            llm._space("lite")                           # 60 / 15 = 4 s apart
        llm._space("other")                              # its own turn, GEMINI_MINUTE_DEFAULT (5): 12 s
        llm._space("other")
        now[0] = 200.0                                   # later: the turn has passed, no wait
        llm._space("lite")
    assert policy == [4.0, 8.0, 12.0] and llm._paced == 0


def test_a_refused_key_skips_the_model_without_waiting(policy):
    chain = chain_of([http_error(HttpAuthenticationError, 401, "Unauthorized")], "fake:auth")
    assert chain.invoke("x").content == "local" and chain.invoke("y").content == "local"
    assert policy == [] and llm._unavailable["fake:auth"] == "auth"


def test_other_errors_do_not_skip_the_model(policy):
    chain = chain_of([TimeoutError("read timed out")] * 2, "fake:slow")
    assert chain.invoke("x").content == "local" and chain.invoke("y").content == "local"
    assert chain.invoke("z").content == "cloud" and policy == []


def test_one_chain_in_order_without_disabled_models(monkeypatch):
    monkeypatch.delenv("LLM_ONLY", raising=False)
    monkeypatch.setattr(llm.config, "PUBLIC_CHAIN", [("gemini", "a", True), ("gemini", "gemma", False),
                                                    ("gemini", "b", True), ("ollama", "q", True)])
    assert llm.llm_chain() == [("gemini", "a"), ("gemini", "b"), ("ollama", "q")]
    monkeypatch.setenv("LLM_ONLY", "ollama")
    assert llm.llm_chain() == [("ollama", "q")]


def test_the_default_chain_holds_no_paid_or_unchecked_model():
    from job_watch import config
    enabled = {f"{p}:{m}" for p, m, on in config.PUBLIC_CHAIN if on}
    assert "gemini:gemma-4-31b-it" not in enabled
    assert not any("2.5" in name for name in enabled)                       # end of life
    assert config.PUBLIC_CHAIN[-1][0] in config.LOCAL_PROVIDERS               # local model last


def test_only_local_left_once_every_cloud_model_is_skipped(monkeypatch):
    monkeypatch.delenv("LLM_ONLY", raising=False)
    monkeypatch.setattr(llm.config, "PUBLIC_CHAIN", [("gemini", "a", True), ("gemini", "off", False),
                                                    ("ollama", "q", True)])
    monkeypatch.setattr(llm, "_unavailable", {})
    assert not llm.only_local_left()
    llm._unavailable["gemini:a"] = "daily"
    assert llm.only_local_left()                                           # a disabled model does not count


@pytest.mark.parametrize("error", [RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired"),
                                   RuntimeError("503 UNAVAILABLE. high demand")])
def test_overloaded_errors_are_classified(error):
    assert llm.classify_failure(error) == ("overloaded", None)


def test_an_overloaded_model_passes_the_call_to_the_next_one_and_is_never_skipped(gemini_chain, policy):
    chain = gemini_chain([RuntimeError("503 UNAVAILABLE"), RuntimeError("504 DEADLINE_EXCEEDED")])
    assert chain.invoke("x").content == "gemini:b" and chain.invoke("y").content == "gemini:b"
    assert chain.invoke("z").content == "gemini:a" and policy == []
    assert not llm._unavailable and llm.stop_cause() == ""


OVERLOADED = RuntimeError("503 UNAVAILABLE. The model is overloaded.")


def test_a_short_overload_of_every_gemini_model_is_waited_out(gemini_chain, policy, capsys):
    chain = gemini_chain([OVERLOADED], [RuntimeError("504 DEADLINE_EXCEEDED")])
    assert chain.invoke("x").content == "gemini:a"                         # not the local model
    assert policy == [30] and capsys.readouterr().out == "  Gemini overloaded, waiting 30 s (retry 1)\n"
    assert not llm.only_local_left() and llm.stop_cause() == ""


def test_a_long_overload_waits_longer_each_time_then_every_5_minutes_until_a_stop(gemini_chain, policy, capsys):
    from job_watch import stopping
    chain = gemini_chain([OVERLOADED] * 6, [OVERLOADED] * 6)
    assert chain.invoke("x").content == "gemini:a"
    assert policy == [30, 60, 120, 300, 300, 300] and llm.stop_cause() == ""
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "  Gemini overloaded, waiting 1 min (retry 2)" and out[-1] == "  Gemini overloaded, waiting 5 min (retry 6)"

    def stopped_on_the_third_wait(seconds):
        policy.append(seconds)
        if len(policy) == 9:
            raise stopping.Cancelled()                                      # x in the app, Ctrl+C in a terminal
    llm._sleep = stopped_on_the_third_wait
    chain = gemini_chain([OVERLOADED] * 9, [OVERLOADED] * 9)
    with pytest.raises(stopping.Cancelled):
        chain.invoke("y")
    assert policy[6:] == [30, 60, 120] and not llm._unavailable


def test_only_a_daily_quota_of_every_gemini_model_stops_and_the_message_names_them(gemini_chain, policy):
    chain = gemini_chain([google_429("RequestsPerDay")], [OVERLOADED])
    assert chain.invoke("x").content == "gemini:b"                         # a spent, b overloaded: the call waits
    assert policy == [30] and llm._unavailable == {"gemini:a": "daily"} and llm.stop_cause() == ""
    chain = gemini_chain([], [google_429("RequestsPerDay")])
    assert chain.invoke("y").content == "ollama:q" and policy == [30]       # a skipped, b spent: no wait
    assert llm.stop_cause() == "Gemini daily quota spent (a, b)"


def test_each_attempt_gets_a_line(policy):
    chain = chain_of([RuntimeError("504 DEADLINE_EXCEEDED")], "gemini:big")
    lines = []
    with llm.attempts_logged(lines.append):
        assert chain.invoke("x").content == "local"
    assert lines[0] == "trying big..."
    assert lines[1].startswith("big failed (504) after ") and lines[1].endswith("s, next model")
    assert lines[2] == "trying big-local..." and lines[3].startswith("big-local done in ")
    chain.invoke("y")                                     # outside the block: no line
    assert len(lines) == 4
    llm._unavailable["gemini:big"] = "daily"
    with llm.attempts_logged(lines.append):
        chain.invoke("z")
    assert lines[4] == "big skipped (daily for this run)"


@pytest.mark.parametrize("cause, reason", [
    (httpx.ConnectError("[Errno 111] Connection refused"), "Ollama is not running, run: ollama serve"),
    (ConnectionError("Failed to connect to Ollama"), "Ollama is not running, run: ollama serve"),
    (__import__("ollama").ResponseError("model 'qwen3:8b' not found", 404), "qwen3:8b is not installed, run: ollama pull qwen3:8b"),
    (__import__("ollama").ResponseError("out of memory", 500), "error (ResponseError)"),
    (ValueError("a bug"), "error (ValueError)"),
])
def test_a_local_call_says_what_to_run_when_ollama_or_its_model_is_missing(monkeypatch, cause, reason):
    class Client:
        def stream(self, messages, **options):
            raise cause
            yield
    monkeypatch.setattr(llm, "_client", lambda *a, **k: Client())
    with pytest.raises(llm.LocalCallFailed) as raised:
        llm.local_call([("user", "x")], 10, 5, chain=[("ollama", "qwen3:8b", True)])
    assert raised.value.reason == reason


# ---------- Gemini that cannot answer at all: key, region, network ----------

def google_400(message: str, code: int = 400):
    """What langchain_google_genai raises for a refused request: the google-genai ClientError as cause."""
    cause = ClientError(code, {"error": {"code": code, "message": message, "status": "INVALID_ARGUMENT"}})
    error = RuntimeError("Error calling model 'gemini-x'")
    error.__cause__ = cause
    return error


INVALID_KEY = "API key not valid. Please pass a valid API key."


@pytest.fixture
def gemini_chain(policy, monkeypatch):
    """Two Gemini models (the first raises the given errors) then the local one, as PUBLIC_CHAIN."""
    monkeypatch.setattr(llm.config, "PUBLIC_CHAIN", [("gemini", "a", True), ("gemini", "b", True), ("ollama", "q", True)])
    monkeypatch.setattr(llm.config, "MEASURED_LOCAL_MODELS", ("q",))

    def build(errors_a, errors_b=()):
        def model(name, errors):
            return name, Failing(responses=[name] * 9, errors=list(errors), callbacks=[llm._CallCounter(name)])
        return llm._chain([model("gemini:a", errors_a), model("gemini:b", errors_b), model("ollama:q", ())])
    return build


@pytest.mark.parametrize("error, expected", [
    (google_400(INVALID_KEY), "key"),
    (google_400("Your API key was reported as leaked.", 403), "key"),
    (http_error(HttpAuthenticationError, 401, "Unauthorized"), "key"),
    (google_400("User location is not supported for the API use."), "region"),
    (httpx.ConnectError("connection refused"), "network"),
    (google_400("Invalid JSON schema"), ""),
    (ValueError(f"could not parse the answer: {INVALID_KEY}"), ""),        # words of a web page, not of Google
    (google_429("RequestsPerDay"), ""), (TimeoutError("read timed out"), "")])
def test_a_failure_of_every_gemini_model_is_told_from_the_others(error, expected):
    assert llm.gemini_down(error) == expected


def test_a_refused_key_skips_every_gemini_model_at_the_first_answer(gemini_chain, capsys):
    from job_watch import quota
    chain, before, counted = gemini_chain([google_400(INVALID_KEY)]), llm.model_calls(), quota.today()
    assert [chain.invoke(v).content for v in "xy"] == ["ollama:q"] * 2
    assert llm.calls_since(before) == {"gemini:a failed": 1, "gemini:a skipped": 1, "gemini:b skipped": 2, "ollama:q": 2}
    assert llm.calls_line(before) == \
        "LLM calls: gemini:a 0 (1 failed, 1 skipped), gemini:b 0 (2 skipped), ollama:q 2"
    assert quota.today() == counted                                          # nothing spent on the quota
    assert llm.only_local_left() and llm.stop_cause() == "Gemini key refused"
    assert quota.local_now() == ("q", "Gemini key refused")
    assert capsys.readouterr().out == "  Local model q used instead of Gemini, slower: Gemini key refused\n"   # once
    llm.allow_local()
    assert llm.stop_cause() == "" and llm.local_only_cause() == "Gemini key refused"


def test_the_network_gets_one_new_attempt_then_every_gemini_model_is_skipped(gemini_chain, policy):
    chain = gemini_chain([httpx.ConnectError("refused")])
    assert chain.invoke("x").content == "gemini:a" and policy == [llm.NETWORK_WAIT]      # back after the wait
    chain = gemini_chain([httpx.ConnectError("refused")] * 2)
    assert chain.invoke("x").content == "ollama:q"
    assert llm.local_only_cause() == "Gemini not reachable (network)"


def test_a_new_task_tries_the_skipped_models_again(gemini_chain):
    from job_watch import quota
    chain = gemini_chain([google_429("RequestsPerDay")], [google_429("RequestsPerDay")])
    assert chain.invoke("x").content == "ollama:q" and llm.stop_cause() == "Gemini daily quota spent (a, b)"
    llm.allow_local()
    llm.new_task()
    assert not llm.only_local_left() and not llm.local_allowed()
    assert chain.invoke("x").content == "gemini:a" and quota.local_now() is None


@pytest.mark.parametrize("key", [None, "", " "])
def test_without_a_key_the_chain_is_built_and_the_local_model_answers(monkeypatch, policy, key):
    from langchain_core.runnables import RunnableLambda
    from types import SimpleNamespace
    if key is None:
        monkeypatch.delenv("GEMINI_API_KEY")
    else:
        monkeypatch.setenv("GEMINI_API_KEY", key)
    answer = RunnableLambda(lambda value: "local")

    def client(provider, model, **options):
        assert provider == "ollama"                                          # no Gemini client without a key
        return SimpleNamespace(with_structured_output=lambda schema: answer, bind_tools=lambda tools: answer)
    monkeypatch.setattr(llm, "_client", client)
    assert llm.structured_llm(dict).invoke("x") == "local" and llm.tool_llm(()).invoke("x") == "local"
    assert llm.stop_cause() == "no Gemini key"


def test_llm_only_and_a_chain_of_local_models_never_decide_by_themselves(monkeypatch, capsys):
    monkeypatch.setenv("LLM_ONLY", "ollama")
    assert llm.stop_cause() == "LLM_ONLY=ollama is set"
    monkeypatch.delenv("LLM_ONLY")
    monkeypatch.setattr(llm.config, "PUBLIC_CHAIN", [("gemini", "a", False), ("ollama", "q", True)])
    assert llm.stop_cause() == "no Gemini model enabled" and llm.decision_models() == ()
    llm.local_takes_over("q")
    assert capsys.readouterr().out == ""                                     # it replaces nothing: no line


def test_a_local_model_decides_only_when_allowed_and_measured(monkeypatch):
    monkeypatch.setattr(llm.config, "PUBLIC_CHAIN", [("gemini", "a", True), ("ollama", "weak:1b", True)])
    cloud, weak = (("gemini", "a"),), (("ollama", "weak:1b"),)
    assert llm.decision_models() == cloud                                    # not allowed by the user
    llm.allow_local()
    assert llm.decision_models() == cloud and not llm.local_decides()        # allowed, not measured
    llm.gemini_off("key")
    assert llm.stop_cause() == "Gemini key refused; local model not measured, not used"
    llm.allow_local(unmeasured=True)                                         # an evaluation measures it
    assert llm.decision_models() == cloud + weak
    monkeypatch.setattr(llm.config, "MEASURED_LOCAL_MODELS", ("weak:1b",))
    llm.new_task()
    assert llm.decision_models() == cloud
    llm.allow_local()
    assert llm.decision_models() == cloud + weak and llm.stop_cause() == ""


def test_paced_gemini_calls_of_a_chain_are_spaced(policy, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(llm, "_clock", lambda: 100.0)                   # no time passes
    monkeypatch.setattr(llm, "_next_request", {})
    monkeypatch.setattr(llm.config, "GEMINI_MINUTE_LIMITS", {"lite": 15})
    chain = chain_of([], "gemini:lite")
    with llm.paced():
        assert [chain.invoke(v).content for v in "xyz"] == ["cloud"] * 3
    assert policy == [4.0, 8.0]
    chain.invoke("after")                                               # out of the block: no wait
    assert policy == [4.0, 8.0]


# ---------- 402: prepaid credits of the project used up ----------

def google_402():
    """What langchain_google_genai raises when the prepaid credits are at zero: HTTP 402, RESOURCE_EXHAUSTED."""
    cause = ClientError(402, {"error": {"code": 402, "status": "RESOURCE_EXHAUSTED",
                                        "message": "Your prepayment credits are depleted."}})
    error = RuntimeError("Error calling model 'gemini-x' (RESOURCE_EXHAUSTED)")
    error.__cause__ = cause
    return error


def test_billing_is_told_from_a_refused_key_and_from_a_quota():
    assert llm.gemini_down(google_402()) == "billing" and llm.classify_failure(google_402()) == ("billing", None)
    assert llm.classify_failure(google_429("RequestsPerDay")) == ("daily", None)
    assert llm.gemini_down(google_400(INVALID_KEY)) == "key"
    assert llm.special_stop(llm.CAUSES["key"]) == ""                         # its own words: "Gemini key refused"


def test_billing_stops_a_collection_without_retry_nor_other_gemini_model(gemini_chain, policy, capsys):
    chain, before = gemini_chain([google_402()]), llm.model_calls()
    assert chain.invoke("x").content == "ollama:q" and policy == []          # no wait, no new attempt
    assert llm.calls_since(before) == {"gemini:a failed": 1, "gemini:b skipped": 1, "ollama:q": 1}
    assert llm.stop_cause() == llm.BILLING
    assert llm.special_stop(llm.stop_cause()) == \
        "Stopped: Gemini billing, prepaid credits are used up (HTTP 402). Check the project billing in AI Studio."
    assert capsys.readouterr().out == \
        "  Gemini billing: prepaid credits are used up (HTTP 402); the local model takes over\n"


def test_billing_with_continue_local_goes_on_with_the_local_model(gemini_chain, policy, capsys):
    llm.allow_local()                                                        # continue_local = true
    chain = gemini_chain([google_402()])
    assert [chain.invoke(v).content for v in "xy"] == ["ollama:q"] * 2
    assert llm.stop_cause() == "" and llm.local_only_cause() == llm.BILLING
    assert capsys.readouterr().out.count("the local model takes over") == 1  # said once


# ---------- overload budget of a company ----------

def test_the_overload_waits_of_a_company_stop_at_10_minutes(gemini_chain, policy, capsys):
    chain = gemini_chain([OVERLOADED] * 20, [OVERLOADED] * 20)
    with llm.overload_budget(), pytest.raises(llm.OverloadedTooLong):
        chain.invoke("x")
    assert policy == [30, 60, 120, 300, 90] and sum(policy) == llm.OVERLOAD_MAX_WAIT_PER_COMPANY
    assert not llm._unavailable and llm.stop_cause() == ""                  # never a skip of the models
    chain = gemini_chain([OVERLOADED], [OVERLOADED])
    assert chain.invoke("y").content == "gemini:a" and policy[-1] == 30    # out of the block: no budget
