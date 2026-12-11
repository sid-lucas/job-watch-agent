"""Matching brick 1: requirements of an offer (PUBLIC_CHAIN, local fallback), checked in code and
stored; local calls with a deadline and a token limit; the local-only guard (no LLM: fake models
and a fake clock)."""
import json

import pytest
from langchain_core.messages import AIMessageChunk

from job_watch import config, llm
from job_watch.matching import requirements as req
from job_watch.matching.profile import read_profile
from job_watch.offers.ask_criteria import OfferInput
from job_watch.offers.criteria import quote_in

AD = ("About us: a great bank with free coffee. Your profile: 3 years of experience in a SOC. "
      "Strong Python skills. Experience with a SIEM. German is a plus. "
      "Familiarity with generative AI, AI agents and the tools that build them.")
OFFER = OfferInput(company="Bank", title="SOC Analyst", location="Geneva", ad=AD)


def item(quote, label, kind="must", category="skill", options=(), min_years=None, level=""):
    return {"quote": quote, "kind": kind, "category": category, "label": label, "options": list(options),
            "min_years": min_years, "level": level}


LOCAL_ONLY = [("ollama", "qwen3:8b")]


def use_chain(monkeypatch, models):
    """The enabled models seen by req: the whole chain (llm_chain, for its local part) and its cloud
    part (cloud_models), so that both parts of the extraction see the same models."""
    monkeypatch.setattr(req, "llm_chain", lambda chain=None: models)
    monkeypatch.setattr(req, "cloud_models",
                        lambda chain=None: tuple((p, m) for p, m in models if p not in config.LOCAL_PROVIDERS))


def fake_calls(monkeypatch, items, draft="must ; skill ; Python ; \"Strong Python skills\"", fail=None):
    """Only the local model in PUBLIC_CHAIN; req.local_call replaced: the draft, then the JSON list.
    fail: {call number: reason} of failed calls."""
    use_chain(monkeypatch, LOCAL_ONLY)
    seen = []
    def local_call(messages, max_tokens, timeout, think=False, schema=None, chain=None):
        seen.append({"messages": messages, "think": think, "schema": schema, "max_tokens": max_tokens,
                     "chain": chain})
        if fail and len(seen) in fail:
            raise llm.LocalCallFailed(fail[len(seen)])
        return (json.dumps({"requirements": items}) if schema else draft), "ollama:fake"
    monkeypatch.setattr(req, "local_call", local_call)
    return seen


def fake_cloud(monkeypatch, reply):
    """A cloud model first in PUBLIC_CHAIN, answering `reply` (None: every cloud model failed)."""
    use_chain(monkeypatch, [("gemini", "g"), *LOCAL_ONLY])
    monkeypatch.setattr(req, "only_local_left", lambda chain=None: False)
    seen = []
    class Chain:
        def invoke(self, messages):
            seen.append(messages)
            if reply is None:
                raise RuntimeError("every cloud model failed")
            return reply
    def structured(schema, models, timeout=None):
        seen.append(models)
        seen.append(timeout)
        return Chain()
    monkeypatch.setattr(req, "structured_llm", structured)
    return seen


def test_public_ad_goes_to_the_cloud_models_in_one_structured_call(monkeypatch):
    seen = fake_cloud(monkeypatch, req.Requirements(requirements=[
        req.Requirement(**item("Strong Python skills", "Python"))]))
    local = fake_calls(monkeypatch, [])
    use_chain(monkeypatch, [("gemini", "g"), *LOCAL_ONLY])
    extraction = req.extract_requirements(OFFER)
    assert [r.label for r in extraction.requirements] == ["Python"] and extraction.raw[0]["label"] == "Python"
    assert seen[0] == (("gemini", "g"),) and local == []                 # cloud models only, no local call
    assert seen[1] == config.REQUIREMENTS_TIMEOUT


def test_every_cloud_model_failed_falls_back_to_the_local_model(monkeypatch):
    cloud = fake_cloud(monkeypatch, None)            # one pass on the cloud chain, no second one
    local = fake_calls(monkeypatch, [item("Strong Python skills", "Python")])
    use_chain(monkeypatch, [("gemini", "g"), *LOCAL_ONLY])
    assert [r.label for r in req.extract_requirements(OFFER).requirements] == ["Python"]
    assert len(local) == 2 and local[0]["chain"] == [("ollama", "qwen3:8b", True)]
    assert [m for m in cloud if isinstance(m, list)] and len([m for m in cloud if isinstance(m, list)]) == 1


def test_the_requirements_use_their_own_chain_lite_with_focus_first():
    assert config.REQUIREMENTS_CHAIN[0][1] == "gemini-3.1-flash-lite" and config.REQUIREMENTS_FOCUS
    assert config.REQUIREMENTS_CHAIN[1][1] == "gemini-3.8-flash"
    assert config.REQUIREMENTS_CHAIN[-1][0] in config.LOCAL_PROVIDERS
    assert not config.REQUIREMENTS_UNION and not config.REQUIREMENTS_MISSED_PASS


def test_a_label_too_long_is_cut_and_an_empty_one_comes_from_the_quote():
    long = "Familiarity with generative AI, AI agents and the tools that build them, in a bank"
    kept, dropped, notes = req.check_requirements([
        item("Familiarity with generative AI, AI agents and the tools that build them", long),
        item("Experience with a SIEM", "  ", category="tool")], AD)
    assert dropped == []
    assert kept[0].label == "Familiarity with generative AI, AI agents and the tools…"
    assert len(kept[0].label) <= req.MAX_LABEL_CHARS
    assert kept[1].label == "Experience with a SIEM"


