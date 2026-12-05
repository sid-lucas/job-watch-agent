"""What a local model decided about public offers is provisional, until Gemini decides it again.

A local model only replaces Gemini for a time, on the user's choice, and only a measured one
(config.MEASURED_LOCAL_MODELS): it is never taken for reliable, a user may have a weak model. So:

- an offer it sets aside (domain, criteria) is not stored: it stays new, Gemini judges it on the next run;
- an offer it keeps is stored with the names of the models (read_model: the list was read by it,
  domain_model, criteria_model) and marked "local" in the app and on the command line;
- each collection gives these offers to Gemini again (redo), at most LOCAL_REDO_PER_RUN; what a list
  read by it gave (location, link) is replaced when Gemini reads the list again (refresh_listed);
- a list read by it closes no offer (listed.complete_reading).
"""
import json
import sqlite3
from collections.abc import Callable

from job_watch import config
from job_watch.llm import cloud_models, is_local, only_local_left
from job_watch.offers import storage
from job_watch.offers.scoring import ask, domain_kept, full_ad_of, offer_query, offer_verdict
from job_watch.offers.triage import TriageInput, triage_offers


def local_judge(offer: dict) -> str:
    """The local model whose answer decides the verdict of an offer, "" when Gemini gave it."""
    if is_local(offer.get("domain_model")):
        return offer["domain_model"]
    if domain_kept(offer.get("domain")) and is_local(offer.get("criteria_model")):
        return offer["criteria_model"]
    return ""


def local_model(offer: dict) -> str:
    """The local model an offer still depends on, as shown ("gemma4:12b"), "" when none."""
    name = local_judge(offer) or (offer.get("read_model") if is_local(offer.get("read_model")) else "") or ""
    return name.partition(":")[2]


def to_redo(skip: set[tuple[str, str]] = frozenset()) -> list[dict]:
    """The stored offers judged by a local model, the kept ones first; skip: closed or dismissed."""
    conn = storage.connect()
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT rowid AS id, * FROM offers ORDER BY status != 'new', score DESC, fetched DESC").fetchall()
    finally:
        conn.close()
    return [o for o in map(storage.row_to_offer, rows) if local_judge(o) and (o["company"], o["key"]) not in skip]


def redo(skip: set[tuple[str, str]] = frozenset(), log: Callable[[str], None] = lambda line: None,
         stop: Callable[[], bool] | None = None) -> str:
    """Gemini judges again the offers judged by a local model: the domain, then the criteria, each only when
    a local model gave it. An offer Gemini does not answer for stays provisional."""
    waiting = to_redo(skip)
    offers, done, rejected = waiting[:config.LOCAL_REDO_PER_RUN], 0, 0
    triaged = [o for o in offers if is_local(o.get("domain_model"))]
    found = triage_offers([TriageInput(title=o["title"], location=o.get("location") or "", company=o["company"])
                           for o in triaged], models=cloud_models(), log=log) if triaged else []
    for offer, triage in zip(triaged, found):
        if triage.answered:
            offer.update(domain=triage.domain, domain_model=triage.model)
    for number, offer in enumerate(offers, 1):
        if (stop and stop()) or only_local_left():
            break
        if is_local(offer.get("domain_model")):
            continue                                    # no answer of Gemini on its domain
        if domain_kept(offer.get("domain")) and is_local(offer.get("criteria_model")):
            asked = ask(offer_query(offer), full_ad=full_ad_of(offer), log=log, progress=f"again {number}/{len(offers)}")
            if asked is None or asked.criteria_answers is None or is_local(asked.criteria_model):
                continue
            offer.update(asked.model_dump())
        verdict = offer_verdict(offer)
        if verdict is None:
            continue
        before = offer["status"]
        offer.update(status=verdict.status, score=verdict.score, reasons=verdict.reasons)
        _save(offer)
        done += 1
        rejected += verdict.status == "rejected" and before != "rejected"
        log(f"  judged again by Gemini: {offer['company']} {offer['title'][:50]!r}: "
            + ("rejected" if verdict.status == "rejected" else f"kept, score {verdict.score}"))
    return (f"{done} offers judged again by Gemini, {rejected} now rejected, "
            f"{len(waiting) - done} still judged by a local model")


def _save(offer: dict) -> None:
    conn = storage.connect()
    try:
        conn.execute("UPDATE offers SET domain = ?, domain_model = ?, criteria_questions = ?, criteria_answers = ?, "
                     "criteria_model = ?, full_ad = ?, status = ?, score = ?, reasons = ? WHERE company = ? AND key = ?",
                     (offer.get("domain") or "", offer.get("domain_model") or "", offer.get("criteria_questions") or "",
                      None if offer.get("criteria_answers") is None
                      else json.dumps(offer["criteria_answers"], ensure_ascii=False),
                      offer.get("criteria_model") or "", int(bool(offer.get("full_ad"))), offer["status"],
                      offer["score"], json.dumps(offer["reasons"], ensure_ascii=False), offer["company"], offer["key"]))
        conn.commit()
    finally:
        conn.close()


def refresh_listed(conn: sqlite3.Connection, collection) -> None:
    """A list read by Gemini: the location and the link of its offers that came from a reading by a local
    model are replaced. Nothing for a list read by a local model."""
    if collection.read_model:
        return
    for offer in collection.offers:
        conn.execute("UPDATE offers SET location = ?, link = ?, read_model = '' WHERE company = ? AND key = ? "
                     "AND coalesce(read_model, '') != ''",
                     (offer.location, offer.link, collection.company, offer.key))
