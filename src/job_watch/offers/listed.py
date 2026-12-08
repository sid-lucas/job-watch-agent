"""listed_offers table: every offer seen in a company job list, interesting or not.

Only what the listing shows (title, location, link), never the detail of the offer. A new
offer is inserted with first_seen; an offer already known only gets its last_seen updated,
so first_seen tells which offers are new since the previous run.

The offer key (extraction.offer_key) is unique within one company only: a reference number
or a title and location can repeat between companies, so the primary key is (company, key).
"""
import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from job_watch import config
from job_watch.list_agent.extraction import CheckedOffer
from job_watch.llm import is_local
from job_watch.offers.scoring import Asked

SCHEMA = """
CREATE TABLE IF NOT EXISTS listed_offers (
    company     TEXT NOT NULL,
    key         TEXT NOT NULL,
    title       TEXT NOT NULL,
    location    TEXT NOT NULL,
    link        TEXT NOT NULL,
    verified    INTEGER NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    kept        INTEGER,            -- 1 kept by the filter, 0 not kept, NULL not filtered
    domain              TEXT,       -- triage (offers.triage), NULL when not triaged or no valid answer
    triage_reason       TEXT,       -- a few words of the triage: why this domain
    reject_reason       TEXT,       -- domain or reject criteria that set the offer aside, when kept = 0
    criteria_questions  TEXT,       -- criteria answered on the listing data (offers.scoring), raw
    criteria_answers    TEXT,       -- JSON, null when every model failed
    criteria_model      TEXT,
    PRIMARY KEY (company, key)
)
"""
ADDED_COLUMNS = {"domain": "TEXT", "triage_reason": "TEXT", "reject_reason": "TEXT", "criteria_questions": "TEXT", "criteria_answers": "TEXT",
                 "criteria_model": "TEXT"}


