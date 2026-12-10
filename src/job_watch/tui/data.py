"""What the terminal app shows, read from the databases (read only, no model call).

The offers come from offers.db (public data); the match percent and what the user did with each offer
(its status: new, seen, dismissed: shown "Hidden") from data/personal/matching.db, read and written by
matching/store.py, which checks MATCH_CHAIN first: the app shows personal data locally only.
"""
import re

from pydantic import BaseModel

from job_watch import config
from job_watch.application.files import EditableFile, editable_files
from job_watch.application.document import Generated, generated_for
from job_watch.application.run import Generation, What, generate
from job_watch.matching import labels
from job_watch.matching.eligibility import unquoted
from job_watch.matching.requirements import stored_requirements
from job_watch.matching.run import match_with_profile, redo_checker, stored_matching, waiting_offers
from job_watch.offers.career_sites import ListsState, lists_state
from job_watch.registry.store import load_registry
from job_watch.offers.ad_text import AdFetch, fetch_ad
from job_watch.offers.provisional import local_model
from job_watch.offers.rescore import score_one
from job_watch.offers.scoring import offer_verdict
from job_watch.matching.links import LinkCheck, active_offers, check_all, check_offers, check_one, estimate_seconds
from job_watch.matching.store import link_states, meta, scores, set_status, statuses
from job_watch.offers import storage


class OfferRow(BaseModel):
    """One line of the offers table."""
    id: int
    title: str
    company: str
    source: str
    score: int
    fetched: str
    location: str = ""
    match: float | None = None      # match percent, None when not matched yet
    blocking: list[str] = []        # blocking gaps of the matching
    excluded: list[str] = []        # conditions of the ad the profile fails: Not eligible
    parts: dict = {}                # parts of the match percent (compare.Parts), {} when stored before 3.7.0
    musts: int | None = None        # must requirements kept, when matched (few: the percent is no score)
    status: str = "new"             # new (never opened), seen, dismissed, closed
    docs: str = ""                  # documents already generated: "CV · L", "CV", "L", ""
    local: str = ""                 # local model it was judged by, until Gemini does (offers/provisional.py)
    redo: bool = False              # its match must be done again: requirements or profile changed (↻)
    kept: bool = True               # kept by the collection with a score of at least MIN_SCORE; False: Not kept
    first_seen: str = ""            # when it was first seen, in full (fetched: its day only)

    @property
    def label(self) -> str | None:
        """Apply, Long shot, Check, Not eligible (matching/labels.py); None when not matched yet."""
        return None if self.match is None else labels.label(self.match, self.blocking, self.musts, self.excluded,
                                                            self.parts.get("capped"))


class HomeNumbers(BaseModel):
    total: int                      # offers stored
    kept: int                       # scored and not rejected
    shown: int                      # kept with a score of at least MIN_SCORE (the offers table)
    rejected: int
    matched: int                    # shown offers with a match percent
    best: OfferRow | None = None    # best match among them labelled Apply or Long shot
    last_fetched: str | None = None
    statuses: dict[str, int] = {}   # shown offers by status: new, seen, dismissed (shown "Hidden"), closed
    links_checked: str = ""         # the date every link was last checked ("" never)
    new_apply: int = 0              # shown offers labelled Apply never opened
    redo: int = 0                   # shown offers whose match must be done again (↻)
    waiting: int = 0                # offers waiting to be matched (with ad text), as the Match tab
    lists: ListsState = ListsState()    # the company lists of the registry and their last readings


def offer_rows(min_score: int | None = None, not_kept: bool = False) -> list[OfferRow]:
    """Kept offers with a score of at least min_score (MIN_SCORE by default), by label (Apply, Long shot,
    Check, Not eligible), best match first in each (in Check, the offers matched on too few must
    requirements last: their percent is no score), the offers not matched last; equal matches by
    score, then the most recently first seen. not_kept: also the offers the collection did not keep (rejected,
    not scored, or under min_score), last, with kept False."""
    min_score = config.MIN_SCORE if min_score is None else min_score
    matched, done, kept, to_redo = scores(), statuses(), storage.kept_offers(min_score=min_score), redo_checker()
    rows = [_row(o, matched, done, generated, to_redo) for o, generated in zip(kept, generated_for(kept))]
    if not_kept:
        others = storage.not_kept_offers(min_score)
        rows += [_row(o, matched, done, generated, to_redo).model_copy(update={"kept": False})
                 for o, generated in zip(others, generated_for(others))]
    rows.sort(key=lambda r: (not r.kept, r.match is None, *label_order(r)))           # stable
    return rows


