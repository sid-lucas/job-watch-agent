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
    match_excluded TEXT,             -- JSON list of the conditions the profile fails (Not eligible)
    match_parts   TEXT,              -- JSON, the parts of the percent (compare.Parts)
    PRIMARY KEY (company, key)
)
"""
ADDED_COLUMNS = {"match_score": "REAL", "match_blocking": "TEXT", "match_basis": "TEXT", "match_excluded": "TEXT",
                 "match_parts": "TEXT"}
# What the user did with an offer in the terminal app (personal: kept next to the matches, never in
# offers.db). No row: "new" (never opened).
STATUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS offer_status (
    company TEXT NOT NULL,
    key     TEXT NOT NULL,
    status  TEXT NOT NULL,           -- "new", "seen" (its detail opened), "dismissed", "closed" (no longer online)
    changed TEXT,                    -- date and time of the change
    PRIMARY KEY (company, key)
)
"""
# The link of an offer checked (web/link_check.py), and the complete readings of its list it was missing
# from (two in a row close it): kept with its status
STATUS_COLUMNS = {"checked": "TEXT", "check_note": "TEXT", "absences": "INTEGER"}
META_SCHEMA = "CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT)"
STATUSES = ("new", "seen", "dismissed", "closed")


def connect() -> sqlite3.Connection:
    local_models(config.MATCH_CHAIN)
    config.MATCH_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.MATCH_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    conn.execute(STATUS_SCHEMA)
    conn.execute(META_SCHEMA)
    status_columns = {row[1] for row in conn.execute("PRAGMA table_info(offer_status)")}
    for name, kind in STATUS_COLUMNS.items():
        if name not in status_columns:
            conn.execute(f"ALTER TABLE offer_status ADD COLUMN {name} {kind}")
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
         blocking: list[str], basis: str | None = None, excluded: list[str] | None = None,
         parts: dict | None = None) -> None:
    """Store the raw answers of one offer and its score (computed again each time it is read).
    basis: fingerprint of the requirements and the profile the answers were given on; excluded: the
    conditions of the ad the profile fails (Not eligible); parts: the parts of the percent (compare.Parts)."""
    conn = connect()
    try:
        conn.execute("INSERT OR REPLACE INTO matches (company, key, match_answers, match_model, match_prompt, matched,"
                     " match_score, match_blocking, match_basis, match_excluded, match_parts)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (company, key, json.dumps(answers, ensure_ascii=False), model, prompt_id,
                      datetime.now().isoformat(timespec="seconds"), score, json.dumps(blocking, ensure_ascii=False),
                      basis, json.dumps(excluded or [], ensure_ascii=False), json.dumps(parts or {}, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def update_score(company: str, key: str, score: float, blocking: list[str], excluded: list[str] | None = None,
                 parts: dict | None = None) -> None:
    """The score of stored answers computed again (rules or settings changed), answers unchanged."""
    conn = connect()
    try:
        conn.execute("UPDATE matches SET match_score = ?, match_blocking = ?, match_excluded = ?, match_parts = ? "
                     "WHERE company = ? AND key = ?",
                     (score, json.dumps(blocking, ensure_ascii=False), json.dumps(excluded or [], ensure_ascii=False),
                      json.dumps(parts or {}, ensure_ascii=False), company, key))
        conn.commit()
    finally:
        conn.close()


def scores() -> dict[tuple[str, str], tuple[float, list[str], list[str], dict]]:
    """(company, key) -> (match percent, blocking gaps, conditions failed, parts of the percent: {} when stored
    before 3.7.0) of every matched offer; empty without a matching database (nothing is created)."""
    if not config.MATCH_DB_PATH.exists():
        local_models(config.MATCH_CHAIN)
        return {}
    conn = connect()
    try:
        rows = conn.execute("SELECT company, key, match_score, match_blocking, match_excluded, match_parts FROM matches "
                            "WHERE match_score IS NOT NULL").fetchall()
    finally:
        conn.close()
    return {(r["company"], r["key"]): (r["match_score"], json.loads(r["match_blocking"] or "[]"),
                                       json.loads(r["match_excluded"] or "[]"), json.loads(r["match_parts"] or "{}"))
            for r in rows}


def statuses() -> dict[tuple[str, str], str]:
    """(company, key) -> status of every offer with a record (the others are "new"); empty without a
    matching database (nothing is created)."""
    return {key: state["status"] for key, state in link_states().items()}


def link_states() -> dict[tuple[str, str], dict]:
    """(company, key) -> {"status", "checked", "note", "absences"} of every offer with a record."""
    if not config.MATCH_DB_PATH.exists():
        local_models(config.MATCH_CHAIN)
        return {}
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM offer_status").fetchall()
    finally:
        conn.close()
    return {(r["company"], r["key"]): {"status": r["status"], "checked": r["checked"] or "",
                                       "note": r["check_note"] or "", "absences": r["absences"] or 0} for r in rows}


def record_link(company: str, key: str, status: str | None = None, note: str | None = None,
                absences: int | None = None, checked: bool = False) -> None:
    """Change what is given for one offer: its status, the note of its link check (checked: dated now),
    its count of complete readings it was missing from. An offer without a record starts as "new"."""
    conn = connect()
    try:
        now = datetime.now().isoformat(timespec="seconds")
        conn.execute("INSERT OR IGNORE INTO offer_status (company, key, status, changed, absences) "
                     "VALUES (?, ?, 'new', ?, 0)", (company, key, now))
        if status is not None:
            conn.execute("UPDATE offer_status SET status = ?, changed = ? WHERE company = ? AND key = ?",
                         (status, now, company, key))
        if note is not None or checked:
            conn.execute("UPDATE offer_status SET check_note = ?, checked = ? WHERE company = ? AND key = ?",
                         (note or "", now if checked else None, company, key))
        if absences is not None:
            conn.execute("UPDATE offer_status SET absences = ? WHERE company = ? AND key = ?", (absences, company, key))
        conn.commit()
    finally:
        conn.close()


def meta(name: str) -> str:
    """A value kept in matching.db ("links_fully_checked": the date of the last check of every link)."""
    if not config.MATCH_DB_PATH.exists():
        return ""
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
    finally:
        conn.close()
    return row["value"] if row else ""


def set_meta(name: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute("INSERT OR REPLACE INTO meta (name, value) VALUES (?, ?)", (name, value))
        conn.commit()
    finally:
        conn.close()


def set_status(company: str, key: str, status: str) -> None:
    """Record what the user did with an offer ("new" removes the record)."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    conn = connect()
    try:
        if status == "new":                     # back to new: its link checks are kept
            conn.execute("UPDATE offer_status SET status = 'new' WHERE company = ? AND key = ?", (company, key))
        else:
            conn.execute("INSERT INTO offer_status (company, key, status, changed) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT (company, key) DO UPDATE SET status = excluded.status, changed = excluded.changed",
                         (company, key, status, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()


def company_rows(company: str, delete: bool = False) -> dict[str, int]:
    """The rows of a company (exact name) in matches and offer_status; delete: removes them (job-watch dev
    forget-company). Checks MATCH_CHAIN first, as every connection."""
    conn = connect()
    with conn:
        counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table} WHERE company = ?", (company,)).fetchone()[0]
                  for table in ("matches", "offer_status")}
        if delete:
            for table in counts:
                conn.execute(f"DELETE FROM {table} WHERE company = ?", (company,))
    conn.close()
    return counts