def test_alternatives_years_and_levels_are_checked_and_corrected():
    ad = ("3-5 years of experience with Python or Go. Bachelor in computer science or equivalent. "
          "Fluent English (C1). At least two years in a SOC. Strong Python skills.")
    kept, dropped, notes = req.check_requirements([
        item("3-5 years of experience with Python or Go", "3 years experience", category="experience",
             options=["Python", " Go ", "python"], min_years=3),
        item("Bachelor in computer science or equivalent", "Bachelor", category="education",
             options=["computer science"]),                                  # one option: no choice
        item("Fluent English (C1)", "English", category="language", level=" C1 "),
        item("At least two years in a SOC", "2 years in a SOC", category="experience", min_years=2),
        item("Strong Python skills", "Python", min_years=5, level="expert")], ad)
    assert dropped == []
    assert [(r.options, r.min_years, r.level) for r in kept] == [
        (["Python", "Go"], 3, ""), ([], None, ""), ([], None, "C1"), ([], 2, ""), ([], None, "")]
    assert notes == ["Python: min_years 5 not stated in the quote, removed"]     # an invented number


def test_soft_skills_are_a_category_of_their_own():
    kept, _, _ = req.check_requirements([item("Strong Python skills", "Team player", category="soft_skill")], AD)
    assert kept[0].category == "soft_skill"


def test_category_or_kind_outside_the_list_is_refused():
    kept, dropped, notes = req.check_requirements([
        item("Strong Python skills", "Python", category="programming"),
        item("Experience with a SIEM", "SIEM", kind="required", category="tool"),
        item("Experience with a SIEM", "SIEM", category="tool")], AD)
    assert [r.label for r in kept] == ["SIEM"]
    assert [d.reason for d in dropped] == ["invalid category", "invalid kind"]


def test_duplicates_and_extra_fields_are_dropped():
    kept, dropped, notes = req.check_requirements([
        item("Strong Python skills", "  Python "), item("Strong Python skills", "python"),
        {**item("Experience with a SIEM", "SIEM", category="tool"), "score": 5}], AD)
    assert [r.label for r in kept] == ["Python"]
    assert [d.reason for d in dropped] == ["duplicate", "invalid score"]


def test_local_without_reasoning_one_structured_call(monkeypatch):
    monkeypatch.setattr(config, "MATCH_THINK", False)
    seen = fake_calls(monkeypatch, [item("Strong Python skills", "Python")])
    assert [r.label for r in req.extract_requirements(OFFER).requirements] == ["Python"]
    assert [c["schema"] for c in seen] == [req.Requirements]


def test_a_timeout_fails_the_offer(monkeypatch):
    seen = fake_calls(monkeypatch, [], fail={1: "timeout"})
    lines = []
    extraction = req.extract_requirements(OFFER, log=lines.append)
    assert extraction.failure == "timeout" and extraction.requirements == []
    assert len(seen) == 1 and lines[-1].startswith("local call 1/2 (draft, reasoning) failed (timeout) after ")


def test_reasoning_too_long_is_replaced_by_one_call_without_reasoning(monkeypatch):
    seen = fake_calls(monkeypatch, [item("Strong Python skills", "Python")], fail={1: "too long"})
    lines = []
    extraction = req.extract_requirements(OFFER, log=lines.append)
    assert [r.label for r in extraction.requirements] == ["Python"]
    assert [(c["think"], c["schema"]) for c in seen] == [(True, None), (False, req.Requirements)]
    assert "<draft>" not in seen[1]["messages"][1][1]
    assert "reasoning too long: one call without reasoning instead" in lines


def test_a_list_too_long_after_the_reasoning_fails(monkeypatch):
    fake_calls(monkeypatch, [], fail={2: "too long"})
    assert req.extract_requirements(OFFER).failure == "too long"


def test_requirements_are_stored_and_never_extracted_twice(monkeypatch, tmp_path):
    from job_watch.offers import storage
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "SOC Analyst", "location": "Geneva",
                          "description": AD, "source": "career_site", "score": 30, "status": "new", "reasons": []}])
    seen = fake_calls(monkeypatch, [item("Strong Python skills", "Python"), item("invented words", "X")])
    first = req.requirements_of(storage.offer_by_id(1))
    assert not first.reused and len(seen) == 2
    stored = storage.offer_by_id(1)
    assert stored["ad_requirements_model"] == "ollama:fake" and stored["ad_requirements_prompt"] == req.prompt_id()
    assert len(stored["ad_requirements"]) == 2                              # raw items, checked again when read
    again = req.requirements_of(stored)
    assert again.reused and len(seen) == 2 and [r.label for r in again.requirements] == ["Python"]
    assert [d.reason for d in again.dropped] == ["quote not in the offer"]
    req.requirements_of(stored, refresh=True)
    assert len(seen) == 4
    storage.save_requirements("Bank", "a", [], "m", "other instructions")
    assert not req.requirements_of(storage.offer_by_id(1)).reused       # other fingerprint: extracted again


def test_a_failed_extraction_is_not_stored(monkeypatch, tmp_path):
    from job_watch.offers import storage
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "T", "description": AD,
                          "source": "career_site", "score": 30, "status": "new", "reasons": []}])
    fake_calls(monkeypatch, [], fail={1: "timeout"})
    assert req.requirements_of(storage.offer_by_id(1)).failure == "timeout"
    assert storage.offer_by_id(1)["ad_requirements"] is None