def label_order(row: OfferRow) -> tuple:
    """The order of the matched offers in the table: by label, then (in Check, the offers matched on too
    few must requirements last) the best match first."""
    return labels.rank(row.label) if row.label else 0, few_requirements(row.musts), -(row.match or 0)


few_requirements = labels.few_requirements


def few_words(musts: int) -> str:
    """Why the match percent of an offer is not a score, the same words in the detail and the table."""
    return f"Only {musts} must requirement{'' if musts == 1 else 's'} in the ad: the percent is not a score"


def must_count(offer: dict) -> int | None:
    """The must requirements of its stored requirements, checked again (no LLM call); None without any."""
    found = stored_requirements(offer)
    return None if found is None else sum(r.kind == "must" for r in found)


def _row(offer: dict, matched: dict, done: dict, generated: Generated, to_redo) -> OfferRow:
    match, blocking, excluded, parts = matched.get((offer["company"], offer["key"]), (None, [], [], {}))
    musts = must_count(offer) if match is not None else None
    return OfferRow(id=offer["id"], title=offer["title"], company=offer["company"], source=offer.get("source") or "",
                    score=offer["score"] or 0, fetched=(offer.get("fetched") or "")[:10],
                    first_seen=offer.get("fetched") or "", location=offer.get("location") or "",
                    match=match, blocking=blocking, excluded=excluded, parts=parts, musts=musts,
                    status=done.get((offer["company"], offer["key"]), "new"), docs=docs_mark(generated),
                    local=local_model(offer), redo=match is not None and to_redo(offer))


def offer_row(offer_id: int) -> OfferRow | None:
    """One line of the offers table read again (after an action on it); None when it is no longer shown
    (not stored, rejected, not scored, or below MIN_SCORE)."""
    offer = storage.offer_by_id(offer_id)
    if (offer is None or offer.get("status") != "new" or offer.get("score") is None
            or offer["score"] < config.MIN_SCORE):
        return None
    return _row(offer, scores(), statuses(), generated_for([offer])[0], redo_checker())


def docs_mark(generated: Generated) -> str:
    """The Docs column: "CV · L" (both), "CV", "L" (the letter only), "" (none yet)."""
    return " · ".join(mark for mark, there in (("CV", generated.cv), ("L", generated.letter)) if there)


def docs_words(generated: Generated) -> str:
    if generated.cv and generated.letter:
        return "CV and letter generated"
    if generated.cv or generated.letter:
        return f"{'CV' if generated.cv else 'Letter'} generated"
    return "No CV or letter yet"


def home_numbers() -> HomeNumbers:
    """Every number of the Home tab, read locally (databases, registry), no call."""
    counts, rows = storage.summary(), offer_rows()
    matched = [r for r in rows if r.match is not None]
    active = [r for r in matched if r.status in ACTIVE and r.label in (labels.APPLY, labels.LONG_SHOT)]
    return HomeNumbers(total=counts["total"], kept=counts["kept"], shown=len(rows), rejected=counts["rejected"],
                       matched=len(matched), best=active[0] if active else None,
                       last_fetched=(counts["last_fetched"] or "")[:16] or None,
                       statuses={s: sum(r.status == s for r in rows) for s in ("new", "seen", "dismissed", "closed")},
                       links_checked=meta("links_fully_checked"),
                       new_apply=sum(r.status == "new" and r.label == labels.APPLY for r in rows),
                       redo=sum(r.redo for r in rows), waiting=len(waiting_offers()[0]),
                       lists=lists_state(load_registry()))


# The statuses of the active offers (the others: dismissed, shown "Hidden", and closed)
ACTIVE = ("new", "seen")


def set_offer_status(offer_id: int, status: str) -> None:
    offer = storage.offer_by_id(offer_id)
    if offer is not None:
        set_status(offer["company"], offer["key"], status)


def offer_status(offer_id: int) -> str:
    offer = storage.offer_by_id(offer_id)
    return statuses().get((offer["company"], offer["key"]), "new") if offer else "new"


