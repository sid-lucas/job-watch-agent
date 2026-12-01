"""Find a company in the registry by a name the user typed: its name or one of its aliases, without
case or accents, or a close spelling. Code only (no network, no LLM)."""
import difflib
import unicodedata
from typing import Literal

from pydantic import BaseModel

CLOSE_CUTOFF = 0.85         # difflib ratio of a close spelling ("Lombard Odiers" for "Lombard Odier")
MIN_PREFIX_CHARS = 4        # "Rolex" finds "Rolex SA": the shorter name, then a space, starts the longer


def folded(text: str) -> str:
    """Text to compare: no case, no accents, single spaces ("Société  Générale" -> "societe generale")."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(char for char in decomposed if not unicodedata.combining(char)).split())


class RegistryMatch(BaseModel):
    name: str                                   # the company as written in the registry
    matched: str                                # the registry text that matched (its name or an alias)
    how: Literal["name", "alias", "close"]
    status: str = ""                            # its registry status ("ok", "blocked"...)


def find_company(typed: str, registry: dict) -> RegistryMatch | None:
    """The registry company the typed name stands for: same name, same alias, else a close spelling or
    the start of a longer name; None when nothing is close enough."""
    wanted = folded(typed)
    if not wanted:
        return None
    texts = []                                  # (folded text, registry name, original text, is alias)
    for name, entry in registry.items():
        texts.append((folded(name), name, name, False))
        texts += [(folded(alias), name, alias, True) for alias in entry.get("aliases") or []]

    def match(text, name, original, how):
        return RegistryMatch(name=name, matched=original, how=how, status=registry[name].get("status", ""))

    for text, name, original, is_alias in texts:
        if text == wanted:
            return match(text, name, original, "alias" if is_alias else "name")
    if len(wanted) >= MIN_PREFIX_CHARS:
        for text, name, original, _ in texts:
            short, long = sorted((wanted, text), key=len)
            if long.startswith(short + " "):
                return match(text, name, original, "close")
    close = difflib.get_close_matches(wanted, [text for text, *_ in texts], n=1, cutoff=CLOSE_CUTOFF)
    if close:
        text, name, original, _ = next(t for t in texts if t[0] == close[0])
        return match(text, name, original, "close")
    return None
