"""Checks of the texts the local model writes for the cover letter: pure code, no model call.

Each check returns the problems found, as short reasons the model can act on ("'Kubernetes' is not in
the profile lines cited"); a text with a problem is refused. Comparisons ignore case, accents and
the form of apostrophes; words and phrases are matched as whole words.
- sources: every quote is found in its source text, every line or requirement id exists, at least one;
- no invention: every named tool or technology of a text is in the sources of that text (plural and
  equivalents of the language accepted); generic words are not checked;
- no id of the prompt (L18, r2) in a text;
- length: the word budget of the text (LETTER_WORDS_TOLERANCE words outside accepted), one sentence
  for the growth text;
- forbidden phrases of the language.
The restraint check (mastery words on weak profile elements) reads profile lines: it is in
letter_texts.py, so that this module, used by the public texts too, imports nothing personal.
Also here: the loop shared by the public and the local texts (ask, check, ask again with the reasons).
"""
from collections.abc import Callable
import json
import re
import unicodedata

from pydantic import BaseModel

from job_watch import config
from job_watch.llm import LocalCallFailed
from job_watch.offers.criteria import _normal, quote_in

_TOKEN = re.compile(r"[^\W_]+")
_WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def fold(text: str) -> str:
    """Normalized as the quotes (case, apostrophes, whitespace), accents dropped too."""
    decomposed = unicodedata.normalize("NFKD", _normal(text))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def has(phrase: str, text: str) -> bool:
    """The phrase in the text as whole words (both folded)."""
    return bool(phrase.strip()) and re.search(rf"(?<!\w){re.escape(fold(phrase))}(?!\w)", fold(text)) is not None


def word_count(text: str) -> int:
    """Words of a text; "l'équipe" and "temps-réel" count as one."""
    return len(_WORD.findall(text))


def sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if s.strip()]


# ---------- no invention ----------

_ID = re.compile(r"(?<![\w])([Lr]\d+)(?![\w])")


def shaped_like_a_tool(token: str) -> bool:
    """PyTorch, GitLab (a capital inside the word), AWS, OWASP (2+ capitals), S3, EC2 (a letter then a
    digit). Never an id of the prompts (L18, r2): those are refused on their own."""
    if _ID.fullmatch(token):
        return False
    return (any(a.islower() and b.isupper() for a, b in zip(token, token[1:]))
            or sum(c.isupper() for c in token) >= 2
            or re.search(r"[^\W\d_]\d", token) is not None)


def technical_terms(text: str, known_terms: list[str]) -> list[str]:
    """Named tools and technologies of the text: the known names it contains, and the words shaped
    like a tool name (except LETTER_TERM_EXCEPTIONS), each once, in the order of the text."""
    exceptions = {fold(e) for e in config.LETTER_TERM_EXCEPTIONS}
    found = {t: fold(text).find(fold(t)) for t in known_terms if any(has(v, text) for v in _plurals(t))}
    for match in _TOKEN.finditer(text):
        token = match.group()
        if shaped_like_a_tool(token) and fold(_singular(token)) not in exceptions and fold(token) not in exceptions:
            found.setdefault(token, match.start())
    unique = {}
    for term, _ in sorted(found.items(), key=lambda item: item[1]):
        unique.setdefault(fold(_singular(term)), term)
    return list(unique.values())


def _singular(term: str) -> str:
    """LLMs -> LLM, APIs -> API: a final "s" after a capital or a letter of a longer word."""
    return term[:-1] if len(term) > 2 and term[-1] in "sS" and not term.lower().endswith("ss") else term


def _plurals(term: str) -> set[str]:
    return {term, _singular(term), f"{_singular(term)}s"}


def same_terms(term: str, equivalents: tuple[tuple[str, ...], ...]) -> set[str]:
    """The term, its plural or singular, and its equivalents of the language (IA = AI), with theirs."""
    names = {term}
    for group in equivalents:
        if any(fold(_singular(term)) == fold(_singular(name)) for name in group):
            names |= set(group)
    return {variant for name in names for variant in _plurals(name)}


def invented_terms(text: str, sources: list[str], known_terms: list[str],
                   equivalents: tuple[tuple[str, ...], ...] = ()) -> list[str]:
    """Named tools of the text that none of its sources contains (plural and equivalents accepted)."""
    joined = "\n".join(sources)
    return [term for term in technical_terms(text, known_terms)
            if not any(has(name, joined) for name in same_terms(term, equivalents))]


def id_problems_in_text(text: str) -> list[str]:
    """Ids of the prompt (L18, r2) written in the text itself."""
    ids = list(dict.fromkeys(_ID.findall(text)))
    return [f"ids in the text ({', '.join(ids)}): ids go in the source fields only, never in the text"] if ids else []


# ---------- sources ----------

def quote_problems(quotes: list[str], source: str, where: str) -> list[str]:
    return [f"quote not found in {where}: {quote!r}" for quote in quotes if not quote_in(quote, source)]


def id_problems(ids: list[str], known: set[str], what: str) -> list[str]:
    return [f"{item!r} is not {what}" for item in ids if item not in known]


# ---------- length, style, restraint ----------

def length_problems(text: str, budget: tuple[int, int], one_sentence: bool = False) -> list[str]:
    """The budget, with LETTER_WORDS_TOLERANCE words accepted on either side."""
    low, high = budget
    count, problems, margin = word_count(text), [], config.LETTER_WORDS_TOLERANCE
    if not text.strip():
        return ["empty text"]
    if count < low - margin or count > high + margin:
        problems.append(f"{count} words, {low} to {high} expected")
    if one_sentence and (len(sentences(text)) != 1 or not text.strip().endswith((".", "!", "?"))):
        problems.append(f"{len(sentences(text))} sentences, exactly one expected (ending with a period)")
    return problems


