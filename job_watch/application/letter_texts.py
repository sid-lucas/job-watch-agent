"""Step 3, brick 2: the texts of the cover letter, written by the models and checked by the code.

Two separate calls, placed by the data they read:
- public texts (letter_public.py): the company paragraph, the growth sentence and the reference read
  the ad only: LETTER_PUBLIC_CHAIN, cloud first, local fallback;
- the contribution paragraph reads the profile (personal data): LETTER_LOCAL_CHAIN, local models
  only (llm.local_call: a cloud model in that chain stops the program before any call).

The local model reads the title and company of the offer, the must requirements of the ad that the
matching found covered or partial (with the profile line that shows each; missing ones are never
shown), the exact titles of the degrees, and the numbered lines of the profile. It answers the ids of
the requirements answered, the ids of the profile lines used, then the text (ContributionText).
Checks in code: ids exist, named tools in the cited lines, no id in the text, word budget, forbidden
phrases, claims refused for a junior ("expertise"...), and restraint element by element: no mastery
word in a sentence about an element of a cited line marked [Cours], [En cours], "(ancien)" or
"(léger)". Refused texts are asked again with the reasons, at a higher temperature with a new seed;
a text still refused is a hole (letter.py shows a visible mark in its place).
"""
from collections.abc import Callable
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_watch import config
from job_watch.application import letter_checks as checks
from job_watch.application.letter_checks import Attempt, TextCheck, sampling, write_with_checks
from job_watch.application.letter_lang import LetterLanguage, LocalExample
from job_watch.application.letter_public import COMPANY, GROWTH, public_texts
from job_watch.llm import LocalCallFailed, local_call, local_models
from job_watch.matching.compare import Matched
from job_watch.matching.profile import ProfileLine, _words, degrees, elements, numbered, profile_lines, section_key

CONTRIBUTION = "CONTRIBUTION_PARAGRAPH"
TEXTS = {COMPANY: "company_paragraph", CONTRIBUTION: "contribution_paragraph", GROWTH: "growth_sentence"}


class ContributionText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirements: list[str] = Field(description="Ids of the requirements the text answers (r1...)")
    profile_lines: list[str] = Field(description="Ids of the profile lines the text uses (L1...)")
    text: str


class LetterTexts(BaseModel):
    texts: dict[str, str] = {}  # tag -> accepted text (plain text, escaped for Typst when inserted)
    reference: str = ""         # kept only when checked
    reference_note: str = ""    # why there is none
    attempts: list[Attempt] = []
    holes: list[TextCheck] = []  # texts still refused after the new calls: last version, with the reasons
    models: list[str] = []      # the model of the public texts, then the local one
    failure: str = ""           # no texts at all (no ad text, nothing to write about, a call failed)

    @property
    def calls(self) -> int:
        return len(self.attempts)


# ---------- the local prompt ----------

RULES = """Role: you write one short text of a cover letter for one job offer, in {language}: what the
candidate brings to this job. The code writes the rest of the letter and checks the text.

Sources, the only facts you may use:
- <job>: the title of the job and the company.
- <requirements>: must requirements of the ad that the profile shows, each with an id (r1...) and
  the profile line that shows it.
- <degrees>: the titles of the degrees of the candidate. Write a degree exactly as here, never
  another name or field.
- <profile>: the profile of the candidate, one numbered line each: "L12 [section] text".

The text, {contribution_min} to {contribution_max} words, linked to the requirements, facts from
<profile> only. Give first requirements: the ids of the requirements answered; profile_lines: the ids
of every line you used; then the text. The ids go in those fields only, never in the text.
Never claim a tool, skill, field or experience that is not written in the lines you cite.
Never write administrative facts (work permit, nationality, availability, rate, driving licence):
the letter has them.

The code refuses the text when:
- it names a tool or technology that the lines cited do not name;
- an id does not exist, or an id (L12, r2) is written in the text;
- its number of words is outside its range;
- it claims {claims} (the candidate is junior);
- a line used is marked [Cours], [En cours], "(ancien)" or "(léger)" and a sentence about that element
  uses words of mastery ({mastery}): say it modestly instead (a course, first steps, used a little);
- it contains one of: {forbidden}.
Style: {style}
Answer with the JSON of the schema only."""