def mark_seen(offer_id: int) -> None:
    """The detail of a new offer was opened: seen (a hidden offer stays hidden)."""
    if offer_status(offer_id) == "new":
        set_offer_status(offer_id, "seen")


def toggle_hidden(offer_id: int) -> str:
    """Hide an offer (status "dismissed"), or restore a hidden one (as seen); its new status."""
    status = "seen" if offer_status(offer_id) == "dismissed" else "dismissed"
    set_offer_status(offer_id, status)
    return status


VERDICTS = ("covered", "partial", "missing", "unknown")


class Preview(BaseModel):
    """One offer in brief for the preview of Offers and the detail: its scores, its requirements."""
    title: str
    company: str
    location: str
    source: str
    link: str
    score: int | None
    fetched: str
    match: float | None = None
    blocking: list[str] = []
    excluded: list[str] = []                    # conditions of the ad the profile fails: Not eligible
    parts: dict = {}                            # parts of the match percent (compare.Parts)
    musts: int | None = None                    # must requirements kept, when matched
    status: str = "new"
    check_note: str = ""                        # the last check of its link ("closed: HTTP 404")
    generated: Generated = Generated()          # its CV and letter already written, and their folder
    counts: dict[str, dict[str, int]] = {}      # kind ("must", "nice") -> verdict -> number
    missing: list[str] = []                     # must requirements missing (labels)
    why_no_details: str = ""                    # why the requirements are not shown
    has_ad: bool = True                         # the text of its ad is stored
    full_ad: bool = True                        # that text is the whole ad (its page read, not cut)
    local: str = ""                             # local model it was judged by, until Gemini does
    ad_note: str = ""                           # why not ("title not found in the page, 2 tries")


def ad_note(offer: dict) -> str:
    """Why an offer has no ad text, with its tries ("" when unknown: stored before the reasons were)."""
    note, tries = offer.get("detail_note") or "", offer.get("detail_tries") or 0
    return f"{note}, {tries} {'try' if tries == 1 else 'tries'}" if note and tries > 1 else note


def local_words(model: str) -> str:
    """What the mark "local" means, the same words in the detail and the table."""
    return f"local: judged by {model}, provisional until Gemini judges it again (next collection)"


def why_lines(found: "Preview") -> list[str]:
    """Why this label and this percent, in plain words, built from the stored parts (no LLM): what blocks
    first (Not eligible, Check: "PhD required", "Senior role", "Off-target role"), then how the percent is made,
    then what caps it at Long shot (2 years required, a soft blocker: "German required (long shot)"). Empty
    when not matched."""
    if found.match is None:
        return []
    parts, lines = found.parts, []
    name = labels.label(found.match, found.blocking, found.musts, found.excluded, parts.get("capped"))
    reasons = found.excluded if name == labels.NOT_ELIGIBLE else found.blocking if name == labels.CHECK else []
    if reasons:
        more = f" (and {len(reasons) - 1} more, below)" if len(reasons) > 1 else ""
        lines.append(f"{name}: {unquoted(reasons[0])}{more}.")
    elif name == labels.CHECK:                      # too few must requirements
        lines.append(f"{name}: only {found.musts} must requirement{'' if found.musts == 1 else 's'} in the ad, "
                     "the percent is not a score.")
    if not parts:
        return lines
    counts = {verdict: sum(kind.get(verdict, 0) for kind in found.counts.values()) for verdict in VERDICTS}
    shown = []
    if sum(counts.values()):
        shown.append(f"{counts['covered']} of {sum(counts.values())} covered")
        shown += [f"{counts[verdict]} {verdict}" for verdict in ("partial", "unknown") if counts[verdict]]
    requirements = f"requirements {parts.get('coverage', 0):.0f}%" + (f" ({', '.join(shown)})" if shown else "")
    role = [f"role {parts.get('role', 'unknown').replace('_', '-')}", *(f"+{word}" for word in parts.get("positive", [])),
            *(f"-{word}" for word in parts.get("negative", []))]
    lines.append(f"{found.match:.0f}% = {requirements} + role fit {parts.get('role_fit', 0):.0f}% ({', '.join(role)}).")
    lines += [f"{unquoted(reason)}." for reason in parts.get("capped", [])]
    return lines