def test_markdown_and_typographic_marks_do_not_drop_a_quote():
    ad = "Expérience avec LangChain et/ou **pydantic-ai** (agents, chains, tools, memory, RAG)."
    quote = "Expérience avec LangChain et/ou pydantic-ai (agents, chains, tools, memory, RAG)."
    kept, dropped, notes = req.check_requirements([item(quote, "LangChain or pydantic-ai", category="tool")], ad)
    assert dropped == [] and len(kept) == 1
    assert quote_in("l’expérience « en équipe »", "Nous valorisons l'expérience \"en   équipe\".")
    assert quote_in("**pydantic-ai**", "Expérience avec pydantic-ai")
    assert not quote_in("Expérience avec LangChain ou pydantic-ai", ad)        # still word for word


def test_an_answer_that_is_not_a_list_fails_the_offer(monkeypatch):
    fake_calls(monkeypatch, [])
    monkeypatch.setattr(req, "_raw_items", lambda reply: None)
    assert req.extract_requirements(OFFER).failure == "invalid answer"


# ---------- llm.local_call: deadline and token limit ----------

class FakeStream:
    """A local model answering piece by piece; each piece takes `step` seconds of the fake clock."""

    def __init__(self, clock, pieces, step, done_reason="stop"):
        self.clock, self.pieces, self.step, self.done_reason = clock, pieces, step, done_reason
        self.closed, self.built = False, []

    def client(self, provider, model, think=None, max_tokens=None):
        self.built.append((provider, model, think, max_tokens))
        return self

    def stream(self, messages, **options):
        self.options = options
        try:
            for i, piece in enumerate(self.pieces):
                self.clock[0] += self.step
                last = i == len(self.pieces) - 1
                yield AIMessageChunk(content=piece, response_metadata={"done_reason": self.done_reason} if last else {})
        finally:
            self.closed = True


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(llm, "_monotonic", lambda: now[0])
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True)])
    return now


def test_local_call_returns_the_text_and_the_model(monkeypatch, clock):
    fake = FakeStream(clock, ['{"requirements"', ': []}'], step=10)
    monkeypatch.setattr(llm, "_client", fake.client)
    assert llm.local_call([("user", "x")], max_tokens=100, timeout=60, schema=req.Requirements) == \
        ('{"requirements": []}', "ollama:qwen3:8b")
    assert fake.built == [("ollama", "qwen3:8b", False, 100)]
    assert fake.options["format"]["title"] == "Requirements" and fake.closed


def test_a_model_that_keeps_reasoning_is_stopped_at_the_deadline(monkeypatch, clock):
    fake = FakeStream(clock, [""] * 1000, step=1)       # reasoning pieces: no content, never done
    monkeypatch.setattr(llm, "_client", fake.client)
    with pytest.raises(llm.LocalCallFailed, match="timeout"):
        llm.local_call([("user", "x")], max_tokens=100, timeout=180, think=True)
    assert fake.closed and 180 <= clock[0] <= 182               # the stream is closed, not read to the end


def test_an_answer_cut_by_the_token_limit_fails(monkeypatch, clock):
    fake = FakeStream(clock, ["must ; skill"], step=1, done_reason="length")
    monkeypatch.setattr(llm, "_client", fake.client)
    with pytest.raises(llm.LocalCallFailed, match="too long"):
        llm.local_call([("user", "x")], max_tokens=10, timeout=60)


# ---------- local-only guard ----------

@pytest.mark.parametrize("chain", [
    [("ollama", "qwen3:8b", True), ("gemini", "gemini-3.5-flash-lite", True)],
    [("gemini", "gemini-3.5-flash-lite", False), ("ollama", "qwen3:8b", True)],     # even disabled
])
def test_a_cloud_model_in_the_match_chain_stops_the_program(monkeypatch, tmp_path, chain):
    monkeypatch.setattr(config, "MATCH_CHAIN", chain)
    profile = tmp_path / "profile.md"
    profile.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(config, "PROFILE_PATH", profile)
    built = []
    monkeypatch.setattr(llm, "_client", lambda *args, **kwargs: built.append(args))
    with pytest.raises(SystemExit, match="gemini:gemini-3.5-flash-lite"):
        read_profile()
    with pytest.raises(SystemExit, match="only hold local models"):
        llm.local_call([("user", "x")], max_tokens=10, timeout=60)
    assert built == []                                          # no client built, not even the local one


def test_local_chain_reads_the_profile(monkeypatch):
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True), ("ollama", "other", False)])
    monkeypatch.setattr(config, "PROFILE_PATH", config.EXAMPLES_DIR / "profile_example.md")
    assert "## 6. Langues" in read_profile()
    assert llm.local_models(config.MATCH_CHAIN) == (("ollama", "qwen3:8b"),)


# ---------- techniques: focus, union, missed items ----------

PROFILE_LINES = ["Strong Python skills.", "Experience with a SIEM, ideally Splunk or QRadar.",
                 "At least 3 years in a SOC. German is a plus. Fluent English is required for this job.",
                 "A degree in computer science, information security or a related field, or equivalent experience.",
                 "Knowledge of network protocols, Windows and Linux internals, and of the usual attack techniques.",
                 "Experience writing detection rules and handling security incidents from triage to closure.",
                 "Good communication skills, in writing and orally, with technical and business teams alike.",
                 "Curiosity, rigor and the will to learn new tools and methods every week in a growing team."]
FULL_AD = "\n".join(["About us", "A great bank since 1850, with offices in many cities around the world.",
                     "Your profile", *PROFILE_LINES, "What we offer", "Free coffee and a gym."])


def test_focus_keeps_the_requirements_part_and_says_so():
    part, note = req.focus(FULL_AD)
    assert part.startswith("Your profile") and "Strong Python skills." in part
    assert "free coffee" not in part.casefold() and "since 1850" not in part
    assert note.startswith("focus: ") and "'Your profile'" in note