def _example(example: LocalExample) -> str:
    return (f"<job>\n{example.job}\n</job>\n<requirements>\n{example.requirements}\n</requirements>\n"
            f"<degrees>\n{example.degrees}\n</degrees>\n<profile>\n{example.profile}\n</profile>\n"
            f"Answer:\n{json.dumps(example.answer, ensure_ascii=False)}")


def system_prompt(language: LetterLanguage, budgets: dict[str, tuple[int, int]]) -> str:
    rules = RULES.format(language=language.writing_language, contribution_min=budgets[CONTRIBUTION][0],
                         contribution_max=budgets[CONTRIBUTION][1],
                         claims=", ".join(f'"{w}"' for w in language.contribution_forbidden),
                         mastery=", ".join(f'"{w}"' for w in language.mastery_words),
                         forbidden=", ".join(f'"{p}"' for p in language.forbidden_phrases), style=language.style)
    examples = "\n\n".join(f"Example {n} (fictitious):\n{_example(e)}" for n, e in enumerate(language.local_examples, 1))
    return f"{rules}\n\n{examples}" if examples else rules


def shown_requirements(results: list[Matched]) -> dict[str, Matched]:
    """The must requirements the profile shows (covered or partial), by id r1...: the missing ones are
    never shown, so the letter cannot be tempted to talk about them."""
    shown = [m for m in results if m.kind == "must" and m.verdict in ("covered", "partial")]
    return {f"r{n}": m for n, m in enumerate(shown, 1)}


def user_prompt(offer: dict, requirements: dict[str, Matched], lines: list[ProfileLine],
                all_lines: list[ProfileLine] | None = None) -> str:
    """The lines sent (their ids of the whole profile); the degrees from the whole profile."""
    listed = "\n".join(f"{rid} {m.label}{f' ({m.option})' if m.option else ''} | profile: {m.line.id if m.line else '-'}"
                       for rid, m in requirements.items())
    return (f"<job>\n{offer['title']} @ {offer['company']}\n</job>\n<requirements>\n{listed}\n</requirements>\n"
            f"<degrees>\n{chr(10).join(degrees(all_lines or lines)) or '-'}\n</degrees>\n"
            f"<profile>\n{numbered(lines)}\n</profile>")


def max_tokens(think: bool) -> int:
    """Tokens a local call of the contribution may generate: more with reasoning."""
    return config.LETTER_LOCAL_MAX_TOKENS if think else config.LETTER_LOCAL_MAX_TOKENS_NO_THINK


def ask(messages: list, number: int, log: Callable[[str], None]) -> tuple[dict, str]:
    """(raw answer, model) of the local models of LETTER_LOCAL_CHAIN, with reasoning when MATCH_THINK
    (cut by the token limit or the deadline: one call without it). Raises LocalCallFailed."""
    def call(think: bool) -> tuple[str, str]:
        what = "reasoning" if think else "no reasoning"
        log(f"local call {number} ({what}) started")
        answer = local_call(messages, max_tokens=max_tokens(think), timeout=config.LETTER_TIMEOUT,
                            think=think, schema=ContributionText, chain=config.LETTER_LOCAL_CHAIN,
                            num_ctx=config.LETTER_LOCAL_NUM_CTX, **sampling(number))
        log(f"local call {number} ({what}) done | {answer[1]}")
        return answer

    try:
        text, model = call(config.MATCH_THINK)
    except LocalCallFailed as failure:
        if failure.reason not in ("too long", "timeout") or not config.MATCH_THINK:
            raise
        log(f"reasoning {failure.reason}: one call without reasoning instead")
        text, model = call(False)
    try:
        raw = json.loads(text)
    except ValueError:
        raise LocalCallFailed("invalid answer") from None
    if not isinstance(raw, dict):
        raise LocalCallFailed("invalid answer")
    return raw, model


# ---------- checks of the contribution ----------