_YEARS_REASON = re.compile(r"^(?:\d+(?:\.\d+)? years? required|Several years required)\b")


def years_reason(reason: str) -> bool:
    """A reason of years asked (eligibility.py: "3 years required", "Several years required"), not a soft
    blocker of the whole ad ("German required")."""
    return bool(_YEARS_REASON.match(reason))


def part_lines(found: "Preview") -> list[str]:
    """How the match percent of a matched offer was reached, one line per part: the requirements covered,
    the fit of the role, the signals found, the years of experience, the confidence (must requirements
    kept) and the ad read (empty or not whole). Empty when not matched."""
    if found.match is None:
        return []
    parts, lines = found.parts, []
    if parts:
        lines.append(f"Requirements {parts.get('coverage', 0):.0f}% · weight {config.MATCH_COVERAGE_WEIGHT:g}")
        lines.append(f"Role fit {parts.get('role_fit', 0):.0f}% (role {parts.get('role', 'unknown').replace('_', '-')})"
                     f" · weight {config.MATCH_ROLE_WEIGHT:g}")
        signals = [*(f"+ {word}" for word in parts.get("positive", [])),
                   *(f"- {word}" for word in parts.get("negative", []))]
        lines.append(f"Signals {', '.join(signals)}" if signals else "Signals none found")
        capped = parts.get("capped", [])
        lines += [f"{'Years' if years_reason(reason) else 'Capped'} {reason}" for reason in capped]
        if not any(years_reason(reason) for reason in [*capped, *found.excluded, *found.blocking]):
            lines.append("Years none asked above the profile that count")
    else:
        lines.append("Parts not stored (job-watch match --rescore)")
    if found.musts is not None:
        few = " (too few: the percent is no score)" if labels.few_requirements(found.musts) else ""
        lines.append(f"Confidence {found.musts} must requirements, {config.MATCH_MIN_REQUIREMENTS} at least{few}")
    if not found.has_ad:
        lines.append("Ad empty: matched on the listing only")
    elif not found.full_ad:
        lines.append("Ad not whole (cut, or a summary): some requirements may be missing")
    return lines


def no_ad_words(found: "Preview") -> str:
    """"No ad text (reason)", the same words in the detail and the table."""
    return f"No ad text ({found.ad_note})" if found.ad_note else "No ad text"


def fetch_ad_text(offer_id: int, log=None) -> AdFetch | None:
    """The page of an offer without ad text opened again: its text, and the criteria asked on it."""
    offer = storage.offer_by_id(offer_id)
    return fetch_ad(offer, log=log) if offer else None


def read_ad_again(offer_id: int, log=None) -> tuple[AdFetch | None, str]:
    """An offer matched on too few must requirements: its page read again; another text, kept by the
    criteria asked on it, is matched again (its requirements extracted on that text). (fetch, "" or
    why not matched)."""
    offer = storage.offer_by_id(offer_id)
    if offer is None:
        return None, ""
    done = fetch_ad(offer, log=log, again=True)
    if done.result != "fetched" or done.status != "new":
        return done, ""
    return done, match_offer(offer_id, log=log)


def preview(offer_id: int) -> Preview | None:
    """The offer of this id, for the preview and the detail (None when it is not stored any more)."""
    offer = storage.offer_by_id(offer_id)
    if offer is None:
        return None
    match, blocking, excluded, parts = scores().get((offer["company"], offer["key"]), (None, [], [], {}))
    found = Preview(title=offer["title"], company=offer["company"], location=offer.get("location") or "",
                    source=offer.get("source") or "", link=offer.get("link") or offer.get("list_url") or "",
                    score=offer.get("score"), fetched=offer.get("fetched") or "", match=match, blocking=blocking,
                    excluded=excluded, parts=parts, musts=must_count(offer) if match is not None else None,
                    status=statuses().get((offer["company"], offer["key"]), "new"),
                    check_note=link_states().get((offer["company"], offer["key"]), {}).get("note", ""),
                    generated=generated_for([offer])[0], has_ad=bool((offer.get("description") or "").strip()),
                    full_ad=bool(offer.get("full_ad")),
                    ad_note=ad_note(offer), local=local_model(offer))
    results, why = stored_matching(offer)
    if results is None:
        return found.model_copy(update={"why_no_details": why})
    results = [r for r in results if r.counted]         # an availability is never a gap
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