def test_focus_keeps_the_lines_about_conditions_outside_the_part():
    ad = FULL_AD.replace("About us", "About us\nA valid work permit for Switzerland is required.") + \
        "\nDriving licence B needed for site visits.\nCookies are permitted on this site."
    part, note = req.focus(ad)
    assert part.endswith("Other lines of the ad about conditions:\nA valid work permit for Switzerland is "
                         "required.\nDriving licence B needed for site visits.")
    assert "permitted" not in part and note.endswith(", and 2 line(s) about conditions")
    assert "Other lines" not in req.focus(FULL_AD)[0]              # none: nothing added


def test_focus_falls_back_on_the_whole_ad():
    assert req.focus("We hire. Python is needed.\nApply now.") == ("We hire. Python is needed.\nApply now.",
                                                                  "focus: no requirements heading, whole ad")
    short = "Your profile\nPython.\nWhat we offer\nCoffee."
    assert req.focus(short)[0] == short and "too short (20 characters)" in req.focus(short)[1]


def test_a_form_question_is_not_a_heading():
    # Proton 271: the form after the ad asked for a "profile", and the real heading was not known
    ad = "\n".join(["Your impact:", "You build products.", "What you will bring:", *PROFILE_LINES,
                    "What we offer:", "Food and drinks.", "Apply for this job", "Where are you located? Please state the country. *",
                    "Please share your LinkedIn profile / GitHub / Portfolio", "Anything else you want to share?"])
    part, note = req.focus(ad)
    assert "from 'What you will bring:'" in note and part.endswith(PROFILE_LINES[-1])
    assert not req.is_heading("Please share your LinkedIn profile / GitHub / Portfolio", ("profile",))
    assert not req.is_heading("You have a strong profile in security.", ("profile",))      # a sentence
    assert req.is_heading("What are we looking for?", ("looking for",))


def test_a_nice_to_have_heading_never_starts_the_focus():
    # Vontobel 331: "Nice to have:" started the focus, the must requirements before it were lost
    ad = "\n".join(["What would your role be?", "Develop backend services.", "What are we looking for?",
                    *PROFILE_LINES, "Nice to have:", "Exposure to distributed systems.", "Familiarity with Kafka.",
                    "What do we offer?", "Free lunch."])
    part, note = req.focus(ad)
    assert "from 'What are we looking for?'" in note
    assert PROFILE_LINES[0] in part and "Familiarity with Kafka." in part and "Free lunch" not in part
    only_nice = "\n".join(["Nice to have:", *PROFILE_LINES])
    assert req.focus(only_nice) == (only_nice, "focus: no requirements heading, whole ad")


def test_fewer_than_five_requirements_from_the_focus_are_extracted_again_on_the_whole_ad(monkeypatch):
    monkeypatch.setattr(config, "REQUIREMENTS_FOCUS", True)
    asked = []
    def ask(messages, models, log):
        asked.append(messages[1][1])
        if len(asked) == 1:
            return [item("Strong Python skills", "Python")], "gemini:a", None
        return [item("Strong Python skills", "Python"), item("At least 3 years in a SOC", "3 years in a SOC",
                                                             category="experience", min_years=3)], "gemini:a", None
    monkeypatch.setattr(req, "_ask_cloud", ask)
    use_chain(monkeypatch, [("gemini", "a")])
    monkeypatch.setattr(req, "only_local_left", lambda chain=None: False)
    lines = []
    extraction = req.extract_requirements(OfferInput(company="Bank", title="SOC Analyst", ad=FULL_AD), log=lines.append)
    assert "Only the requirements part" in asked[0] and "since 1850" in asked[1]
    assert "focus gave 1 requirements: whole ad" in lines
    assert [r.label for r in extraction.requirements] == ["Python", "3 years in a SOC"]


def test_the_local_path_also_extracts_again_on_the_whole_ad(monkeypatch):
    monkeypatch.setattr(config, "REQUIREMENTS_FOCUS", True)
    use_chain(monkeypatch, [("ollama", "qwen3:8b")])
    asked = []
    def ask_local(offer_prompt, log, chain):
        asked.append(offer_prompt)
        items = [item("Strong Python skills", "Python")]
        if len(asked) == 2:
            items.append(item("At least 3 years in a SOC", "3 years in a SOC", category="experience", min_years=3))
        return json.dumps({"requirements": items}), "ollama:qwen3:8b"
    monkeypatch.setattr(req, "_ask_local", ask_local)
    lines = []
    extraction = req.extract_requirements(OfferInput(company="Bank", title="SOC Analyst", ad=FULL_AD), log=lines.append)
    assert "Only the requirements part" in asked[0] and "since 1850" in asked[1]
    assert "focus gave 1 requirements: whole ad" in lines
    assert [r.label for r in extraction.requirements] == ["Python", "3 years in a SOC"]


def test_a_navigation_control_is_not_a_heading():
    # UBP 281: "MY PROFIL" (the account of the visitor) started the focus
    for line in ("MY PROFIL", "My profile", "Mon profil", "Mein Profil"):
        assert not req.is_heading(line, req._START_HEADINGS), line
    for line in ("Your profile", "Votre profil", "Dein Profil", "Profile"):
        assert req.is_heading(line, req._START_HEADINGS), line
    part, note = req.focus("\n".join(["MY PROFIL", "Job alerts", "About us", "A bank.", "Your profile",
                                       *PROFILE_LINES, "What we offer", "Coffee."]))
    assert "from 'Your profile'" in note


