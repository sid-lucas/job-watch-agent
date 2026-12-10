"""Counts of the facts of the whole ad in offers.db: for role_class and seniority, the values Gemini gave
(raw, as stored) next to the values kept after the checks of the code (requirements.check_facts: the
quote of evidence found in the ad, the roles of criteria.toml given), as --rescore reads them. First, how
many roles of each kind [roles] of criteria.toml gives (none: every role class is kept as unknown).

No LLM call, the database opened read only. Prints counts only, never a quote nor a text of an ad.

    python -u -m evals.fact_counts
"""
import json
import sqlite3
from collections import Counter
from typing import get_args

from job_watch import config
from job_watch.matching.requirements import AdFacts, role_names, stored_facts

FIELDS = ("role_class", "seniority")
# The values of the schema; any other raw value is counted as "(other)", never printed
VALUES = {name: set(get_args(AdFacts.model_fields[name].annotation)) for name in FIELDS}


def rows(path) -> list[dict]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        found = conn.execute("SELECT company, key, title, location, description, ad_facts FROM offers "
                             "WHERE ad_requirements IS NOT NULL").fetchall()
    finally:
        conn.close()
    return [dict(row) for row in found]


def counts(offers: list[dict]) -> dict[str, tuple[Counter, Counter]]:
    """For each field: (raw values, values kept); "(not extracted)" for an offer without facts."""
    result = {name: (Counter(), Counter()) for name in FIELDS}
    for offer in offers:
        try:
            raw = json.loads(offer["ad_facts"]) if offer["ad_facts"] else None
        except ValueError:
            raw = None
        kept = stored_facts({**offer, "ad_facts": raw}) if isinstance(raw, dict) else None
        for name in FIELDS:
            if not isinstance(raw, dict):
                given = "(not extracted)"
            else:
                given = raw.get(name, "(missing)")
                given = given if isinstance(given, str) and (given in VALUES[name] or given == "(missing)") \
                    else "(other)"
            result[name][0][given] += 1
            result[name][1][getattr(kept, name) if kept is not None else "(not extracted)"] += 1
    return result


def main() -> None:
    if not config.DB_PATH.exists():
        raise SystemExit(f"No offers database: {config.DB_PATH}")
    offers = rows(config.DB_PATH)
    roles = {kind: len(names) for kind, names in role_names().items()}
    print("roles in criteria.toml: " + ", ".join(f"{kind} {count}" for kind, count in roles.items()))
    if not any(roles.values()):
        print("no [roles] given: role_class is unknown for every offer (requirements.check_facts)")
    print(f"{len(offers)} offers with requirements")
    for name, (raw, kept) in counts(offers).items():
        print(f"\n{name:<18} {'raw':>6} {'kept':>6}")
        for value in sorted(set(raw) | set(kept), key=lambda v: (-raw[v], v)):
            print(f"{value:<18} {raw[value]:>6} {kept[value]:>6}")


if __name__ == "__main__":
    main()