def forbidden_problems(text: str, phrases: tuple[str, ...]) -> list[str]:
    return [f"forbidden phrase {phrase!r}" for phrase in phrases if has(phrase, text)]


def foreign_word_problems(text: str, words: tuple[str, ...]) -> list[str]:
    """Common words of another language written in lowercase: a capitalized word is a proper noun or
    a tool name ("The Swatch Group", "Python"), never counted."""
    listed = {w.casefold() for w in words}
    found = list(dict.fromkeys(t for t in _TOKEN.findall(text) if t.islower() and t in listed))
    return [f"words of another language ({', '.join(found)}): write everything in the language of the letter; "
            f"the words of the ad go in the quotes only"] if found else []


def sentence_problems(text: str, max_words: int) -> list[str]:
    """Sentences longer than max_words words."""
    long = [word_count(s) for s in sentences(text) if word_count(s) > max_words]
    return [f"sentence of {count} words, {max_words} at most: split it" for count in long]


# ---------- reference ----------

def reference_problem(value: str, quote: str, ad: str) -> str:
    """Empty when the reference is kept: a short value with a digit, inside its quote, the quote in the ad."""
    value = value.strip()
    if not value:
        return "none given"
    if len(value) > 40 or not re.search(r"\d", value):
        return f"{value!r} does not look like a reference (40 characters at most, a digit)"
    if not quote_in(quote, ad):
        return f"quote not found in the ad: {quote!r}"
    if _normal(value) not in _normal(quote):
        return f"{value!r} is not in its quote {quote!r}"
    return ""


# ---------- ask, check, ask again: shared by the public and the local texts ----------

class TextCheck(BaseModel):
    tag: str
    text: str
    sources: list[str]          # quotes or ids, as the model gave them
    problems: list[str] = []    # empty: accepted


class Attempt(BaseModel):
    part: str                   # "public" (the ad only) or "local" (the profile)
    number: int
    model: str
    checks: list[TextCheck]     # the texts asked in this attempt only


class Written(BaseModel):
    texts: dict[str, str] = {}  # tag -> accepted text
    attempts: list[Attempt] = []
    holes: list[TextCheck] = []  # still refused after the new calls: last version, with the reasons
    model: str = ""
    failure: str = ""           # a call failed: no text


RETRY = """The code checked your answer. Keep these accepted texts exactly as they are:
{accepted}
Write again only these texts, with their sources, and fix every reason given
(a new wording, not the same text):
{refused}
Answer the whole JSON again."""


def retry_message(accepted: dict[str, str], refused: list[TextCheck], names: dict[str, str]) -> str:
    kept = "\n".join(f"- {names[tag]}: {text}" for tag, text in accepted.items()) or "- none"
    again = "\n".join(f"- {names[c.tag]}: {c.text}\n  refused because: " + "; ".join(c.problems) for c in refused)
    return RETRY.format(accepted=kept, refused=again)


Ask = Callable[[list, int], tuple[dict, str]]                   # (messages, attempt number) -> (raw, model)
Check = Callable[[dict, list[str]], list[TextCheck]]            # (raw answer, tags asked) -> checks


def write_with_checks(part: str, messages: list, tags: list[str], names: dict[str, str], ask: Ask, check: Check,
                      log: Callable[[str], None]) -> Written:
    """Ask, check every text; the refused ones are asked again with the reasons (the previous answer
    and the retry message added to the first two messages), LETTER_MAX_RETRIES times at most; the
    accepted ones are kept whatever the next answers say. A text still refused is a hole."""
    result, refused = Written(), []
    for number in range(1, config.LETTER_MAX_RETRIES + 2):
        try:
            raw, model = ask(messages, number)
        except LocalCallFailed as failure:
            return result.model_copy(update={"failure": f"{part} call {number} failed ({failure.reason})"})
        result.model = model
        asked = [tag for tag in tags if tag not in result.texts]
        checked = check(raw, asked)
        result.attempts.append(Attempt(part=part, number=number, model=model, checks=checked))
        result.texts.update({c.tag: c.text for c in checked if not c.problems})
        refused = [c for c in checked if c.problems]
        for c in checked:
            log(f"{part} call {number}: {c.tag} " + ("ok" if not c.problems else "refused: " + "; ".join(c.problems)))
        if not refused:
            return result
        messages = [*messages[:2], ("assistant", json.dumps(raw, ensure_ascii=False)),
                    ("user", retry_message(result.texts, refused, names))]
    log(f"{part}: still refused after {config.LETTER_MAX_RETRIES + 1} calls: " + ", ".join(c.tag for c in refused))
    return result.model_copy(update={"holes": refused})


def max_tokens(think: bool) -> int:
    """Tokens a local call of the letter may generate (contribution, or fallback of the public texts):
    more with reasoning. Both run with the context LETTER_LOCAL_NUM_CTX."""
    return config.LETTER_LOCAL_MAX_TOKENS if think else config.LETTER_LOCAL_MAX_TOKENS_NO_THINK


def sampling(number: int) -> dict:
    """Sampling of attempt `number`: the defaults first, then LETTER_RETRY_TEMPERATURE and a new seed
    (else a model at temperature 0 gives the same answer again)."""
    if number == 1:
        return {}
    return {"temperature": config.LETTER_RETRY_TEMPERATURE, "seed": config.OLLAMA_SEED + number - 1}