def test_focus_sends_the_part_but_quotes_are_checked_on_the_whole_ad(monkeypatch):
    monkeypatch.setattr(config, "REQUIREMENTS_FOCUS", True)
    seen = fake_cloud(monkeypatch, req.Requirements(requirements=[req.Requirement(**item("Strong Python skills", "Python"))]))
    offer = OfferInput(company="Bank", title="SOC Analyst", ad=FULL_AD)
    lines = []
    extraction = req.extract_requirements(offer, log=lines.append)
    prompt = seen[2][1][1]
    assert "since 1850" not in prompt and "Only the requirements part" in prompt
    assert [r.label for r in extraction.requirements] == ["Python"] and lines[0].startswith("focus: ")


def test_merge_drops_what_is_already_there():
    base = [item("Strong Python skills", "Python"), item("Experience with a SIEM", "SIEM", category="tool")]
    extra = [item("Strong Python skills", "python"),                                 # same label
             item("Experience with a SIEM, ideally Splunk", "SIEM experience", category="tool"),   # same thing
             item("German is a plus", "German", kind="nice", category="language")]
    assert [i["label"] for i in req.merge(base, extra)] == ["Python", "SIEM", "German"]


def test_union_asks_the_next_cloud_model_and_merges(monkeypatch):
    monkeypatch.setattr(config, "REQUIREMENTS_UNION", True)
    replies = {"a": [item("Strong Python skills", "Python")],
               "b": [item("Strong Python skills", "Python"), item("German is a plus", "German", kind="nice")]}
    asked = []
    def ask(messages, models, log):
        asked.append(models)
        return replies[models[0][1]], f"gemini:{models[0][1]}", None
    monkeypatch.setattr(req, "_ask_cloud", ask)
    use_chain(monkeypatch, [("gemini", "a"), ("gemini", "b"), *LOCAL_ONLY])
    monkeypatch.setattr(req, "only_local_left", lambda chain=None: False)
    extraction = req.extract_requirements(OFFER)
    assert asked == [(("gemini", "a"), ("gemini", "b")), (("gemini", "b"),)]
    assert [r.label for r in extraction.requirements] == ["Python", "German"]
    assert extraction.model == "gemini:a+gemini:b"


def test_missed_pass_asks_the_same_model_with_the_list(monkeypatch):
    monkeypatch.setattr(config, "REQUIREMENTS_MISSED_PASS", True)
    asked = []
    def ask(messages, models, log):
        asked.append((models, messages[1][1]))
        if len(asked) == 1:
            return [item("Strong Python skills", "Python")], "gemini:a", None
        return [item("German is a plus", "German", kind="nice"), item("Strong Python skills", "Python")], "gemini:a", None
    monkeypatch.setattr(req, "_ask_cloud", ask)
    use_chain(monkeypatch, [("gemini", "a"), ("gemini", "b")])
    monkeypatch.setattr(req, "only_local_left", lambda chain=None: False)
    extraction = req.extract_requirements(OFFER)
    assert asked[1][0] == (("gemini", "a"),) and "<extracted>" in asked[1][1] and "Python" in asked[1][1]
    assert [r.label for r in extraction.requirements] == ["Python", "German"]


def test_the_techniques_change_the_fingerprint(monkeypatch):
    before = req.prompt_id()
    monkeypatch.setattr(config, "REQUIREMENTS_FOCUS", not config.REQUIREMENTS_FOCUS)
    assert req.prompt_id() != before


# ---------- eligibility conditions ----------

ELIGIBILITY_AD = ("Your profile\nPython.\nWhat we offer\nA stipend.\nBe sure to meet the eligibility criteria\n"
                  "You are a national of a member state.\nBy the deadline, you have a master's degree with 2 years "
                  "of professional experience since graduation. You are not eligible with only a bachelor's degree.\n"
                  "You have never had a contract with us before.")


def test_focus_keeps_the_eligibility_lines_after_the_benefits():
    part, note = req.focus(ELIGIBILITY_AD.replace("Python.", "Python. " + "x" * 700))
    lines = part.split("Other lines of the ad about conditions:\n")[1].splitlines()
    assert lines == ["Be sure to meet the eligibility criteria", "You are a national of a member state.",
                     ELIGIBILITY_AD.splitlines()[6]]                 # degree and years since graduation
    assert note.endswith(", and 3 line(s) about conditions")


def test_eligibility_fields_are_checked_and_corrected():
    ad = ("Title: Senior Data Engineer. You hold a master's degree or equivalent. At least 2 years of professional "
          "experience since graduation. Available immediately. Strong Python skills.")
    kept, dropped, notes = req.check_requirements([
        {**item("Senior Data Engineer", "Senior position", category="other"), "condition": "seniority"},
        {**item("You hold a master's degree or equivalent", "Master's degree", category="education",
                options=["master's degree", "equivalent"]), "condition": "degree", "degree": "master"},
        {**item("At least 2 years of professional experience since graduation", "2 years after the degree",
                category="experience", min_years=2), "after_degree": True},
        {**item("Available immediately", "Available immediately", category="other"), "condition": "availability"},
        {**item("Strong Python skills", "Python"), "after_degree": True, "degree": "bachelor"},     # both wrong
        {**item("Strong Python skills", "Python 2"), "condition": "driving"}], ad)            # not a condition
    assert [(r.condition, r.degree, r.after_degree) for r in kept] == [
        ("seniority", "", False), ("degree", "master", False), ("", "", True), ("availability", "", False),
        ("", "", False)]
    assert notes == ["Python: after_degree without a number of years, removed",
                     "Python: degree bachelor without the condition degree, removed"]
    assert [d.reason for d in dropped] == ["invalid condition"]


def test_requirements_stored_before_the_eligibility_fields_are_read_as_before():
    stored = [item("Strong Python skills", "Python")]                 # no condition, degree, after_degree
    [kept], dropped, _ = req.check_requirements(stored, AD)
    assert dropped == [] and (kept.condition, kept.degree, kept.after_degree) == ("", "", False)


