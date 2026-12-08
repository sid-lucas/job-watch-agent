"""Kie, the paid relay of Gemini (llm.py, quota.py): used only once every free Gemini model is out for the run,
within a daily budget, stopped by "insufficient credits"; tokens and cost counted. Fake models and fake Kie
answers only: no network, no key."""
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from job_watch import checks, config, llm, quota

KIE = "kie:gemini-3-8-flash"
KIE_36 = "kie:gemini-3-6-flash"


class Fake(GenericFakeChatModel):
    """Answers its name with the given usage (tokens in, out); raises the next error of `errors` first."""
    errors: list = []
    usage: tuple[int, int] = (0, 0)
    answer: str = ""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.errors:
            raise self.errors.pop(0)
        tokens_in, tokens_out = self.usage
        self.messages = iter([AIMessage(content=self.answer, usage_metadata={
            "input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out})])
        return super()._generate(messages, stop, run_manager, **kwargs)


def fake(name: str, errors=(), usage=(0, 0)) -> tuple[str, Fake]:
    return name, Fake(messages=iter([]), answer=name, errors=list(errors), usage=usage,
                      callbacks=[llm._CallCounter(name)])


@pytest.fixture
def kie(monkeypatch, tmp_path):
    """Kie configured (a fake key, a budget of 1 USD, the client installed); PUBLIC_CHAIN: a free Gemini model,
    Kie 3.8 and 3.6 Flash, the local model."""
    monkeypatch.setenv("KIE_API_KEY", "key-of-the-tests")
    monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 1.0)
    monkeypatch.setattr(config, "KIE_USAGE_PATH", tmp_path / "kie_usage.json")
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    monkeypatch.setattr(llm, "kie_client_installed", lambda: True)
    monkeypatch.setattr(checks, "kie_client_installed", lambda: True)
    monkeypatch.setattr(config, "PUBLIC_CHAIN", [("gemini", "a", True), ("kie", "gemini-3-8-flash", True),
                                                 ("kie", "gemini-3-6-flash", True), ("ollama", "q", True)])
    monkeypatch.setattr(config, "MEASURED_LOCAL_MODELS", ("q",))
    monkeypatch.setattr(llm, "_unavailable", {})
    monkeypatch.setattr(llm, "_sleep", lambda seconds: None)
    llm.new_task()


def chain(gemini_errors=(), kie_errors=(), kie_usage=(1000, 200), kie_36_errors=None):
    """A free Gemini model, Kie 3.8 Flash, Kie 3.6 Flash when kie_36_errors is given, the local model."""
    second = [] if kie_36_errors is None else [fake(KIE_36, kie_36_errors, kie_usage)]
    return llm._chain([fake("gemini:a", gemini_errors, (500, 50)), fake(KIE, kie_errors, kie_usage), *second,
                       fake("ollama:q")])


def paused():
    """Kie 3.8 Flash paused, as the real check met it (body code 503), wrapped by the OpenAI client."""
    error = RuntimeError("Connection error.")
    error.__cause__ = llm.KieError(503, "Antigravity KIE channel unavailable (channel_paused)")
    return error


def test_kie_answers_only_once_every_free_model_is_out_for_the_run(kie):
    before = llm.model_calls()
    assert chain().invoke("x").content == "gemini:a"
    assert chain([ValueError("a bad answer")]).invoke("x").content == "ollama:q"   # one call failed: not out
    assert llm.calls_since(before) == {"gemini:a": 1, "gemini:a failed": 1, "ollama:q": 1}   # Kie: no skip counted
    llm.gemini_off("daily")
    assert chain().invoke("x").content == KIE
    assert not llm.is_local(KIE) and llm.local_only_cause() == "" and llm.stop_cause() == ""


def test_without_key_or_with_a_budget_of_0_kie_is_left_out_and_the_app_works_as_today(kie, monkeypatch):
    for setting in (lambda: monkeypatch.delenv("KIE_API_KEY"),
                    lambda: monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 0)):
        monkeypatch.setenv("KIE_API_KEY", "key-of-the-tests")
        monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 1.0)
        setting()
        assert not llm.kie_configured() and ("kie", "gemini-3-8-flash") not in llm.llm_chain()
        llm.gemini_off("daily")
        assert llm.local_only_cause() == "Gemini daily quota spent (a)"         # as before Kie
        assert llm.usage_line(llm.token_usage()) == "tokens: in 0, out 0"
        llm.new_task()
    monkeypatch.setattr(llm, "kie_client_installed", lambda: False)             # langchain-openai missing
    monkeypatch.setenv("KIE_API_KEY", "key-of-the-tests")
    assert not llm.kie_configured()


def test_the_daily_budget_reached_stops_kie_then_the_run_or_the_local_model(kie):
    quota.record_kie(1.0, 10, 10)
    llm.gemini_off("daily")
    assert chain().invoke("x").content == "ollama:q"                            # the chain falls to the local
    cause = llm.stop_cause()
    assert cause == "Gemini daily quota spent (a), Kie daily budget reached (1.00 USD)"
    assert llm.special_stop(cause) == "Stopped: Kie daily budget reached (1.00 USD)."
    llm.allow_local()                                                           # continue_local = true
    assert llm.stop_cause() == ""


def test_insufficient_credits_stop_kie_at_once_without_a_new_attempt(kie, capsys):
    credits = RuntimeError("Connection error.")                                 # as the OpenAI client wraps it
    credits.__cause__ = llm.KieError(402, "Insufficient Credits")
    llm.gemini_off("billing")
    before = llm.model_calls()
    llm.call_with_retry(chain(kie_errors=[credits], kie_36_errors=[]).invoke, "x")
    assert llm.calls_since(before) == {"gemini:a skipped": 1, f"{KIE} failed": 1, f"{KIE_36} skipped": 1,
                                       "ollama:q": 1}                           # once; 3.6: the same account
    assert llm._unavailable[llm.ALL_KIE] == "kie credits" and quota.kie_today()["calls"] == 0
    assert "Kie: Kie credits used up (code 402), not used for the rest of this run" in capsys.readouterr().out
    cause = llm.local_only_cause()
    assert llm.special_stop(cause) == "Stopped: Kie credits used up (code 402). Add credits at kie.ai, or wait " \
                                      "for the free quotas."


@pytest.mark.parametrize("body, raised", [
    ({"code": 402, "msg": "Insufficient Credits"}, 402), ({"code": 401, "msg": "no access"}, 401),
    ({"code": 429, "msg": "Rate Limited"}, 429), ({"code": 455, "msg": "maintenance"}, 455),
    ({"code": 200, "choices": [{"message": {"content": "ok"}}]}, None), ({"id": "x", "choices": []}, None)])
def test_an_error_in_the_body_of_an_answer_200_is_raised_with_its_code(body, raised):
    response = httpx.Response(200, json=body, request=httpx.Request("POST", config.KIE_BASE_URLS["gemini-3-8-flash"] + "/chat/completions"))
    if raised is None:
        llm._kie_answer_code(response)
        return
    with pytest.raises(llm.KieError) as error:
        llm._kie_answer_code(response)
    assert error.value.code == raised
    kind = llm.classify_failure(error.value)[0]
    assert kind == {402: "billing", 401: "other", 429: "per_minute", 455: "overloaded"}[raised]
    assert llm.kie_down(error.value) == {402: "kie credits", 401: "kie key"}.get(raised, "")


def test_tokens_and_the_cost_of_kie_add_up_in_the_run_and_today(kie):
    tokens, cost = llm.token_usage(), llm.kie_cost(1000, 200)
    assert cost == pytest.approx((1000 * 0.225 + 200 * 1.125) / 1_000_000)
    chain().invoke("x")                                                         # Gemini: 500 in, 50 out
    llm.gemini_off("daily")
    chain().invoke("x")
    chain().invoke("y")
    spent = quota.kie_today()
    assert (spent["in"], spent["out"], spent["calls"]) == (2000, 400, 2) and spent["usd"] == pytest.approx(2 * cost)
    assert llm.usage_line(tokens) == (f"tokens: in 2500, out 450; Kie cost {2 * cost:.4f} USD "
                                      f"(today {2 * cost:.2f} / cap 1.00)")


def test_the_kie_spend_starts_again_with_the_day_of_the_gemini_quotas(kie):
    zurich = ZoneInfo("Europe/Zurich")
    quota.record_kie(0.4, 100, 10, now=datetime(2026, 12, 7, 8, 59, tzinfo=zurich))
    assert quota.kie_today(datetime(2026, 12, 7, 8, 59, 30, tzinfo=zurich))["usd"] == pytest.approx(0.4)
    assert quota.kie_today(datetime(2026, 12, 7, 9, 1, tzinfo=zurich)) == {"usd": 0.0, "in": 0, "out": 0, "calls": 0}
    config.KIE_USAGE_PATH.write_text("{broken", encoding="utf-8")
    assert quota.kie_today()["usd"] == 0.0


def test_a_long_overload_hands_the_run_over_to_kie_or_leaves_the_company(kie, monkeypatch):
    overloaded = [RuntimeError("503 UNAVAILABLE")] * 9
    with llm.overload_budget(0):
        assert chain(gemini_errors=list(overloaded)).invoke("x").content == KIE
    assert llm._unavailable[llm.ALL_GEMINI] == "overload"
    assert llm.local_only_cause() == ""                                         # Kie still answers
    llm.new_task()
    monkeypatch.delenv("KIE_API_KEY")                                           # Kie off: as before
    plain = llm._chain([fake("gemini:a", list(overloaded)), fake("ollama:q")])
    with llm.overload_budget(0), pytest.raises(llm.OverloadedTooLong):
        plain.invoke("x")


def test_kie_gets_the_structured_output_as_a_tool(kie, monkeypatch):
    asked = []

    class Client:
        def __init__(self, provider):
            self.provider = provider

        def with_structured_output(self, schema, **options):
            asked.append((self.provider, options))
            return RunnableLambda(lambda value: None)
    monkeypatch.setattr(llm, "_client", lambda provider, model, **options: Client(provider))
    llm.structured_llm.cache_clear()
    llm.structured_llm(dict)
    assert asked == [("gemini", {}), *[("kie", {"method": "function_calling"})] * 2, ("ollama", {})]


def test_doctor_says_whether_kie_is_configured(kie, monkeypatch):
    assert checks.kie().ok and checks.kie().detail.startswith("key set, budget 1.00 USD/day, 0.00 spent today")
    monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 0)
    assert checks.kie().ok and "off" in checks.kie().detail
    monkeypatch.delenv("KIE_API_KEY")
    assert checks.kie().ok and checks.kie().detail.startswith("off")
    monkeypatch.setattr(config, "KIE_DAILY_BUDGET_USD", 1.0)
    found = checks.kie()
    assert not found.ok and found.optional and "KIE_API_KEY" in found.fix
    monkeypatch.setenv("KIE_API_KEY", "key-of-the-tests")
    monkeypatch.setattr(llm, "kie_client_installed", lambda: False)
    monkeypatch.setattr(checks, "kie_client_installed", lambda: False)
    assert not checks.kie().ok and "langchain-openai" in checks.kie().detail