# Each reading of a company job list: how it stopped and what it found, to know whether it was read
# completely (complete_reading) before an offer missing from it is taken for closed
READINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS list_readings (
    company       TEXT NOT NULL,
    read_at       TEXT NOT NULL,        -- the time of the run, as last_seen
    stop          TEXT,                 -- stop reason of the list agent ("finish: last_page_reached"...)
    stated_total  INTEGER,              -- the total of offers the page states, if any
    found         INTEGER,              -- offers found (checked, deduplicated)
    failed_chunks INTEGER,              -- text chunks every model failed on
    complete      INTEGER NOT NULL,     -- 1: read completely
    why_not       TEXT,                 -- why the reading is not complete
    deferred      INTEGER,              -- new offers left for the next run (criteria waiting); NULL: before
    PRIMARY KEY (company, read_at)
)
"""
COMPLETE_STOPS = ("finish: last_page_reached", "finish: no_pagination")
LOCAL_READING = "read by the local model"


def complete_reading(stop: str, stated_total: int | None, found: int, failed_chunks: int, read_model: str = "") -> str:
    """Why a reading of a list is not complete ("" when it is): read by Gemini only, the list agent stopped
    at the last page or on a list without pagination, no chunk failed, and at least the total the page
    states. read_model: the local model that read it, even in part: never complete."""
    if read_model:
        return f"{LOCAL_READING} {read_model.partition(':')[2]}"
    if stop not in COMPLETE_STOPS:
        return f"the list agent stopped before the end ({stop})"
    if failed_chunks:
        return f"{failed_chunks} chunks failed at the extraction"
    if stated_total is not None and found < stated_total:
        return f"{found} offers found for {stated_total} stated on the page"
    return ""


def site_or_budget_stop(stop: str) -> bool:
    """A stop of the list agent by the site, or by one of its own budgets (LLM calls, pages, steps, nothing new):
    neither Gemini nor an unclear error ("error", "llm_failed", "session error: ...", "no tool call")."""
    return (stop.startswith("finish:") or stop in ("llm_budget", "page_budget", "no_new_content")
            or stop.startswith("recursion_limit"))


def partly_read(stop: str, found: int, failed_chunks: int, read_model: str = "", deferred: int = 0) -> bool:
    """A reading that is not complete, or would not be, that still counts as an attempt (skipped for
    COLLECT_SKIP_HOURS): offers found, stopped by the site or a budget, Gemini all along (no local model, no
    chunk failed, no offer left for the next run)."""
    return found > 0 and site_or_budget_stop(stop) and not failed_chunks and not read_model and not deferred


def _readings_table(conn: sqlite3.Connection) -> None:
    """list_readings created, and its column deferred added to a table created before it."""
    conn.execute(READINGS_SCHEMA)
    if "deferred" not in {row[1] for row in conn.execute("PRAGMA table_info(list_readings)")}:
        conn.execute("ALTER TABLE list_readings ADD COLUMN deferred INTEGER")


def save_reading(conn: sqlite3.Connection, company: str, read_at: str, stop: str, stated_total: int | None,
                 found: int, failed_chunks: int, read_model: str = "", deferred: int = 0) -> None:
    """Record one reading of a company list (written with the listed offers, in the same transaction)."""
    _readings_table(conn)
    why = complete_reading(stop, stated_total, found, failed_chunks, read_model)
    conn.execute("INSERT OR REPLACE INTO list_readings (company, read_at, stop, stated_total, found, failed_chunks, "
                 "complete, why_not, deferred) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (company, read_at, stop, stated_total, found, failed_chunks, int(not why), why, deferred))


def latest_readings(conn: sqlite3.Connection) -> dict[str, tuple[str, bool, bool]]:
    """company -> (read_at, complete, deferred) of its last reading. A company stopped while it was read
    has no reading of that run: its last one counts."""
    rows = conn.execute("SELECT company, read_at, complete, deferred FROM list_readings AS r WHERE read_at = "
                        "(SELECT MAX(read_at) FROM list_readings WHERE company = r.company)")
    return {company: (read_at, bool(complete), bool(deferred)) for company, read_at, complete, deferred in rows}


def read_recently(conn: sqlite3.Connection, hours: float, now: datetime | None = None) -> set[str]:
    """The companies whose last reading is less than hours old, left no offer for the next run, and was
    complete or partly read (partly_read: offers found, stopped by the site or a budget)."""
    since = (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
    rows = conn.execute("SELECT company, read_at, complete, stop, found, failed_chunks, why_not, deferred "
                        "FROM list_readings AS r WHERE read_at = "
                        "(SELECT MAX(read_at) FROM list_readings WHERE company = r.company)")
    recent = set()
    for company, read_at, complete, stop, found, failed_chunks, why_not, deferred in rows:
        local = "local" if (why_not or "").startswith(LOCAL_READING) else ""
        attempt = complete or partly_read(stop or "", found or 0, failed_chunks or 0, local)
        if attempt and not deferred and datetime.fromisoformat(read_at) >= since:
            recent.add(company)
    return recent


def stored_readings_read_only(hours: float, now: datetime | None = None) -> tuple[dict[str, tuple[str, bool, bool]], set[str]]:
    """latest_readings and read_recently of config.DB_PATH opened read only (nothing created or written):
    empty without a database or a reading."""
    if not config.DB_PATH.exists():
        return {}, set()
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    try:
        return latest_readings(conn), read_recently(conn, hours, now)
    except sqlite3.OperationalError:            # a database made before list_readings
        return {}, set()
    finally:
        conn.close()


# Readings of a company list that failed because of the site, in a row (career_sites.site_failure): the last
# one is skipped for COLLECT_SKIP_HOURS as a complete reading, and SET_ASIDE_AFTER of them set the company aside
# ("to check") until a reading with read_all or another job list URL. A successful reading deletes the row.
ATTEMPTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS list_failures (
    company       TEXT PRIMARY KEY,
    url           TEXT NOT NULL,        -- the job list read: another URL (a new import) starts again from zero
    attempted_at  TEXT NOT NULL,        -- time of the last failure (UTC, ISO)
    failures      INTEGER NOT NULL,     -- failures in a row
    last_error    TEXT NOT NULL
)
"""
SET_ASIDE_AFTER = 3


class Failures(NamedTuple):
    url: str
    attempted_at: str
    failures: int
    last_error: str


def site_failures(conn: sqlite3.Connection) -> dict[str, Failures]:
    """company -> its failures in a row (empty for a database made before them)."""
    try:
        rows = conn.execute("SELECT company, url, attempted_at, failures, last_error FROM list_failures")
    except sqlite3.OperationalError:
        return {}
    return {company: Failures(*values) for company, *values in rows}


