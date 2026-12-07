"""One short call to each Kie model, the paid relay (config.KIE_*), with structured output by function calling,
as the collection makes it: checks the key, the models and the token count before a run relies on them. One line
per model (model, tokens, cost or error). Costs a few hundred tokens per model (far below 0.01 USD), counted in
the spend of today. The key is never printed.

    python -u -m evals.check_kie
"""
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


def main() -> None:
    if not llm.kie_configured():
        raise SystemExit("Kie is off: KIE_API_KEY in .env, [kie] daily_budget_usd above 0 in settings.toml and "
                         "langchain-openai installed are needed (job-watch doctor).")
    for provider, model, enabled in config.PUBLIC_CHAIN:
        if provider == "kie" and enabled:
            print(check(model), flush=True)
    print(f"prices {config.KIE_PRICE_IN_USD} / {config.KIE_PRICE_OUT_USD} USD per 1M tokens; "
          f"today: {quota.kie_today()['usd']:.4f} / {config.KIE_DAILY_BUDGET_USD:.2f} USD")


if __name__ == "__main__":
    main()
