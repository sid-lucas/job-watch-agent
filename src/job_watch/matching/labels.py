"""The label of a matched offer, shown before its percent: what to do with it, decided in code from the
score of the matching (compare.py) and the settings of the user (settings.toml, [match_labels]).

- Not eligible: a condition of the ad that the profile certainly fails (eligibility.py: the facts of the
  profile against the conditions of the ad), whatever the percent;
- Check: the percent alone cannot be trusted: a blocking gap of the matching (a must language missing,
  a condition the code cannot settle), or fewer than MATCH_MIN_REQUIREMENTS must requirements kept;
- Apply: the percent reaches MATCH_APPLY_MIN, and the profile falls short of no condition (capped: a gap
  of years, eligibility.py: at most Long shot);
- Long shot: under it.
Nothing is hidden: every matched offer keeps its label and its percent (Not eligible: no percent).
"""
from job_watch import config

APPLY, LONG_SHOT, CHECK, NOT_ELIGIBLE = "Apply", "Long shot", "Check", "Not eligible"
LABELS = (APPLY, LONG_SHOT, CHECK, NOT_ELIGIBLE)        # best first: the order of the offers table
TONES = {APPLY: "success", LONG_SHOT: None, CHECK: "warning", NOT_ELIGIBLE: "error"}


def few_requirements(musts: int | None) -> bool:
    """Too few must requirements for the match percent to be a score (MATCH_MIN_REQUIREMENTS)."""
    return musts is not None and musts < config.MATCH_MIN_REQUIREMENTS


def label(percent: float, blocking: list[str], musts: int | None = None, excluded: list[str] | None = None,
          capped: list[str] | None = None) -> str:
    """The label of a matched offer (musts: its must requirements kept, None when unknown; excluded: the
    conditions of the ad the profile fails; capped: the ones it falls a little short of)."""
    if excluded:
        return NOT_ELIGIBLE
    if blocking or few_requirements(musts):
        return CHECK
    return APPLY if percent >= config.MATCH_APPLY_MIN and not capped else LONG_SHOT


def rank(name: str) -> int:
    """Order of a label in the offers table: 0 for the best one."""
    return LABELS.index(name)