@pytest.mark.allow_llm_client
@pytest.mark.parametrize("model", ["gemini-3-8-flash", "gemini-3-6-flash"])
def test_the_kie_client_points_to_kie_without_retries_and_reads_the_body_codes(kie, model):
    """The real client (langchain-openai), built without any call: its own URL per model."""
    pytest.importorskip("langchain_openai")
    client = llm._client("kie", model)
    assert client.openai_api_base == f"https://api.kie.ai/{model}-openai/v1" and client.max_retries == 0
    assert client.http_client.event_hooks["response"] == [llm._kie_answer_code]
    assert client.openai_api_key.get_secret_value() == "key-of-the-tests"


@pytest.mark.parametrize("error, why", [
    (llm.KieError(503, "Antigravity KIE channel unavailable (channel_paused)"), "channel paused"),
    (llm.KieError(455, "maintenance"), "maintenance"), (llm.KieError(500, "Server Error"), "code 500"),
    (llm.KieError(501, "Generation Failed"), "code 501"), (llm.KieError(402, "Insufficient Credits"), ""),
    (llm.KieError(429, "Rate Limited"), ""), (type("Status", (Exception,), {"status_code": 502})("bad gateway"), "code 502"),
    (ValueError("a bad answer"), "")])
def test_a_maintenance_a_5xx_code_or_a_paused_channel_make_a_kie_model_unavailable(error, why):
    assert llm.kie_unavailable(error) == why