def test_the_examples_of_the_instructions_are_valid_requirements():
    answers = [json.loads(line) for line in req.EXAMPLES.splitlines() if line.startswith("{")]
    assert all(req.Requirement.model_validate(a) for a in answers)
    assert {a.get("condition") for a in answers} >= {"degree", "seniority", "work_permit", "availability"}
    assert any(a.get("after_degree") for a in answers)
    assert "critical or high-availability" in req.RULES and "never a skill" in req.RULES


# The facts of the whole ad (AdFacts), given by the same extraction call
ROLES = {"target": [{"name": "SOC analyst", "description": "monitors alerts"}],
         "secondary": [{"name": "DevSecOps engineer"}], "excluded": [{"name": "Sales engineer"}]}


@pytest.fixture
def roles(monkeypatch):
    from job_watch.offers.criteria import Roles
    monkeypatch.setattr(config.SETTINGS, "roles", Roles.model_validate(ROLES))


def test_the_facts_of_the_whole_ad_are_checked_field_by_field(roles):
    facts, notes = req.check_facts({"role_class": "targeted", "degree": {"level": "master", "required": True},
                                    "seniority": "chief", "required_languages": [["DE"], ["de"], ["en", "fr"]]})
    assert facts == req.AdFacts(role_class="targeted", degree=req.DegreeAsked(level="master", required=True),
                                seniority="unknown", required_languages=[["de"], ["en", "fr"]])
    assert notes == ["seniority chief invalid, unknown"]
    facts, notes = req.check_facts({"required_languages": [["German"]], "degree": "master"})
    assert facts == req.AdFacts() and len(notes) == 2                    # not ISO codes, not the schema: unknown
    assert req.check_facts(None) == (req.AdFacts(), [])
    off = {"role_class": "off_target", "role_evidence": "Design RF chips"}
    assert req.check_facts(off, roles_given=False)[0].role_class == "unknown"


def test_the_extraction_sends_the_role_names_only_and_stores_the_facts_with_the_requirements(roles, monkeypatch,
                                                                                              tmp_path):
    from job_watch.offers import storage
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "SOC Analyst", "description": AD,
                          "source": "career_site", "score": 30, "status": "new", "reasons": []}])
    seen = fake_cloud(monkeypatch, req.Requirements(
        requirements=[req.Requirement(**item("Strong Python skills", "Python"))], role_class="targeted",
        degree=req.DegreeAsked(level="bachelor", required=False), seniority="junior", required_languages=[["en"]]))
    extraction = req.requirements_of(storage.offer_by_id(1))
    prompt = str(seen[2])
    assert "target roles: SOC analyst" in prompt and "secondary roles: DevSecOps engineer" in prompt
    assert "excluded roles: Sales engineer" in prompt and "monitors alerts" not in prompt   # names only
    assert extraction.facts == req.AdFacts(role_class="targeted", degree=req.DegreeAsked(level="bachelor"),
                                           seniority="junior", required_languages=[["en"]])
    stored = storage.offer_by_id(1)
    assert stored["ad_facts"]["role_class"] == "targeted"
    again = req.requirements_of(stored)                                  # no call: read and checked again
    assert again.reused and again.facts == extraction.facts and req.stored_facts(stored) == extraction.facts


def test_requirements_stored_before_the_facts_read_as_none(monkeypatch, tmp_path):
    from job_watch.offers import storage
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "offers.db")
    storage.save_offers([{"company": "Bank", "key": "a", "link": "", "title": "T", "description": AD,
                          "source": "career_site", "score": 30, "status": "new", "reasons": []}])
    storage.save_requirements("Bank", "a", [item("Strong Python skills", "Python")], "m", req.prompt_id())
    stored = storage.offer_by_id(1)
    assert stored["ad_facts"] is None and req.stored_facts(stored) is None
    assert req.requirements_of(stored).facts is None                     # no effect on the label


def test_the_version_of_the_schema_and_the_roles_are_part_of_the_fingerprint(roles, monkeypatch):
    assert req.SCHEMA_VERSION == 3
    before = req.prompt_id()
    monkeypatch.setattr(req, "SCHEMA_VERSION", req.SCHEMA_VERSION + 1)
    assert req.prompt_id() != before                                     # requirements extracted again
    monkeypatch.setattr(req, "SCHEMA_VERSION", req.SCHEMA_VERSION - 1)
    assert req.prompt_id() == before
    from job_watch.offers.criteria import Roles
    monkeypatch.setattr(config.SETTINGS, "roles", Roles())
    assert req.prompt_id() != before and req.roles_prompt() == "<roles>\nnone given\n</roles>"
    schema = req.Requirements.model_json_schema()
    assert schema["required"] == ["requirements", *req.FACT_FIELDS]       # every field asked of the model


def test_off_target_senior_and_vague_years_need_a_quote_of_the_ad(roles):
    text = "SOC Analyst\nYou will design RF chips. Senior position. Several years of experience. Experience with Docker."
    def facts(**raw):
        return req.check_facts(raw, text=text)[0]
    assert facts(role_class="off_target", role_evidence="You will design RF chips").role_class == "off_target"
    assert facts(role_class="off_target").role_class == "unknown"                         # no quote
    assert facts(role_class="off_target", role_evidence="You will sell cars").role_class == "unknown"   # not in the ad
    assert facts(seniority="senior", seniority_evidence="Senior position").seniority == "senior"
    assert facts(seniority="lead", seniority_evidence="").seniority == "unknown"
    assert facts(seniority="junior").seniority == "junior"                                 # no quote needed
    assert facts(experience_vague=True, experience_evidence="Several years of experience").experience_vague
    assert not facts(experience_vague=True, experience_evidence="Experience with Docker").experience_vague
    assert not facts(experience_vague=True).experience_vague


