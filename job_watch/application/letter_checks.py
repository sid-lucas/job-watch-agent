"""Checks of the texts the local model writes for the cover letter: pure code, no model call.

Each check returns the problems found, as short reasons the model can act on ("'Kubernetes' is not in
the profile lines cited"); a text with a problem is refused. Comparisons ignore case, accents and
the form of apostrophes; words and phrases are matched as whole words.
- sources: every quote is found in its source text, every line or requirement id exists, at least one;
- no invention: every technical term of a text is in the sources of that text;
- length: the word budget of the text, one sentence for the growth text;
- forbidden phrases of the language;
- restraint: no mastery word in a sentence about an element of a cited profile line marked [Cours],
  [En cours], "(ancien)" or "(léger)" (element by element: "Python [Pro], Java [Cours]").
"""
import re
import unicodedata

from job_watch import config
from job_watch.matching.profile import ProfileLine, _words, elements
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

def shaped_like_a_tool(token: str) -> bool:
    """PyTorch, GitLab (a capital inside the word), AWS, OWASP (2+ capitals), S3, EC2 (a letter then a digit)."""
    return (any(a.islower() and b.isupper() for a, b in zip(token, token[1:]))
            or sum(c.isupper() for c in token) >= 2
            or re.search(r"[^\W\d_]\d", token) is not None)


def technical_terms(text: str, known_terms: list[str]) -> list[str]:
    """Technical terms of the text: the known terms it contains, and the words shaped like a tool name
    (except LETTER_TERM_EXCEPTIONS), each once, in the order of the text."""
    exceptions = {fold(e) for e in config.LETTER_TERM_EXCEPTIONS}
    found = {t: fold(text).find(fold(t)) for t in known_terms if has(t, text)}
    for match in _TOKEN.finditer(text):
        token = match.group()
        if shaped_like_a_tool(token) and fold(token) not in exceptions:
            found.setdefault(token, match.start())
    unique = {}
    for term, _ in sorted(found.items(), key=lambda item: item[1]):
        unique.setdefault(fold(term), term)
    return list(unique.values())


def invented_terms(text: str, sources: list[str], known_terms: list[str]) -> list[str]:
    """Technical terms of the text that none of its sources contains."""
    joined = "\n".join(sources)
    return [term for term in technical_terms(text, known_terms) if not has(term, joined)]


# ---------- sources ----------

def quote_problems(quotes: list[str], source: str, where: str) -> list[str]:
    return [f"quote not found in {where}: {quote!r}" for quote in quotes if not quote_in(quote, source)]


def id_problems(ids: list[str], known: set[str], what: str) -> list[str]:
    return [f"{item!r} is not {what}" for item in ids if item not in known]


# ---------- length, style, restraint ----------

def length_problems(text: str, budget: tuple[int, int], one_sentence: bool = False) -> list[str]:
    low, high = budget
    count, problems = word_count(text), []
    if not text.strip():
        return ["empty text"]
    if count < low or count > high:
        problems.append(f"{count} words, {low} to {high} expected")
    if one_sentence and (len(sentences(text)) != 1 or not text.strip().endswith((".", "!", "?"))):
        problems.append(f"{len(sentences(text))} sentences, exactly one expected (ending with a period)")
    return problems


def forbidden_problems(text: str, phrases: tuple[str, ...]) -> list[str]:
    return [f"forbidden phrase {phrase!r}" for phrase in phrases if has(phrase, text)]


def mastery_problems(text: str, lines: list[ProfileLine], mastery_words: tuple[str, ...]) -> list[str]:
    """A mastery word in a sentence that names an element shown as weak in a cited line."""
    weak = [(element, line) for line in lines for element in elements(line.text) if element.weak and element.words]
    problems = []
    for sentence in sentences(text):
        claims = [word for word in mastery_words if has(word, sentence)]
        if not claims:
            continue
        named = _words(sentence)
        for element, line in weak:
            shared = element.words & named
            if shared:
                problems.append(f"{claims[0]!r} about {', '.join(sorted(shared))}, shown as {element.level.text()} "
                                f"in {line.id}: say it modestly (a course, first steps, used a little)")
    return problems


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
