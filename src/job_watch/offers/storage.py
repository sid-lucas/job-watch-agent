"""offers table: offers from every source (RSS, career sites), filtered and scored by the collection graph.

Primary key (company, key): the offer key of the career-site extraction (unique within one
company), "url:<link>" for RSS offers. A column added to FACT_COLUMNS is added to an existing table.
"""
import json
import sqlite3
from collections.abc import Callable

from job_watch import config

# Triage and raw criteria answers stored with an offer, so that the score can be computed again
# without any LLM call (job-watch rescore). Raw requirements of the ad (matching, brick 1), stored
# so that they are never extracted twice. JSON columns hold lists (criteria_answers: null when every
# model failed; ad_requirements: null when not extracted); ad_facts holds the facts of the whole ad given by the
# same extraction (role class, degree, seniority, required languages: a dict, null when not extracted then).
FACT_COLUMNS = {
    "domain": "TEXT", "domain_model": "TEXT",                                   # triage, and who answered it
    "read_model": "TEXT",                       # local model that read the list of the offer (offers/provisional.py)
    "criteria_questions": "TEXT", "criteria_answers": "TEXT", "criteria_model": "TEXT", "full_ad": "INTEGER",
    "ad_requirements": "TEXT", "ad_requirements_model": "TEXT", "ad_requirements_prompt": "TEXT", "ad_facts": "TEXT",
    "detail_note": "TEXT", "detail_tries": "INTEGER", "detail_tried": "TEXT",  # why no ad text (offers/ad_text.py)
}
JSON_COLUMNS = {"reasons", "criteria_answers", "ad_requirements", "ad_facts"}
NULLABLE_JSON = {"criteria_answers", "ad_requirements", "ad_facts"}
COLUMNS = ("company", "key", "link", "title", "location", "description", "source", "published", "fetched",
           "score", "reasons", "status", *FACT_COLUMNS)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS offers (
    company     TEXT NOT NULL,
    key         TEXT NOT NULL,
    link        TEXT,
    title       TEXT NOT NULL,
    location    TEXT,
    description TEXT,              -- raw text of the ad (RSS description, or career-site page text)
    source      TEXT,              -- RSS source name, or "career_site"
    published   TEXT,
    fetched     TEXT,
    score       INTEGER,
    reasons     TEXT,              -- JSON list: bonuses with their points, or the dealbreakers that rejected it
    status      TEXT,              -- "new" (kept) or "rejected", recomputed by job-watch rescore
    {", ".join(f"{name} {kind}" for name, kind in FACT_COLUMNS.items())},
    PRIMARY KEY (company, key)
)
"""

def rss_key(link: str) -> str:
    return f"url:{link}"


def connect() -> sqlite3.Connection:
    """Open the database (config.DB_PATH) and create the table if needed."""
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(offers)")}
    for name, kind in FACT_COLUMNS.items():         # table created before these columns: add them
        if name not in columns:
            conn.execute(f"ALTER TABLE offers ADD COLUMN {name} {kind}")
    conn.commit()
    return conn


def _row(offer: dict) -> tuple:
    def value(name):
        found = offer.get(name)
        if name in NULLABLE_JSON:
            return None if found is None else json.dumps(found, ensure_ascii=False)
        if name in JSON_COLUMNS:
            return json.dumps(found or [], ensure_ascii=False)
        if name in ("full_ad", "detail_tries"):
            return None if found is None else int(found)
        return found if found is not None or name == "score" else ""
    return tuple(value(name) if name != "status" else offer.get("status", "new") for name in COLUMNS)


def row_to_offer(row: sqlite3.Row) -> dict:
    """A stored offer as a dict, JSON columns decoded (for job-watch rescore)."""
    offer = dict(row)
    for name in JSON_COLUMNS:
        if name in offer:
            empty = "null" if name in NULLABLE_JSON else "[]"
            offer[name] = json.loads(offer[name] or empty)
    return offer


def known_offers() -> set[tuple[str, str]]:
    """(company, key) of the stored offers."""
    conn = connect()
    try:
        return {(row[0], row[1]) for row in conn.execute("SELECT company, key FROM offers")}
    finally:
        conn.close()


def save_offers(offers: list[dict],
                before_commit: Callable[[sqlite3.Connection], None] | None = None) -> list[tuple[str, str]]:
    """Insert offers not already in the database. Return the (company, key) of the new offers.

    before_commit: optional, writes more rows on the same connection (listed_offers), committed
    together with the offers; if anything fails, nothing is written.
    """
    conn = connect()
    try:
        existing = {(row[0], row[1]) for row in conn.execute("SELECT company, key FROM offers")}
        new_offers, seen = [], set()
        for offer in offers:
            pk = (offer["company"], offer["key"])
            if pk not in existing and pk not in seen:
                new_offers.append(offer)
                seen.add(pk)
        conn.executemany(
            f"INSERT OR IGNORE INTO offers ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
            [_row(o) for o in new_offers],
        )
        if before_commit:
            before_commit(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return [(o["company"], o["key"]) for o in new_offers]


def _read_only() -> sqlite3.Connection | None:
    """The database opened read only (nothing created, migrated or written), or None when missing."""
    if not config.DB_PATH.exists():
        return None
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def kept_offers(company: str | None = None, min_score: int | None = None,
                source: str | None = None) -> list[dict]:
    """Kept offers of the whole database (config.DB_PATH), best score first, then the most recently
    first seen, read only. "id": the SQLite rowid (job-watch match --offer-id).
    company is matched without case; source exactly ("career_site", or an RSS source name)."""
    conn = _read_only()
    if conn is None:
        return []
    try:
        sql, params = "SELECT rowid AS id, * FROM offers WHERE status = 'new' AND score IS NOT NULL", []
        if company is not None:
            sql += " AND lower(company) = lower(?)"
            params.append(company)
        if min_score is not None:
            sql += " AND score >= ?"
            params.append(min_score)
        if source is not None:
            sql += " AND source = ?"
            params.append(source)
        rows = conn.execute(sql + " ORDER BY score DESC, fetched DESC", params).fetchall()
    finally:
        conn.close()
    return [row_to_offer(row) for row in rows]


def not_kept_offers(min_score: int) -> list[dict]:
    """The offers the collection did not keep: rejected, not scored, or with a score under min_score (the Not
    kept label of the Offers tab), the most recently first seen first, read only."""
    conn = _read_only()
    if conn is None:
        return []
    try:
        rows = conn.execute("SELECT rowid AS id, * FROM offers WHERE status != 'new' OR score IS NULL OR score < ? "
                            "ORDER BY fetched DESC", (min_score,)).fetchall()
    finally:
        conn.close()
    return [row_to_offer(row) for row in rows]


def summary() -> dict:
    """Counts of the whole database, read only: offers stored, kept (scored, not rejected), rejected,
    and the last fetch date. Zeros when the database does not exist (nothing created)."""
    conn = _read_only()
    if conn is None:
        return {"total": 0, "kept": 0, "rejected": 0, "last_fetched": None}
    try:
        row = conn.execute("SELECT count(*) AS total, "
                           "sum(status = 'new' AND score IS NOT NULL) AS kept, "
                           "sum(status != 'new') AS rejected, max(fetched) AS last_fetched FROM offers").fetchone()
    finally:
        conn.close()
    return {"total": row["total"], "kept": row["kept"] or 0, "rejected": row["rejected"] or 0,
            "last_fetched": row["last_fetched"]}


def offer_by_id(offer_id: int) -> dict | None:
    """One stored offer by its SQLite rowid, kept or rejected, read only; None when not found."""
    conn = _read_only()
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT rowid AS id, * FROM offers WHERE rowid = ?", (offer_id,)).fetchone()
    finally:
        conn.close()
    return row_to_offer(row) if row else None


def save_requirements(company: str, key: str, items: list, model: str, prompt_id: str,
                      facts: dict | None = None) -> None:
    """Store the raw requirements of one offer (untrusted, checked again when read), the facts of its whole
    ad (raw too: checked again when read; None when not given), their model and the fingerprint of the
    instructions that gave them."""
    conn = connect()
    try:
        conn.execute("UPDATE offers SET ad_requirements = ?, ad_requirements_model = ?, ad_requirements_prompt = ?, "
                     "ad_facts = ? WHERE company = ? AND key = ?",
                     (json.dumps(items, ensure_ascii=False), model, prompt_id,
                      None if facts is None else json.dumps(facts, ensure_ascii=False), company, key))
        conn.commit()
    finally:
        conn.close()


def save_facts(company: str, key: str, facts: dict, prompt_id: str) -> None:
    """Store the facts of the whole ad of one offer alone (raw, checked again when read) with the fingerprint
    of the instructions: its stored requirements and their model are kept (job-watch match --facts-only)."""
    conn = connect()
    try:
        conn.execute("UPDATE offers SET ad_facts = ?, ad_requirements_prompt = ? WHERE company = ? AND key = ?",
                     (json.dumps(facts, ensure_ascii=False), prompt_id, company, key))
        conn.commit()
    finally:
        conn.close()


def mark_current(company: str, key: str, prompt_id: str) -> None:
    """Give one offer the fingerprint of the current instructions, nothing else changed (evals/redo_causes.py:
    requirements extracted by the current rules, with other role names)."""
    conn = connect()
    try:
        conn.execute("UPDATE offers SET ad_requirements_prompt = ? WHERE company = ? AND key = ?",
                     (prompt_id, company, key))
        conn.commit()
    finally:
        conn.close()


def offer_by_key(company: str, key: str) -> dict | None:
    """One stored offer by its primary key, read only; None when not found."""
    conn = _read_only()
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT rowid AS id, * FROM offers WHERE company = ? AND key = ?", (company, key)).fetchone()
    finally:
        conn.close()
    return row_to_offer(row) if row else None


# Tables of offers.db that hold rows of a company (listed_offers and list_readings: offers/listed.py)
COMPANY_TABLES = ("offers", "listed_offers", "list_readings")


def company_rows(company: str, delete: bool = False) -> dict[str, int]:
    """The rows of a company (exact name) in each table of offers.db; delete: removes them, in one
    transaction (job-watch dev forget-company, to collect a company again from scratch)."""
    from job_watch.offers import listed
    conn = connect()
    conn.execute(listed.SCHEMA)
    conn.execute(listed.READINGS_SCHEMA)
    with conn:
        counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table} WHERE company = ?", (company,)).fetchone()[0]
                  for table in COMPANY_TABLES}
        if delete:
            for table in COMPANY_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE company = ?", (company,))
    conn.close()
    return counts

