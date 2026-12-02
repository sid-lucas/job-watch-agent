"""text.fold: the one way to compare texts without accents or case."""
import pytest

from job_watch.text import fold


@pytest.mark.parametrize("text, folded", [
    ("Résumé", "resume"),
    ("État de Genève", "etat de geneve"),
    ("Straße", "strasse"),                      # case folding, not lower()
    ("ﬁnance", "finance"),                      # compatibility form decomposed
    ("Zürich ÄÖÜ", "zurich aou"),
    ("Ça coûte", "ca coute"),
    ("", ""),
])
def test_accents_and_case_are_left_out(text, folded):
    assert fold(text) == folded


def test_whitespace_is_kept_unless_asked():
    assert fold("  Société \t Générale\n") == "  societe \t generale\n"
    assert fold("  Société \t Générale\n", spaces=True) == "societe generale"


def test_a_compatibility_capital_ends_in_lower_case():
    """Decomposed first, then case folded: a superscript capital gives a lower-case letter."""
    assert fold("ᴬ") == "a"


def test_what_is_not_an_accent_stays():
    assert fold("C++ / C# – 100 %") == "c++ / c# – 100 %"
    assert fold("l’équipe") == "l’equipe"         # apostrophes are the caller's choice
    assert fold("Øresund œuvre") == "øresund œuvre"     # no decomposition: kept as they are