def test_a_paused_kie_model_is_tried_again_briefly_then_kie_3_6_answers(kie, monkeypatch, capsys):
    waits = []
    monkeypatch.setattr(llm, "_sleep", waits.append)
    llm.gemini_off("daily")
    before = llm.model_calls()
    assert chain(kie_errors=[paused()] * 3, kie_36_errors=[]).invoke("x").content == KIE_36
    assert waits == list(config.KIE_UNAVAILABLE_WAITS)                         # short waits, then the next model
    assert llm.calls_since(before) == {"gemini:a skipped": 1, f"{KIE} failed": 3, f"{KIE} waited": 2, KIE_36: 1}
    assert llm._unavailable[KIE] == "kie unavailable"
    assert ("Kie gemini-3-8-flash: Kie unavailable (channel paused), not used for the rest of this run"
            in capsys.readouterr().out)
    assert chain(kie_36_errors=[]).invoke("y").content == KIE_36               # 3.8 Flash: not tried again
    assert llm.stop_cause() == "" and quota.kie_today()["calls"] == 2           # one budget for both models


def test_kie_unavailable_never_waits_past_the_overload_budget_then_the_run_stops(kie, monkeypatch):
    waits = []
    monkeypatch.setattr(llm, "_sleep", waits.append)
    llm.gemini_off("daily")
    with llm.overload_budget(0):                                                # budget of the company spent
        answer = chain(kie_errors=[paused()] * 9, kie_36_errors=[llm.KieError(455, "maintenance")] * 9).invoke("x")
    assert answer.content == "ollama:q" and waits == []
    cause = llm.stop_cause()
    assert cause == "Gemini daily quota spent (a), Kie unavailable"
    assert llm.special_stop(cause) == "Stopped: Kie unavailable (every Kie model), run again later."


