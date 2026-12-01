"""What the terminal app shows, read from the databases (read only, no model call).

The offers come from offers.db (public data); the match percent from data/personal/matching.db,
read by matching/store.py, which checks MATCH_CHAIN first: the app shows personal data locally only.
"""
from pydantic import BaseModel

from job_watch import config
from job_watch.matching.run import stored_matching
from job_watch.matching.store import scores
from job_watch.offers import storage


class OfferRow(BaseModel):
    """One line of the offers table."""
    id: int
    title: str
    company: str
    source: str
    score: int
    fetched: str
    match: float | None = None      # match percent, None when not matched yet
    blocking: list[str] = []        # blocking gaps of the matching


class HomeNumbers(BaseModel):
    total: int                      # offers stored
    kept: int                       # scored and not rejected
    shown: int                      # kept with a score of at least MIN_SCORE (the offers table)
    rejected: int
    matched: int                    # shown offers with a match percent
    best: OfferRow | None = None    # best match among them
    last_fetched: str | None = None


def offer_rows(min_score: int | None = None) -> list[OfferRow]:
    """Kept offers with a score of at least min_score (MIN_SCORE by default), best match first, the
    offers not matched last; equal matches by score, then the most recently first seen."""
    min_score = config.MIN_SCORE if min_score is None else min_score
    matched = scores()
    rows = [OfferRow(id=o["id"], title=o["title"], company=o["company"], source=o.get("source") or "",
                     score=o["score"], fetched=(o.get("fetched") or "")[:10],
                     match=matched.get((o["company"], o["key"]), (None, []))[0],
                     blocking=matched.get((o["company"], o["key"]), (None, []))[1])
            for o in storage.kept_offers(min_score=min_score)]
    rows.sort(key=lambda r: r.match is None)                  # stable: the score order of kept_offers is kept
    rows.sort(key=lambda r: -(r.match or 0))
    return rows


def home_numbers() -> HomeNumbers:
    counts, rows = storage.summary(), offer_rows()
    matched = [r for r in rows if r.match is not None]
    return HomeNumbers(total=counts["total"], kept=counts["kept"], shown=len(rows), rejected=counts["rejected"],
                       matched=len(matched), best=matched[0] if matched else None,
                       last_fetched=(counts["last_fetched"] or "")[:16] or None)


def showing_line(shown: int, matched: int) -> str:
    """What the offers table shows: the offers kept with a score of at least MIN_SCORE, out of every
    offer stored (the others are hidden: rejected by the criteria, below the score, or not scored)."""
    hidden = max(0, storage.summary()["total"] - shown)
    offers = "offer" if shown == 1 else "offers"
    return (f"Showing {shown} {offers} with score >= {config.MIN_SCORE} ({hidden} hidden) — "
            f"{matched} matched, best match first; ! = blocking gap")


VERDICTS = ("covered", "partial", "missing", "unknown")


class Preview(BaseModel):
    """The panel next to the offers table: the offer in full, its scores, its requirements in brief."""
    title: str
    company: str
    location: str
    source: str
    link: str
    score: int | None
    fetched: str
    match: float | None = None
    blocking: list[str] = []
    counts: dict[str, dict[str, int]] = {}      # kind ("must", "nice") -> verdict -> number
    missing: list[str] = []                     # must requirements missing (labels)
    why_no_details: str = ""                    # why the requirements are not shown


def preview(offer_id: int) -> Preview | None:
    """The offer of this id, for the preview panel (None when it is not stored any more)."""
    offer = storage.offer_by_id(offer_id)
    if offer is None:
        return None
    match, blocking = scores().get((offer["company"], offer["key"]), (None, []))
    found = Preview(title=offer["title"], company=offer["company"], location=offer.get("location") or "",
                    source=offer.get("source") or "", link=offer.get("link") or offer.get("list_url") or "",
                    score=offer.get("score"), fetched=offer.get("fetched") or "", match=match, blocking=blocking)
    results, why = stored_matching(offer)
    if results is None:
        return found.model_copy(update={"why_no_details": why})
    counts = {kind: {v: sum(r.kind == kind and r.verdict == v for r in results) for v in VERDICTS}
              for kind in ("must", "nice")}
    missing = [r.label for r in results if r.kind == "must" and r.verdict == "missing"]
    return found.model_copy(update={"counts": counts, "missing": missing})


class RequirementLine(BaseModel):
    """One requirement of the ad with its verdict and its proof in the profile (local display only)."""
    kind: str                                   # "must", "nice"
    label: str
    verdict: str                                # covered, partial, missing, unknown
    proof: str = ""                             # the profile line that gave the verdict
    reason: str = ""


class Detail(BaseModel):
    """The detail screen of an offer: everything stored about it."""
    id: int
    preview: Preview
    reasons: list[str] = []                     # the criteria that counted, or rejected it, with their quotes
    status: str = ""
    requirements: list[RequirementLine] = []
    description: str = ""


def offer_detail(offer_id: int) -> Detail | None:
    offer = storage.offer_by_id(offer_id)
    found = preview(offer_id)
    if offer is None or found is None:
        return None
    results, _why = stored_matching(offer)
    lines = [RequirementLine(kind=r.kind, label=r.label + (f" [{r.option}]" if r.option else ""), verdict=r.verdict,
                             proof=f"{r.line.id} {r.line.text}" if r.line else "", reason=r.reason)
             for r in results or []]
    return Detail(id=offer_id, preview=found, reasons=offer.get("reasons") or [], status=offer.get("status") or "",
                  requirements=lines, description=offer.get("description") or "")