def mastery_problems(text: str, lines: list[ProfileLine], mastery_words: tuple[str, ...]) -> list[str]:
    """A mastery word in a sentence that names an element shown as weak in a cited line."""
    weak = [(element, line) for line in lines for element in elements(line.text) if element.weak and element.words]
    problems = []
    for sentence in checks.sentences(text):
        claims = [word for word in mastery_words if checks.has(word, sentence)]
        if not claims:
            continue
        named = _words(sentence)
        for element, line in weak:
            shared = element.words & named
            if shared:
                problems.append(f"{claims[0]!r} about {', '.join(sorted(shared))}, shown as {element.level.text()} "
                                f"in {line.id}: say it modestly (a course, first steps, used a little)")
    return problems


def check_contribution(raw: dict, requirements: dict[str, Matched], lines: dict[str, ProfileLine],
                       language: LetterLanguage, budgets: dict[str, tuple[int, int]]) -> TextCheck:
    try:
        part = ContributionText.model_validate(raw)
    except ValidationError:
        return TextCheck(tag=CONTRIBUTION, text="", sources=[], problems=["answer outside the schema"])
    problems = checks.id_problems(part.requirements, set(requirements), "a requirement id")
    problems += checks.id_problems(part.profile_lines, set(lines), "a profile line id")
    if not any(r in requirements for r in part.requirements):
        problems.append("no requirement answered: give the ids of the requirements the text answers")
    cited = [lines[i] for i in part.profile_lines if i in lines]
    if not cited:
        problems.append("no valid source: cite the profile lines used")
    text = " ".join(part.text.split())
    problems += [f"{term!r} is not in the profile lines cited: remove it or cite a line that names it"
                 for term in checks.invented_terms(text, [line.text for line in cited], config.LETTER_TECH_TERMS,
                                                   language.equivalent_terms)]
    problems += checks.id_problems_in_text(text)
    problems += checks.length_problems(text, budgets[CONTRIBUTION])
    problems += checks.forbidden_problems(text, language.forbidden_phrases)
    problems += [f"claim {word!r}: the candidate is junior, describe what was done instead"
                 for word in language.contribution_forbidden if checks.has(word, text)]
    problems += mastery_problems(text, cited, language.mastery_words)
    return TextCheck(tag=CONTRIBUTION, text=text, sources=[*part.requirements, *part.profile_lines], problems=problems)


