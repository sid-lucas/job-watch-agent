"""The criteria on listing titles in batches (offers/scoring.screen_listings, ask_criteria.ask_listing_batch):
config.CRITERIA_BATCH_SIZE titles per Gemini call, the titles without a valid answer asked alone, one title
per call for the local model. Fake model only: no LLM, no network."""
import re

import pytest

from job_watch import config, llm, quota
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.offers import ask_criteria
from job_watch.offers.ask_criteria import answer_schema, batch_schema
from job_watch.offers.criteria import load_settings
from job_watch.offers.scoring import screen_listings

SETTINGS = load_settings("Test profile.", [{"ask": "Is it a data job?", "reject": True},
                                           {"ask": "Is the job in Geneva?", "points": 15}], [], ["Technology/IT"])
GEMINI = "gemini:gemini-3.5-flash-lite"


class Fake:
    """Answers c1 "yes" (quote "Data") for a title holding "Data". Each call is counted as a real call of the
    first model given that is not skipped (llm counters and the quota of today). edit(items) changes the items of a batch;
    broken: every batch call fails."""

    def __init__(self, edit=None, broken=False):
        self.edit, self.broken = edit, broken
        self.batches: list[list[int]] = []          # the ids of each batch call
        self.alone: list[str] = []                  # the titles asked alone
        self.models: list = []                      # the first model of each call

    def structured(self, schema, models):
        self.schema, self.chain = schema, models
        return self

    @staticmethod
    def fields(title: str) -> dict:
        data = "Data" in title
        return {"c1": {"answer": "yes" if data else "unknown", "quote": "Data" if data else ""},
                "c2": {"answer": "unknown", "quote": ""}}

    def invoke(self, messages):
        prompt = messages[1][1]
        usable = [":".join(model) for model in self.chain if not llm._skip_cause(":".join(model))]
        if not usable:                                                          # as the chain: every model skipped
            raise RuntimeError("every model of the chain is skipped")
        name = usable[0]
        self.models.append(name)
        llm._CallCounter(name).on_llm_end(None)
        if self.schema is batch_schema(2):
            found = re.findall(r'<offer id="(\d+)">\nCompany: .*\nTitle: (.*)\n', prompt)
            self.batches.append([int(number) for number, _ in found])
            assert messages[0][1] == ask_criteria.BATCH_SYSTEM
            if self.broken:
                raise ValueError("the answer does not follow the schema")
            items = [{"id": int(number), **self.fields(title)} for number, title in found]
            return self.schema(offers=self.edit(items) if self.edit else items)
        assert self.schema is answer_schema(2)
        title = re.search(r"Title: (.*)\n", prompt).group(1)
        self.alone.append(title)
        return self.schema(**self.fields(title))


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SETTINGS", SETTINGS)
    monkeypatch.setattr(config, "GEMINI_USAGE_PATH", tmp_path / "gemini_usage.json")
    monkeypatch.setattr(llm.stopping, "sleep", lambda seconds: None)            # the retry of a failed call
    quota.forget_current()

    def install(**options) -> Fake:
        model = Fake(**options)
        monkeypatch.setattr(ask_criteria, "structured_llm", model.structured)
        return model
    return install


def offers(count: int, data: tuple[int, ...] = ()) -> list[CheckedOffer]:
    return [CheckedOffer(title=f"{'Data' if n in data else 'Cloud'} Engineer {n}", location="Zurich", link="",
                         reference="", verified=False, key=str(n), domain="Technology/IT") for n in range(1, count + 1)]