def record_site_failure(conn: sqlite3.Connection, company: str, url: str, error: str,
                        now: datetime | None = None) -> int:
    """One more failure of the company list (one again from zero on another URL); returns the failures in a row."""
    before = site_failures(conn).get(company)
    failures = before.failures + 1 if before and before.url == url else 1
    conn.execute("INSERT OR REPLACE INTO list_failures (company, url, attempted_at, failures, last_error) "
                 "VALUES (?, ?, ?, ?, ?)",
                 (company, url, (now or datetime.now(timezone.utc)).isoformat(), failures, error))
    conn.commit()
    return failures


def clear_site_failures(conn: sqlite3.Connection, companies: list[str]) -> None:
    conn.executemany("DELETE FROM list_failures WHERE company = ?", [(name,) for name in companies])
    conn.commit()


def failures_read_only() -> dict[str, Failures]:
    """site_failures of config.DB_PATH opened read only (nothing created): empty without a database."""
    if not config.DB_PATH.exists():
        return {}
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    try:
        return site_failures(conn)
    finally:
        conn.close()


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database (config.DB_PATH by default, read at call time) and create the tables if needed."""
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.execute(SCHEMA)
    conn.execute(ATTEMPTS_SCHEMA)
    _readings_table(conn)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(listed_offers)")}
    for name, kind in ADDED_COLUMNS.items():        # table created before the triage: add the columns
        if name not in columns:
            conn.execute(f"ALTER TABLE listed_offers ADD COLUMN {name} {kind}")
    conn.commit()
    return conn


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def known_keys(conn: sqlite3.Connection, company: str) -> set[str]:
    """Keys of the offers of this company already in listed_offers (read only), without those a local
    model set aside by the criteria (older versions stored them): they are judged again."""
    return {row[0] for row in conn.execute("SELECT key, kept, criteria_model FROM listed_offers WHERE company = ?",
                                           (company,)) if row[1] != 0 or not is_local(row[2])}


def stored_asked(row: sqlite3.Row) -> Asked | None:
    """Criteria answered on the listing data, as stored with a listed offer (None: never asked)."""
    if not row["criteria_questions"]:
        return None
    answers = None if row["criteria_answers"] is None else json.loads(row["criteria_answers"])
    return Asked(criteria_questions=row["criteria_questions"], criteria_answers=answers,
                 criteria_model=row["criteria_model"] or "", full_ad=False)


def _asked_values(offer: CheckedOffer) -> tuple:
    if offer.asked is None:
        return None, None, None
    answers = offer.asked.criteria_answers
    return (offer.asked.criteria_questions,
            None if answers is None else json.dumps([a.model_dump() for a in answers], ensure_ascii=False),
            offer.asked.criteria_model)


def save_listed_offers(conn: sqlite3.Connection, company: str, offers: list[CheckedOffer], seen: str,
                       keep: Callable[[CheckedOffer], bool] | None = None, commit: bool = True) -> list[str]:
    """Insert the new offers, update last_seen of the known ones. Return the keys of the new offers.

    keep: filter deciding the kept column of new offers (None: not filtered). A known offer
    keeps its stored values: only last_seen changes.
    commit: False to leave the commit to the caller, so that listed_offers and offers are
    written in one transaction (an offer is never known here without being in offers).
    """
    for offer in offers:
        if not offer.key:
            raise ValueError(f"offer without key (deduplicate() not called): {offer.title!r}")
    known = known_keys(conn, company)
    new = [o for o in offers if o.key not in known]
    conn.executemany(
        """
        INSERT OR REPLACE INTO listed_offers (company, key, title, location, link, verified, first_seen, last_seen, kept,
                                   domain, triage_reason, reject_reason,
                                   criteria_questions, criteria_answers, criteria_model)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(company, o.key, o.title, o.location, o.link, int(o.verified), seen, seen,
          None if keep is None else int(keep(o)), o.domain, o.triage_reason,
          "; ".join(o.rejected_by), *_asked_values(o)) for o in new],
    )
    conn.executemany(
        "UPDATE listed_offers SET last_seen = ? WHERE company = ? AND key = ?",
        [(seen, company, o.key) for o in offers if o.key in known],
    )
    if commit:
        conn.commit()
    return [o.key for o in new]