def tokens(text: str) -> int:
    """Estimated tokens of a text (LETTER_TOKEN_CHARS characters each, on the safe side)."""
    return -(-len(text) // config.LETTER_TOKEN_CHARS)


def context_use(offer: dict, requirements: dict[str, Matched], lines: list[ProfileLine], language: LetterLanguage,
                budgets: dict[str, tuple[int, int]], all_lines: list[ProfileLine] | None = None) -> dict[str, int]:
    """Estimated tokens of each part of the contribution prompt (the lines sent; the degrees read from
    all_lines), and the tokens the first call may generate (MATCH_THINK: with reasoning)."""
    user = user_prompt(offer, requirements, lines, all_lines)
    part = lambda tag: user.split(f"<{tag}>")[1].split(f"</{tag}>")[0]     # noqa: E731
    parts = {"rules and example": tokens(system_prompt(language, budgets)), "profile": tokens(part("profile")),
             "requirements": tokens(part("requirements")), "degrees": tokens(part("degrees")),
             "job": tokens(part("job"))}
    return {**parts, "generated (max)": max_tokens(config.MATCH_THINK)}


def context_problem(use: dict[str, int]) -> str:
    """Empty when the prompt and the generated tokens fit in LETTER_LOCAL_NUM_CTX; else what is too big."""
    total = sum(use.values())
    if total <= config.LETTER_LOCAL_NUM_CTX:
        return ""
    detail = ", ".join(f"{name} ~{count}" for name, count in sorted(use.items(), key=lambda item: -item[1]))
    return (f"the contribution prompt does not fit in LETTER_LOCAL_NUM_CTX ({config.LETTER_LOCAL_NUM_CTX} tokens): "
            f"~{total} needed ({detail})")


def _is_projects(line: ProfileLine) -> bool:
    return section_key(line.section).startswith(("projet", "project"))


def sent_lines(results: list[Matched], all_lines: list[ProfileLine], unlinked_projects: bool = True) -> list[ProfileLine]:
    """The part of the profile sent for the contribution, with the ids of the whole profile, in its
    order: the lines the matching linked to a requirement covered or partial (with the sub-heading
    "### ..." they are under: the job or the project they belong to), the education section, and the
    projects section (only its lines linked to a requirement when unlinked_projects is False)."""
    linked = {m.line.id for m in results if m.line and m.verdict in ("covered", "partial")}
    keep, heading = set(linked), None
    for line in all_lines:
        if heading is not None and heading.section != line.section:
            heading = None
        if line.text.startswith("###"):
            heading = line
        elif line.id in linked and heading is not None:
            keep.add(heading.id)
        if section_key(line.section) == "formation" or (unlinked_projects and _is_projects(line)):
            keep.add(line.id)
    return [line for line in all_lines if line.id in keep]


def contribution_text(offer: dict, requirements: dict[str, Matched], results: list[Matched], profile: str,
                      language: LetterLanguage, budgets: dict[str, tuple[int, int]],
                      log: Callable[[str], None]) -> checks.Written:
    """The contribution, from part of the profile: sent_lines(); when it does not fit in
    LETTER_LOCAL_NUM_CTX, without the projects not linked to a requirement; else a failure that gives
    the size of each part (never a prompt that Ollama would cut)."""
    all_lines = profile_lines(profile)
    for unlinked_projects in (True, False):
        sent = sent_lines(results, all_lines, unlinked_projects)
        use = context_use(offer, requirements, sent, language, budgets, all_lines)
        problem = context_problem(use)
        if not problem:
            break
        if unlinked_projects:
            log("too big for the context: the projects not linked to a requirement are left out")
    if problem:
        return checks.Written(failure=problem)
    prompt = sum(use.values()) - use["generated (max)"]
    log(f"profile lines sent: {len(sent)} of {len(all_lines)} (~{use['profile']} tokens); prompt ~{prompt} tokens + "
        f"{use['generated (max)']} generated at most, context {config.LETTER_LOCAL_NUM_CTX}")
    lines = {line.id: line for line in sent}            # only the lines sent can be cited
    messages = [("system", system_prompt(language, budgets)),
                ("user", user_prompt(offer, requirements, sent, all_lines))]
    return write_with_checks("local", messages, [CONTRIBUTION], TEXTS, lambda m, n: ask(m, n, log),
                             lambda raw, tags: [check_contribution(raw, requirements, lines, language, budgets)], log)


# ---------- the texts of one letter ----------

def write_texts(offer: dict, results: list[Matched], profile: str, language: LetterLanguage,
                research: list[str] | None = None, budgets: dict[str, tuple[int, int]] | None = None,
                log: Callable[[str], None] = lambda line: None) -> LetterTexts:
    """The three texts and the reference: the public ones from the ad only, the contribution from the
    profile on local models only. A text still refused is a hole; failure when a call fails."""
    local_models(config.LETTER_LOCAL_CHAIN)     # a cloud model there stops the program before any call
    budgets = budgets or config.LETTER_WORDS
    ad = (offer.get("description") or "").strip()[:config.LETTER_AD_MAX_CHARS]
    if not ad:
        return LetterTexts(failure="no ad text stored for this offer")
    requirements = shown_requirements(results)
    if not requirements:
        return LetterTexts(failure="no must requirement of the ad is shown by the profile: nothing to write about")
    public = public_texts(ad, research or [], language, budgets, log)        # the ad only: may go to the cloud
    local = contribution_text(offer, requirements, results, profile, language, budgets, log) if not public.failure \
        else checks.Written()
    return LetterTexts(texts={tag: text for part in (public, local) for tag, text in part.texts.items()},
                       reference=public.reference, reference_note=public.reference_note,
                       attempts=[*public.attempts, *local.attempts], holes=[*public.holes, *local.holes],
                       models=[m for m in (public.model, local.model) if m], failure=public.failure or local.failure)
