"""The text of an ad cleaned for display only (the detail screen). The stored text never changes: the
quotes of the criteria and of the matching are checked against it.

General rules, never a rule of one site:
- markup left: HTML entities decoded, tags removed; **x** and __x__ -> x; \\* and \\_ -> * and _;
  Markdown headings (#...) kept as headings, without their marks; "* " and "+ " bullets -> "• ";
- spaces: runs of spaces collapsed, none at the end of a line, at most one empty line in a row;
- lines that are not part of the ad: a line about cookies, a short line that is a navigation word
  (menus, share, apply, login, my profile, job alerts, social networks...; compared without case,
  accents or punctuation at the ends: "Skip to main content." too); a page footer: after the last
  long line, a run of short lines holding at least FOOTER_NAV_LINES navigation words is removed
  whole (a short list at the end of an ad, such as benefits, holds none and is kept); a page header
  of labels and values ("Job Info", "Job Identification", "1481", "Job Category"...): before the
  first sentence (at least SENTENCE_WORDS words), a run of at least LABEL_LINES very short lines
  is removed (headings kept: Markdown, or ending with ":"; an ad without any sentence is kept whole);
- headings: Markdown headings, and short lines ending with ":" ("Requirements:"), shown in bold.
"""
import html
import re
import unicodedata

from pydantic import BaseModel

# Navigation words of job pages (EN, FR, DE, IT): a line equal to one of them is not part of the ad
NAVIGATION = {
    "skip to main content", "skip to content", "menu", "main menu", "career menu", "close", "share", "share page",
    "share this job", "share this position", "share this offer", "apply", "apply now", "apply for this job",
    "apply for this position", "back", "back to jobs", "back to search", "back to website", "back to job search",
    "home", "jobs", "careers", "locations", "departments", "posts", "log in", "login", "sign in", "sign up",
    "employee login", "candidate login", "sso", "change language", "language", "english", "deutsch", "francais",
    "italiano", "linkedin", "facebook", "twitter", "x", "instagram", "youtube", "xing", "tiktok", "kununu",
    "follow us", "print", "save job", "save", "data & privacy", "privacy policy", "privacy", "terms",
    "terms of use", "imprint", "impressum", "legal notice", "all locations", "all departments", "all jobs", "next",
    "previous", "search jobs", "view role", "view job", "accept", "decline", "manage cookies",
    "postuler", "postuler maintenant", "partager", "retour", "retour aux offres", "accueil", "connexion",
    "mentions legales", "jetzt bewerben", "bewerben", "teilen", "zuruck", "startseite", "datenschutz",
    "candidati", "condividi", "indietro",
    "my profile", "my profil", "view more jobs", "view all jobs", "more jobs", "similar jobs",
    "job alerts", "job alert", "create job alert", "create a job alert", "set up job alert", "search jobs",
    "back to search results", "back to results", "return to search results", "sign out", "log out",
    "mon profil", "alertes emploi", "rechercher", "mein profil", "jobabo", "job-abo",
}
LONG_LINE = 80              # a line at least this long is text of the ad, never a footer
FOOTER_NAV_LINES = 3        # navigation words a run of short lines at the end needs to be cut
SENTENCE_WORDS = 6          # a line of at least these words is a sentence of the ad
LABEL_LINES = 4             # very short lines before the first sentence needed to be a header of labels
LABEL_MAX_WORDS = 4         # a label or a value: at most these words
HEADING_MAX_CHARS = 40      # "Requirements:" is a heading; a long line ending with ":" is not


class AdLine(BaseModel):
    text: str               # "" for an empty line
    heading: bool = False


def _key(line: str) -> str:
    folded = "".join(c for c in unicodedata.normalize("NFKD", line.casefold()) if not unicodedata.combining(c))
    return " ".join(folded.split()).strip(" :·|•-–.!?…,;")


def is_navigation(line: str) -> bool:
    """A line that is not part of the ad: a navigation word, or a line about cookies."""
    return _key(line) in NAVIGATION or bool(re.search(r"\bcookies?\b", line, re.IGNORECASE))


def _unmarked(raw: str) -> tuple[str, bool]:
    """One line without its markup, and whether it is a Markdown heading."""
    line = " ".join(raw.replace("\\*", "*").replace("\\_", "_").split())
    line = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), line).replace("**", "")
    heading = bool(re.match(r"#{1,6}\s", line))
    line = re.sub(r"^#{1,6}\s*", "", line)
    line = re.sub(r"^[*+]\s+", "• ", line)
    return line, heading


def plain_line(text: str) -> str:
    """One line shown alone (a line of the profile given as a proof): the same marks removed as in an
    ad (entities, tags, **, __, escapes, a heading mark), its spaces collapsed; display only."""
    line, _heading = _unmarked(re.sub(r"</?[a-zA-Z][^>]*>", " ", html.unescape(text or "")))
    return line


def _without_label_header(lines: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """The very short lines before the first sentence removed when they are at least LABEL_LINES (labels
    and values of a page header); headings and navigation lines left to the other rules."""
    first = next((i for i, (line, _) in enumerate(lines) if len(line.split()) >= SENTENCE_WORDS), None)
    if first is None:
        return lines                                        # no sentence: a short ad, kept whole
    labels = [i for i, (line, heading) in enumerate(lines[:first])
              if line and not heading and not line.endswith(":") and not is_navigation(line)
              and len(line.split()) <= LABEL_MAX_WORDS]
    if len(labels) < LABEL_LINES:
        return lines
    dropped = set(labels)
    return [pair for i, pair in enumerate(lines) if i not in dropped]


def clean_ad(text: str) -> list[AdLine]:
    """The lines of the ad to show (see the module docstring)."""
    text = re.sub(r"</?[a-zA-Z][^>]*>", " ", html.unescape(text or ""))
    lines = [_unmarked(raw) for raw in text.splitlines()]
    last_long = max((i for i, (line, _) in enumerate(lines) if len(line) >= LONG_LINE), default=-1)
    if last_long >= 0 and sum(is_navigation(line) for line, _ in lines[last_long + 1:] if line) >= FOOTER_NAV_LINES:
        lines = lines[:last_long + 1]                       # a page footer after the ad (never a short ad whole)
    lines = _without_label_header(lines)
    shown: list[AdLine] = []
    for line, heading in lines:
        if line and is_navigation(line):
            continue
        if not line and (not shown or not shown[-1].text):
            continue                                        # at most one empty line, none at the start
        shown.append(AdLine(text=line, heading=heading or (len(line) <= HEADING_MAX_CHARS and line.endswith(":"))))
    while shown and not shown[-1].text:
        shown.pop()
    return shown
