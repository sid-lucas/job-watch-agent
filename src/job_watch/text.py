"""Text to compare, the same way everywhere: accents and case left out.

One function instead of a copy in each module (catalog, CV, letter, profile, dates, criteria, registry
lookup, ad cleaning, link checks). What a module needs on top (apostrophes, punctuation at the ends,
the position of each character) stays in that module.
"""
import unicodedata


def fold(text: str, spaces: bool = False) -> str:
    """Compatibility forms decomposed (NFKD: "ﬁ" -> "fi"), accents and other combining marks dropped,
    then case folded ("Résumé" -> "resume", "Straße" -> "strasse"). spaces: every run of whitespace
    becomes one space, none at the ends ("Société  Générale " -> "societe generale")."""
    decomposed = unicodedata.normalize("NFKD", text)
    folded = "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()
    return " ".join(folded.split()) if spaces else folded