def test_25_titles_go_in_3_batches_counted_as_3_calls_with_the_verdict_of_each_title(fake):
    model, lines, listed = fake(), [], offers(25, data=(3, 12, 25))
    before = llm.model_calls()
    kept = screen_listings(listed, "Bank", log=lines.append)
    assert model.batches == [list(range(1, 11)), list(range(1, 11)), list(range(1, 6))] and model.alone == []
    assert kept == [True] * 25                                                     # Gemini decided: all stored
    assert [o.key for o in listed if o.rejected_by] == ["3", "12", "25"]
    assert all(o.asked.criteria_model == GEMINI and not o.asked.full_ad for o in listed)
    assert llm.calls_since(before) == {GEMINI: 3} and quota.today().get("gemini-3.5-flash-lite") == 3
    batch_lines = [line for line in lines if line.startswith("criteria batch")]
    assert [re.sub(r"\d+\.\d s", "N s", line) for line in batch_lines] == [
        f"criteria batch 1/3: 10 titles, {GEMINI}, N s", f"criteria batch 2/3: 10 titles, {GEMINI}, N s",
        f"criteria batch 3/3: 5 titles, {GEMINI}, N s"]


def test_missing_unknown_and_repeated_ids_are_judged_alone_never_guessed_or_dropped(fake):
    def edit(items):
        two, three = items[1], items[2]
        wrong = {**three, "c1": {"answer": "yes", "quote": "Data"}}            # a second answer for id 3
        return [item for item in items if item is not two] + [wrong, {**items[0], "id": 99}]
    model, lines, listed = fake(edit=edit), [], offers(4, data=(2,))
    kept = screen_listings(listed, "Bank", log=lines.append)
    assert model.batches == [[1, 2, 3, 4]] and model.alone == ["Data Engineer 2", "Cloud Engineer 3"]
    assert kept == [True] * 4 and [o.key for o in listed if o.rejected_by] == ["2"]   # 3: its own answer, alone
    assert re.sub(r"\d+\.\d s", "N s", lines[0]) == f"criteria batch 1/1: 4 titles, {GEMINI}, N s, 2 re-judged alone"
    assert any(line.startswith("criteria 2/4: 'Data Engineer 2'") for line in lines)


def test_a_broken_answer_has_every_title_of_its_batch_judged_alone(fake):
    model, lines, listed = fake(broken=True), [], offers(3, data=(1,))
    kept = screen_listings(listed, "Bank", log=lines.append)
    assert model.batches == [[1, 2, 3], [1, 2, 3]]                             # one retry, as every call
    assert model.alone == ["Data Engineer 1", "Cloud Engineer 2", "Cloud Engineer 3"]
    assert kept == [True] * 3 and [o.key for o in listed if o.rejected_by] == ["1"]
    assert "3 re-judged alone" in next(line for line in lines if line.startswith("criteria batch"))


def test_the_local_model_reads_one_title_per_call(fake, monkeypatch):
    llm.gemini_off("billing")                                                   # only the local model left
    llm.allow_local(unmeasured=True)
    model, lines, listed = fake(), [], offers(3, data=(2,))
    screen_listings(listed, "Bank", log=lines.append)
    assert model.batches == [] and model.alone == ["Cloud Engineer 1", "Data Engineer 2", "Cloud Engineer 3"]
    assert all(llm.is_local(name) for name in model.models) and len(model.models) == 3
    assert not any(line.startswith("criteria batch") for line in lines)
    assert all(llm.is_local(o.asked.criteria_model) for o in listed)


def test_without_gemini_nor_local_model_every_title_is_deferred_without_a_call(fake):
    llm.gemini_off("daily")
    model, listed = fake(), offers(3)
    assert screen_listings(listed, "Bank") == [False] * 3 and model.models == [] and all(o.asked is None for o in listed)


def test_a_domain_not_kept_is_never_asked_and_a_batch_size_of_1_asks_alone(fake, monkeypatch):
    model, listed = fake(), offers(3)
    listed[1].domain = "HR, legal & administration"
    screen_listings(listed, "Bank")
    assert model.batches == [[1, 2]] and listed[1].rejected_by[0].startswith("rejected: domain not kept")
    monkeypatch.setattr(config, "CRITERIA_BATCH_SIZE", 1)                    # today's path: one title per call
    model = fake()
    screen_listings(offers(2), "Bank")
    assert model.batches == [] and model.alone == ["Cloud Engineer 1", "Cloud Engineer 2"]
