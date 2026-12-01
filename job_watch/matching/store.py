"""data/personal/matching.db (config.MATCH_DB_PATH): answers of the matching against the profile.

They hold quotes of the profile, so they are personal data: never in offers.db. Only the matching
package opens this file, and only while MATCH_CHAIN holds local models only (checked on every
connection). Key: (company, key) of the offer in offers.db.
"""
import json
import sqlite3
from datetime import datetime

from job_watch import config
from job_watch.llm import local_models

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    company       TEXT NOT NULL,
    key           TEXT NOT NULL,
    match_answers TEXT NOT NULL,     -- JSON, raw answers of the local model (checked again when read)
    match_model   TEXT,
    match_prompt  TEXT,              -- fingerprint: instructions, schema, requirements, profile
    matched       TEXT,              -- date and time of the answers
    match_score   REAL,              -- percent, computed in code from the checked answers
    match_blocking TEXT,             -- JSON list of the blocking gaps
    match_basis   TEXT,              -- fingerprint of the inputs only: requirements and profile
    PRIMARY KEY (company, key)
)
"""
ADDED_COLUMNS = {"match_score": "REAL", "match_blocking": "TEXT", "match_basis": "TEXT"}
# What the user did with an offer in the terminal app (personal: kept next to the matches, never in
# offers.db). No row: "new" (never opened).
STATUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS offer_status (
    company TEXT NOT NULL,
    key     TEXT NOT NULL,
    status  TEXT NOT NULL,           -- "seen" (its detail opened), "dismissed", "closed" (reserved)
    changed TEXT,                    -- date and time of the change
    PRIMARY KEY (company, key)
)
"""
STATUSES = ("new", "seen", "dismissed", "closed")


def connect() -> sqlite3.Connection:
    local_models(config.MATCH_CHAIN)
    config.MATCH_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.MATCH_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    conn.execute(STATUS_SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(matches)")}
    for name, kind in ADDED_COLUMNS.items():        # table created before these columns
        if name not in columns:
            conn.execute(f"ALTER TABLE matches ADD COLUMN {name} {kind}")
    return conn


def all_stored() -> list[dict]:
    """Every stored match: {"company", "key", "answers", "model", "basis", "score"}; empty without a database."""
    if not config.MATCH_DB_PATH.exists():
        local_models(config.MATCH_CHAIN)
        return []
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM matches").fetchall()
    finally:
        conn.close()
    return [{"company": r["company"], "key": r["key"], "answers": json.loads(r["match_answers"]),
             "model": r["match_model"], "basis": r["match_basis"], "score": r["match_score"]} for r in rows]


def stored(company: str, key: str) -> dict | None:
    """Stored answers of one offer: {"answers", "model", "prompt", "basis"}, or None."""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM matches WHERE company = ? AND key = ?", (company, key)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {"answers": json.loads(row["match_answers"]), "model": row["match_model"], "prompt": row["match_prompt"],
            "basis": row["match_basis"]}


def save(company: str, key: str, answers: dict, model: str, prompt_id: str, score: float,
         blocking: list[str], basis: str | None = None) -> None:
    """Store the raw answers of one offer and its score (computed again each time it is read).
    basis: fingerprint of the requirements and the profile the answers were given on."""
    conn = connect()
    try:
        conn.execute("INSERT OR REPLACE INTO matches (company, key, match_answers, match_model, match_prompt, matched,"
                     " match_score, match_blocking, match_basis) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (company, key, json.dumps(answers, ensure_ascii=False), model, prompt_id,
                      datetime.now().isoformat(timespec="seconds"), score, json.dumps(blocking, ensure_ascii=False),
                      basis))
        conn.commit()
    finally:
        conn.close()


def update_score(company: str, key: str, score: float, blocking: list[str]) -> None:
    """The score of stored answers computed again (rules or settings changed), answers unchanged."""
    conn = connect()
    try:
        conn.execute("UPDATE matches SET match_score = ?, match_blocking = ? WHERE company = ? AND key = ?",
                     (score, json.dumps(blocking, ensure_ascii=False), company, key))
        conn.commit()
    finally:
        conn.close()


def scores() -> dict[tuple[str, str], tuple[float, list[str]]]:
    """(company, key) -> (match percent, blocking gaps) of every matched offer; empty without a
    matching database (nothing is created)."""
    if not config.MATCH_DB_PATH.exists():
        local_models(config.MATCH_CHAIN)
        return {}
    conn = connect()
    try:
        rows = conn.execute("SELECT company, key, match_score, match_blocking FROM matches "
                            "WHERE match_score IS NOT NULL").fetchall()
    finally:
        conn.close()
    return {(r["company"], r["key"]): (r["match_score"], json.loads(r["match_blocking"] or "[]")) for r in rows}


def statuses() -> dict[tuple[str, str], str]:
    """(company, key) -> status of every offer the user opened or dismissed (the others are "new");
    empty without a matching database (nothing is created)."""
    if not config.MATCH_DB_PATH.exists():
        local_models(config.MATCH_CHAIN)
        return {}
    conn = connect()
    try:
        rows = conn.execute("SELECT company, key, status FROM offer_status").fetchall()
    finally:
        conn.close()
    return {(r["company"], r["key"]): r["status"] for r in rows}


def set_status(company: str, key: str, status: str) -> None:
    """Record what the user did with an offer ("new" removes the record)."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    conn = connect()
    try:
        if status == "new":
            conn.execute("DELETE FROM offer_status WHERE company = ? AND key = ?", (company, key))
        else:
            conn.execute("INSERT INTO offer_status (company, key, status, changed) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT (company, key) DO UPDATE SET status = excluded.status, changed = excluded.changed",
                         (company, key, status, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()
