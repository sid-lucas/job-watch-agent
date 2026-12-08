"""One short call to each Kie model, the paid relay (config.KIE_*), with structured output by function calling,
as the collection makes it: checks the key, the models and the token count before a run relies on them. One line
per model (model, tokens, cost or error). Costs a few hundred tokens per model (far below 0.01 USD), counted in
the spend of today. The key is never printed.

--agent: the list agent exchange instead, on each Kie model: turn 1 (observe asked), then turn 2 sent back as
the list agent did it before 3.6.2 (the assistant tool call and the tool result, through ChatOpenAI), the same
with a text in the assistant message (ChatOpenAI sends an empty one as null), then as job-watch sends it to Kie
(llm.plain_tool_history). Prints what Kie returns for each (tool call, or its error code and message).
No web page is opened: the observation is a fixed text.

    python -u -m evals.check_kie
    python -u -m evals.check_kie --agent
"""
import sys

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, Field

from job_watch import config, llm, quota


class Capital(BaseModel):
    country: str = Field(description="The country")
    capital: str = Field(description="Its capital city")


def check(model: str) -> str:
    """One call to a Kie model: its line of the report."""
    structured = llm._client("kie", model).with_structured_output(Capital, method="function_calling", include_raw=True)
    try:
        reply = structured.invoke([("user", "Which country has Bern as its capital? Answer with the tool.")])
    except Exception as error:          # the Kie code in the body, when there is one
        code = next((e.code for e in llm._error_chain(error) if isinstance(e, llm.KieError)), None)
        return f"kie:{model}: FAILED {f'code {code}, ' if code else ''}{type(error).__name__}: {str(error)[:200]}"
    raw, parsed = reply["raw"], reply["parsed"]
    usage = raw.usage_metadata or {}
    tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    answer = f"{parsed!r}" if parsed else f"structured output FAILED: {reply['parsing_error']}"
    return (f"kie:{model} ({raw.response_metadata.get('model_name', 'name not given')}): tokens in {tokens_in}, "
            f"out {tokens_out}; cost {llm.kie_cost(tokens_in, tokens_out):.6f} USD; {answer}")


OBSERVATION = ("Page: Jobs | Example Bank. 3 offers: [1] Security Engineer - Geneva; [2] Cloud Engineer - Zurich; "
               "[3] IT Support - Lausanne. Elements: [4] button 'Next page'; [5] link 'Apply'.")


def _said(error: Exception) -> str:
    """The Kie code and message of a failure, else its type and text."""
    found = next((e for e in llm._error_chain(error) if isinstance(e, llm.KieError)), None)
    if found:
        return f"Kie code {found.code}: {found.message}"
    return f"{type(error).__name__}: {str(error)[:300]}"


def _answer(reply: AIMessage) -> str:
    usage = reply.usage_metadata or {}
    calls = ", ".join(f"{c['name']}({c['args']}) id={c.get('id')}" for c in reply.tool_calls) or "no tool call"
    extra = sorted(set(reply.additional_kwargs) - {"refusal"})
    return (f"{calls}; text {str(reply.content)[:80]!r}; tokens in {usage.get('input_tokens', 0)}, "
            f"out {usage.get('output_tokens', 0)}" + (f"; extra fields {extra}" if extra else ""))


def check_agent(model: str) -> None:
    """Turn 1, then turn 2 with the tool history as the list agent sends it, then as plain text."""
    from job_watch.list_agent.graph import SYSTEM
    from job_watch.list_agent.tools import SCHEMAS
    client = llm._client("kie", model).bind_tools(list(SCHEMAS))
    start = [SystemMessage(content=SYSTEM), HumanMessage(content="Company: Example Bank. Read its job list.")]
    try:
        first = client.invoke(start)
    except Exception as error:
        print(f"kie:{model} turn 1: FAILED {_said(error)}", flush=True)
        return
    print(f"kie:{model} turn 1: {_answer(first)}", flush=True)
    call = (first.tool_calls or [{"name": "observe", "args": {}, "id": "call_observe_1"}])[0]
    asked = AIMessage(content=first.content, tool_calls=[call], additional_kwargs=first.additional_kwargs)
    history = [asked, ToolMessage(content=OBSERVATION, tool_call_id=call["id"] or "call_observe_1", name=call["name"])]
    with_text = [AIMessage(content="Calling the tool.", tool_calls=[call]), history[1]]
    for label, turn in (("turn 2 with the tool history", history),
                        ("turn 2 with the tool history, assistant text not empty", with_text),
                        ("turn 2, history as plain text (job-watch)", llm.plain_tool_history(history))):
        try:
            print(f"kie:{model} {label}: {_answer(client.invoke([*start, *turn]))}", flush=True)
        except Exception as error:
            print(f"kie:{model} {label}: FAILED {_said(error)}", flush=True)


def main() -> None:
    if not llm.kie_configured():
        raise SystemExit("Kie is off: KIE_API_KEY in .env, [kie] daily_budget_usd above 0 in settings.toml and "
                         "langchain-openai installed are needed (job-watch doctor).")
    agent = "--agent" in sys.argv[1:]
    for provider, model, enabled in config.PUBLIC_CHAIN:
        if provider == "kie" and enabled:
            if agent:
                check_agent(model)
            else:
                print(check(model), flush=True)
    print(f"prices {config.KIE_PRICE_IN_USD} / {config.KIE_PRICE_OUT_USD} USD per 1M tokens; "
          f"today: {quota.kie_today()['usd']:.4f} / {config.KIE_DAILY_BUDGET_USD:.2f} USD")


if __name__ == "__main__":
    main()