def test_facts_stored_by_the_schema_before_still_read_without_errors(roles):
    version_2 = {"role_class": "off_target", "degree": {"level": "master", "required": True}, "seniority": "senior",
                 "required_languages": ["de", "en"]}
    facts, notes = req.check_facts(version_2, text="SOC Analyst")
    assert facts.role_class == "unknown" and facts.seniority == "unknown"       # no evidence then: unknown
    assert facts.required_languages == [["de"], ["en"]] and facts.degree.level == "master"
    stored = {"company": "Bank", "title": "SOC Analyst", "description": "An ad.", "ad_facts": version_2}
    assert req.stored_facts(stored).required_languages == [["de"], ["en"]]
    assert req.stored_facts({**stored, "ad_facts": None}) is None


def test_the_prompt_asks_the_lowest_degree_groups_of_languages_and_evidence():
    for words in ("the LOWEST level of degree", '"Bachelor\'s or master\'s degree" is bachelor',
                  '"master\'s or PhD"\n  is master', '"or equivalent experience", "or equivalent"',
                  '[["en", "fr", "es"]]', 'plain\n  "experience with X" or "connaissance de X" without such a word is false',
                  "role_evidence", "seniority_evidence", "experience_evidence",
                  "the core work is in another domain"):
        assert words in req.RULES, words


def test_the_focus_keeps_the_section_of_the_job_before_the_requirements():
    ad = "\n".join(["About us", "A bank since 1850.", "Your tasks", "Design RF chips for satellites.",
                    "Your profile", *PROFILE_LINES, "What we offer", "Coffee."])
    part, note = req.focus(ad)
    assert part.startswith(req.JOB_INTRO) and "Design RF chips" in part and "since 1850" not in part
    assert "Coffee" not in part and "characters of the job before it" in note


def test_a_quote_of_evidence_is_found_whatever_its_whitespace_quotes_dashes_and_ellipsis(roles):
    text = ("Robotics Systems Engineer\nYou will design the motion-control software\nof our  "
            "“industrial” robots — from prototype to production.")
    def kept(quote):
        return req.check_facts({"role_class": "off_target", "role_evidence": quote}, text=text)[0].role_class
    for quote in ("you will design the motion–control software of our \"industrial\" robots",   # dash, quotes
                  "You will design the motion-control software\n of our industrial robots…",     # line break, ellipsis
                  "“design the motion-control software of our ‘industrial’ robots...”",           # wrapped in quotes
                  "robots - from prototype to production"):
        assert kept(quote) == "off_target", quote
    for quote in ("You will design the robots of our factory",          # words not in the ad
                  "design the software of our robots",                  # words of the ad, not next to each other
                  "motion-control … production",                        # an elision
                  "industrial robots!"):                                # under 4 words: compared as before
        assert kept(quote) == "unknown", quote
    assert req.evidence_in("from prototype to production", text) and not req.evidence_in("to production lines", text)


def stored_offer(facts, ad="SOC Analyst\nYou will monitor alerts. You will design RF chips for satellites."):
    return {"company": "Acme", "key": "k", "title": "SOC Analyst", "location": "", "description": ad,
            "ad_facts": facts}


def test_a_stored_role_class_survives_a_rescore_with_roles_configured(roles):
    assert req.stored_facts(stored_offer({"role_class": "targeted"})).role_class == "targeted"     # no quote needed
    assert req.stored_facts(stored_offer({"role_class": "adjacent"})).role_class == "adjacent"
    off = {"role_class": "off_target", "role_evidence": "design RF chips for satellites"}
    assert req.stored_facts(stored_offer(off)).role_class == "off_target"
    assert req.stored_facts(stored_offer({"role_class": "off_target"})).role_class == "unknown"     # no quote


def test_without_roles_configured_a_stored_role_class_is_unknown(monkeypatch):
    from job_watch.offers.criteria import Roles
    monkeypatch.setattr(config.SETTINGS, "roles", Roles())
    assert req.stored_facts(stored_offer({"role_class": "targeted"})).role_class == "unknown"


# Match refinement: vague experience in other words, ranges of years, schools of a degree. Fictitious ads only.
def test_vague_years_accept_a_depth_of_experience_in_english_and_french(roles):
    quotes = ("Significant IAM experience", "Solid experience in network security", "Extensive experience with SIEM",
              "Proven experience designing automations", "Strong experience with Kubernetes",
              "In-depth experience of PKI", "Advanced EDR and Intune experience",
              "Hands-on experience in production", "LLMs already delivered in production",
              "Autonomous ownership in production", "Expérience significative en IAM",
              "Solide expérience en cybersécurité", "Expérience poussée des pare-feux",
              "Expérience approfondie de Linux", "Expérience avérée en gestion des identités",
              "Expérience confirmée en DevOps", "Expérience en production sur Kubernetes")
    text = "\n".join(("Engineer", *quotes, "Experience with Docker", "Connaissance de Python"))
    for quote in quotes:
        facts = req.check_facts({"experience_vague": True, "experience_evidence": quote}, text=text)[0]
        assert facts.experience_vague, quote
    for quote in ("Experience with Docker", "Connaissance de Python"):
        facts = req.check_facts({"experience_vague": True, "experience_evidence": quote}, text=text)[0]
        assert not facts.experience_vague, quote


