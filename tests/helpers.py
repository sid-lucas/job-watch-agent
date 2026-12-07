"""Builders shared by tests (no LLM, no browser)."""
import re

from job_watch.offers import ask_criteria
from job_watch.offers.ask_criteria import answer_schema, batch_schema
from job_watch.offers.criteria import Settings, load_settings


TEST_FEEDS = [{"name": "swissdevjobs", "url": "https://rss.example/feed", "triage": True}]


def criteria_settings(criteria: list[dict], code_criteria: list[dict] | None = None,
                      kept_domains: list[str] | None = None, rss_feeds: list[dict] | None = None) -> Settings:
    return load_settings("Test profile.", criteria, code_criteria or [], kept_domains or ["Technology/IT", "Other"],
                         TEST_FEEDS if rss_feeds is None else rss_feeds)


class FakeCriteriaModel:
    """Answers the criteria with `answer(prompt)` -> {"c1": ("yes", "quote")}; the others are unknown.
    A batch (ask_criteria.batch_schema) is answered offer by offer, `answer` given the block of each offer.
    Records the user prompts (one per call) and the models asked."""

    def __init__(self, settings: Settings, answer):
        self.settings, self.answer, self.prompts, self.schema, self.models = settings, answer, [], None, []

    def fields(self, prompt: str) -> dict:
        fields = {f"c{i + 1}": {"answer": "unknown", "quote": ""} for i in range(len(self.settings.criteria))}
        fields.update({k: {"answer": a, "quote": q} for k, (a, q) in self.answer(prompt).items()})
        return fields

    def invoke(self, messages):
        prompt = messages[1][1]
        self.prompts.append(prompt)
        count = len(self.settings.criteria)
        if self.schema is batch_schema(count):
            blocks = re.findall(r'<offer id="(\d+)">\n(.*?)</offer>', prompt, re.S)
            return self.schema(offers=[{"id": int(number), **self.fields(block)} for number, block in blocks])
        return answer_schema(count)(**self.fields(prompt))


def fake_criteria(monkeypatch, settings: Settings, answer) -> FakeCriteriaModel:
    """config.SETTINGS replaced by `settings`, and the criteria answered by a fake model."""
    from job_watch import config
    monkeypatch.setattr(config, "SETTINGS", settings)
    model = FakeCriteriaModel(settings, answer)

    def structured(schema, models):
        model.schema = schema
        model.models.append(models)
        return model
    monkeypatch.setattr(ask_criteria, "structured_llm", structured)
    return model