class Steps(BaseModel):
    """Where an offer stands: score (criteria) -> match -> CV / letter (each needs the step before)."""
    scored: bool
    matched: bool                               # its stored match is usable (requirements and profile as then)
    rejected: bool = False                      # rejected by the criteria: no match, no CV or letter
    why_not_matched: str = ""


def offer_steps(offer_id: int) -> Steps | None:
    offer = storage.offer_by_id(offer_id)
    if offer is None:
        return None
    results, why = stored_matching(offer)
    return Steps(scored=offer_verdict(offer) is not None, matched=results is not None, why_not_matched=why,
                 rejected=offer.get("status") == "rejected")


def score_offer(offer_id: int, log=None) -> str:
    """The criteria asked for an offer not scored (1 LLM call, public data); "" or why not."""
    return score_one(offer_id, log=log)


def match_offer(offer_id: int, log=None) -> str:
    """The requirements of the ad, then the comparison with the profile (local); "" or why not."""
    offer = storage.offer_by_id(offer_id)
    if offer is None:
        return "this offer is no longer stored"
    runs = match_with_profile([offer], log=log)
    run = runs[0] if runs else None
    if run is None or run.status != "matched":
        return {"no_text": "no ad text stored", "no_requirement": "no requirement found in the ad",
                "requirements_failed": "the requirements could not be extracted",
                "comparison_failed": "the comparison failed"}.get(run.status if run else "", "not matched")
    return ""


def generate_documents(offer_id: int, what: What, log=None, on_stage=None) -> Generation:
    """The CV, the letter or both (application/run.py: the app never holds the profile or the catalog);
    on_stage: told "CV" then "letter"."""
    return generate(offer_id, what, log=log, on_stage=on_stage)


class QueueItem(BaseModel):
    """An offer ticked for the Generate tab, and where it stands."""
    id: int
    company: str
    title: str
    matched: bool                               # its stored match usable: needed to write its CV and letter
    rejected: bool = False                      # rejected by the criteria: skipped
    generated: Generated = Generated()


def queue_items(offer_ids: set[int]) -> list[QueueItem]:
    """The offers ticked (still stored), best match first, as in the Offers table."""
    matched = scores()
    items = []
    for offer_id in offer_ids:
        offer = storage.offer_by_id(offer_id)
        if offer is None:
            continue
        steps = offer_steps(offer_id)
        items.append((matched.get((offer["company"], offer["key"]), (-1.0, []))[0] or -1.0,
                      QueueItem(id=offer_id, company=offer["company"], title=offer["title"],
                                matched=bool(steps and steps.matched), rejected=bool(steps and steps.rejected),
                                generated=generated_for([offer])[0])))
    return [item for _, item in sorted(items, key=lambda pair: (-pair[0], pair[1].title))]


def to_make(what: What, generated: Generated) -> What | None:
    """The documents asked that are not written yet ("both" with a CV already written: the letter only);
    None when every one asked is already written."""
    missing = [doc for doc in (("cv", "letter") if what == "both" else (what,))
               if not (generated.cv if doc == "cv" else generated.letter)]
    return None if not missing else "both" if len(missing) == 2 else missing[0]


def files_to_edit() -> list[EditableFile]:
    """The files edited by hand, for the command palette: paths only, never read here."""
    return editable_files()


def check_offer_link(offer_id: int) -> LinkCheck | None:
    """The link of one offer checked now (closed when its page is gone)."""
    offer = storage.offer_by_id(offer_id)
    return check_one(offer) if offer else None


def links_to_check(ids: set[int] | None = None) -> list[dict]:
    """The active offers with a link (among these ids; None: every kept offer), checked the longest ago first."""
    return [offer for offer in active_offers() if ids is None or offer["id"] in ids]


def links_estimate(offers: list[dict]) -> float:
    """Seconds to check these links (matching/links.estimate_seconds)."""
    return estimate_seconds(offers)


def check_links(offers: list[dict], on_start=None, on_done=None, stop=None) -> tuple[int, bool]:
    return check_offers(offers, on_start=on_start, on_done=on_done, stop=stop)


def check_all_links(on_start=None, on_done=None, stop=None) -> tuple[int, bool]:
    return check_all(on_start=on_start, on_done=on_done, stop=stop)