# ---------- v3.6.2: the list agent through Kie, the errors said, no retry of models out ----------

class ToolClient:
    """A client with bind_tools: records the messages of each call, answers a tool call."""
    def __init__(self, name, seen, error=None):
        self.name, self.seen, self.error = name, seen, error

    def bind_tools(self, tools):
        def answer(messages):
            self.seen.append((self.name, messages))
            if self.error:
                raise self.error
            return AIMessage(content="", tool_calls=[{"name": "observe", "args": {}, "id": "c2"}])
        return RunnableLambda(answer)


def test_kie_gets_the_tool_history_as_plain_text_and_the_turn_names_its_model(kie, monkeypatch):
    from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
    from job_watch.list_agent.run import model_name
    seen = []
    monkeypatch.setattr(llm, "_client", lambda provider, model, **o: ToolClient(f"{provider}:{model}", seen))
    llm.gemini_off("daily")
    history = [SystemMessage(content="rules"), HumanMessage(content="Company: Bank."),
               AIMessage(content="", tool_calls=[{"name": "observe", "args": {}, "id": "c1"}]),
               ToolMessage(content="Page: Jobs. [4] Next page", tool_call_id="c1", name="observe")]
    answer = llm.tool_llm(("observe",), (("gemini", "a"), ("kie", "gemini-3-8-flash"))).invoke(history)
    (name, sent), = seen
    assert name == KIE and [type(m).__name__ for m in sent] == ["SystemMessage", "HumanMessage", "AIMessage",
                                                                "HumanMessage"]
    assert sent[2].content == "I call the tool observe({})." and not sent[2].tool_calls
    assert sent[3].content == "Result of observe:\nPage: Jobs. [4] Next page"
    assert answer.tool_calls[0]["name"] == "observe" and model_name(answer) == KIE      # not "?"
    llm.new_task()
    seen.clear()
    llm.tool_llm.cache_clear()
    llm.tool_llm(("observe",), (("gemini", "a"),)).invoke(history)                    # Gemini: history unchanged
    assert seen[0][1] == history


def test_the_error_said_is_the_last_real_failure_not_the_skip_of_the_first_model(kie, capsys):
    llm.gemini_off("daily")
    refused = RuntimeError("Connection error.")
    refused.__cause__ = llm.KieError(400, "Message content is null")
    assert llm.call_with_retry(chain(kie_errors=[refused] * 2, kie_36_errors=[]).invoke, "x").content == KIE_36
    out = capsys.readouterr().out
    assert "LLM error" not in out                                               # 3.6 Flash answered
    before = llm.model_calls()
    assert llm.call_with_retry(llm._chain([fake("gemini:a"), fake(KIE, [refused] * 9)]).invoke, "x") is None
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert lines == [f"LLM error (all models), attempt 1/2: {KIE} RuntimeError: Connection error.",
                     f"LLM error (all models), attempt 2/2: {KIE} RuntimeError: Connection error."]
    assert llm.calls_since(before)[f"{KIE} failed"] == 2                         # Kie not out: tried again


def test_no_new_attempt_when_every_model_is_out_for_the_run(kie, monkeypatch, capsys):
    waits = []
    monkeypatch.setattr(llm.stopping, "sleep", waits.append)
    llm.gemini_off("daily")
    quota.record_kie(1.0, 10, 10)                                               # Kie: budget reached
    assert llm.call_with_retry(llm._chain([fake("gemini:a"), fake(KIE)]).invoke, "x") is None
    assert waits == [] and capsys.readouterr().out.strip() == (
        "LLM error (all models), attempt 1/2: ModelSkipped: gemini:a unavailable for this run (daily); every model "
        "is out for this run, no new attempt")

    def broken():                                                               # not a chain of models: as before
        raise RuntimeError("overloaded")
    assert llm.call_with_retry(broken) is None and waits == [5]


def test_a_kie_answer_without_its_tool_call_is_a_failure_and_the_next_model_answers(kie, monkeypatch):
    class Client:
        def __init__(self, model):
            self.model = model

        def with_structured_output(self, schema, **options):
            return RunnableLambda(lambda value: None if self.model == "gemini-3-8-flash" else {"ok": self.model})
    monkeypatch.setattr(llm, "_client", lambda provider, model, **options: Client(model))
    llm.gemini_off("daily")
    seen = []
    with llm.attempts_logged(seen.append):
        assert llm.structured_llm(dict).invoke("x") == {"ok": "gemini-3-6-flash"}
    assert "gemini-3-8-flash failed (NoStructuredAnswer) after 0s, next model" in seen