def test_a_requirement_of_deep_experience_counts_as_several_years():
    def one(quote, **fields):
        r = req.Requirement(quote=quote, kind=fields.get("kind", "must"), category=fields.get("category", "experience"),
                            label=quote[:40], options=[], min_years=fields.get("min_years"), level="")
        return req.deep_experience([r])
    for quote in ("Significant IAM experience", "Proven experience designing and maintaining automations",
                  "LLMs already delivered in production", "Advanced EDR and Intune experience",
                  "Expérience significative en IAM", "Expérience approfondie de Linux"):
        assert one(quote), quote
    for quote in ("Experience with Docker", "Connaissance de Python", "Production backend experience",
                  "Hands-on experience with Terraform", "Expérience en production"):
        assert one(quote) is None, quote                            # a context, not a duration
    assert one("Significant IAM experience", kind="nice") is None
    assert one("Strong Python skills", category="skill") is None
    assert one("Significant experience, 3 years", min_years=3) is None


def test_a_range_of_years_gives_its_lower_bound():
    for quote in ("5 to 8 years of experience", "5-8 ans d'expérience", "5–8 years of experience",
                  "between 5 and 8 years of experience", "entre 5 et 8 ans d'expérience", "5 - 8 years in IT",
                  "five to eight years of experience", "5 to 8+ years of experience"):
        assert req.range_lower(quote) == 5, quote
    for quote in ("5+ years of experience", "2-3 days per week", "8 to 5 years", "Experience with Docker"):
        assert req.range_lower(quote) is None, quote
    text = "Platform Support Engineer\n5 to 8 years of experience in IT support, Linux and ITIL\nBetween 2 and 3 years"
    kept, _, notes = req.check_requirements([
        item("5 to 8 years of experience in IT support, Linux and ITIL", "IT support experience", category="experience"),
        item("5 to 8 years of experience in IT support, Linux and ITIL", "Linux", category="skill"),
        item("Between 2 and 3 years", "Experience", category="experience", min_years=3),
        item("5 to 8 years of experience in IT support, Linux and ITIL", "ITIL", category="tool", min_years=8)], text)
    assert [r.min_years for r in kept] == [5, None, 2, 5]           # a shared quote adds no years to Linux
    assert notes == ["IT support experience: min_years none -> 5, lower bound of the range",
                     "Experience: min_years 3 -> 2, lower bound of the range",
                     "ITIL: min_years 8 -> 5, lower bound of the range"]


def test_the_prompt_asks_ranges_schools_and_deep_experience():
    for words in ('"between 3 and 5 years", "entre 3 et 5 ans" give 3', '"Master\n  (HES, university or EPF)"',
                  '"Master HES/Uni" are master, required true', '"already delivered"', '"en production"',
                  "they are not options"):
        assert words in req.RULES, words


def test_the_years_required_by_the_whole_ad_need_a_quote_that_requires_them(roles):
    text = ("Platform Support Engineer L2\n5 to 8 years of experience in technical support, particularly in security "
            "operations\n3 years in a SOC is a plus\n3 years in a SOC\nUn atout: 2 ans en IAM")
    def years(value, quote):
        found = req.check_facts({"min_years_required": value, "min_years_evidence": quote}, text=text)[0]
        return found.min_years_required, found.min_years_evidence
    quote = "5 to 8 years of experience in technical support"
    assert years(5, quote) == (5, quote)
    assert years(8, quote) == (5, quote)                                 # a range: its lower bound
    assert years(3, "3 years in a SOC is a plus") == (None, "")          # optional: not required
    assert years(2, "Un atout: 2 ans en IAM") == (None, "")
    assert years(6, quote) == (5, quote)                                 # a range states its lower bound
    assert years(4, "3 years in a SOC") == (None, "")                    # a number the quote does not state
    assert years(5, "5 years of Rust experience") == (None, "")          # not in the ad
    assert years(5, "") == (None, "")
    assert years(None, quote) == (None, "")
    assert req.check_facts({}, text=text)[0].min_years_required is None  # facts stored before the field


def test_the_prompt_asks_the_years_required_by_the_whole_ad():
    for words in ("min_years_required: the lowest number of years", '"3 years is a plus"', "min_years_evidence"):
        assert words in req.RULES, words
    assert "min_years_required" in req.FACTS_TASK and '"years evidence"' in req.DRAFT_TASK
    assert "min_years_required" in req.AdFactsAnswer.model_json_schema()["required"]



def test_vague_experience_is_general_deep_or_none_from_its_quote():
    kinds = {"several years of professional experience": ("general", ""),
             "Plusieurs années d'expérience professionnelle": ("general", ""), "Profil confirmé": ("general", ""),
             "Experienced professional": ("general", ""), "Proven professional experience": ("general", ""),
             "Expérience confirmée": ("general", ""), "Mehrjährige Berufserfahrung": ("general", ""),
             "Strong Kubernetes experience": ("deep", "Kubernetes"),
             "Solide expérience en PHP moderne": ("deep", "PHP"),
             "Hands-on EDR/EPP experience": ("deep", "EDR/EPP"),
             "Expérience confirmée en DevOps": ("deep", "DevOps"),
             "Several years of experience in IT security": ("deep", "IT"),
             "Kubernetes experience, strong": ("deep", "Kubernetes"),
             "Expérience solide en sécurité réseau": ("deep", "sécurité réseau")}
    for quote, (kind, name) in kinds.items():
        found = req.vague_experience(quote)
        assert found is not None and (found.kind, found.name) == (kind, name), quote
    for quote in ("Strong software engineering skills", "Solid understanding of SQL", "Connaissances solides en Python",
                  "Maîtrise approfondie de Java", "Fundierte Kenntnisse in Linux", "Première expérience significative",
                  "A first professional experience or internship", "Erste Berufserfahrung", "Experience with Docker",
                  "Strong graduate profile"):
        assert req.vague_experience(quote) is None, quote
    assert req.vague_experience("Production backend experience", req.DEEP_EXPERIENCE) is None   # a context only
