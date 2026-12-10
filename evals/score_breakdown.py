"""The collection score of stored offers, criterion by criterion, from the stored answers (no LLM call,
nothing written, the database opened read only): the same checks and the same sum as job-watch rescore
(offers/scoring.verdict, offers/criteria.judge), with the criteria of criteria.toml as they are now.

The score is not computed from the title alone: each [[criteria]] question was answered by the LLM when the
offer was collected (on the listing, then on the whole ad when its page was read); a "yes" counts only with
its quote found in the text. A title not stored has no answers: only the code criteria can be shown.

    python -u -m evals.score_breakdown "AI Internship: Legacy Code Modernization"
    python -u -m evals.score_breakdown "Security Analyst Tier 1" --company "Kudelski Security"

The title is matched without case, accents or spaces; a title ending with "…" (or "...") on its start; with
--part, any stored title that contains it.
"""
import argparse
import sqlite3
from datetime import date

from job_watch import config
from job_watch.offers import storage
from job_watch.offers.ask_criteria import check_offer, full_read
from job_watch.offers.criteria import _code_matches, judge
from job_watch.offers.prefilter import fold
from job_watch.offers.scoring import domain_rejection, offer_query, posted_date, stored_asked, verdict

CUT = ("…", "...")


def title_found(wanted: str, title: str, part: bool) -> bool:
    plain = wanted.strip()
    start = plain.endswith(CUT)
    wanted, title = fold(plain.removesuffix("…").removesuffix("...")), fold(title)
    return wanted in title if part else title.startswith(wanted) if start else title == wanted


def stored_offers(title: str, company: str | None, part: bool) -> list[dict]:
    if not config.DB_PATH.exists():
        return []
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT rowid AS id, * FROM offers").fetchall()
    finally:
        conn.close()
    offers = [storage.row_to_offer(row) for row in rows]
    return [o for o in offers if title_found(title, o["title"], part)
            and (company is None or fold(company) in fold(o["company"]))]


def effect(criterion) -> str:
    if criterion.reject:
        return "reject"
    return f"{criterion.points:+d}" + (f" (group {criterion.group})" if criterion.group else "")


def breakdown(offer: dict, today: date) -> list[str]:
    """The lines of one stored offer: what was read, each criterion with its answer, the code criteria, the
    score as computed now and as stored."""
    settings, query, asked = config.SETTINGS, offer_query(offer), stored_asked(offer)
    full = full_read(query, bool(asked and asked.full_ad))
    lines = [f"#{offer['id']}  {offer['company']} | {offer['title']}",
             f"  stored: status {offer.get('status')}, score {offer.get('score')} (min_score {config.MIN_SCORE}); "
             f"source {offer.get('source')}; domain {offer.get('domain') or '-'}",
             f"  text read: {'the whole ad' if full else 'the listing or a part of the ad'} "
             f"({len(query.ad)} characters of ad); answers by {asked.criteria_model if asked else '-'}"]
    if rejected := domain_rejection(offer.get("domain")):
        return [*lines, f"  {rejected.reasons[0]}"]
    if asked is None or asked.criteria_questions != settings.questions_id:
        return [*lines, "  no answers to the current questions: not scored now (asked again at the next collection)"]
    checked = check_offer(settings, query, asked.full_ad, asked.criteria_answers)
    raw = {a.id: a.answer for a in asked.criteria_answers or []}
    found = judge(settings, checked, query.company, posted_date(offer), today)
    lines.append("  criteria (LLM answer -> checked by the code):")
    for index, (criterion, answer) in enumerate(zip(settings.criteria, checked)):
        given = raw.get(f"c{index + 1}", "no answer")
        why = "" if given != "yes" or answer.answer == "yes" else f"  ({answer.note.split(': ', 1)[1]})" if answer.note else \
            "  (an absence counts only when the whole ad was read)" if criterion.absence else \
            "  (yes without its quote found in the text)"
        counted = not criterion.reject and any(reason.startswith(f"{criterion.short} ({criterion.points:+d}): ")
                                               for reason in found.reasons)
        mark = "counted" if answer.answer == "yes" and counted else \
            "rejects" if answer.answer == "yes" and criterion.reject else \
            "not counted (a better yes in its group)" if answer.answer == "yes" else ""
        quote = f'  "{" ".join(answer.quote.split())[:80]}"' if answer.answer == "yes" and answer.quote else ""
        lines.append(f"    {effect(criterion):>22}  {criterion.short:<50} {given} -> {answer.answer}{why}"
                     f"{'  ' + mark if mark else ''}{quote}")
    code = _code_matches(settings, query.company, posted_date(offer), today)
    lines.append("  code criteria: " + (", ".join(f"{m.label} ({'reject' if m.reject else f'{m.points:+d}'})"
                                                  for m in code) or "none applies"))
    again = verdict(query, asked, offer.get("domain"), posted_date(offer), today)
    lines.append(f"  score now: {again.score if again else '-'} ({again.status if again else 'not scored'})"
                 + ("; " + "; ".join(again.reasons) if again and again.status == "rejected" else ""))
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.score_breakdown", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("title", help="the title of a stored offer")
    parser.add_argument("--company", help="only the offers of this company (a part of its name)")
    parser.add_argument("--part", action="store_true", help="every stored title that contains the given one")
    args = parser.parse_args(argv)
    offers = stored_offers(args.title, args.company, args.part)
    if not offers:
        code = _code_matches(config.SETTINGS, args.company or "", None, date.today())
        print(f"No stored offer with this title in {config.DB_PATH}: no LLM answers to show (try --part). "
              f"Code criteria for the company given: "
              + (", ".join(f"{m.label} ({m.points:+d})" for m in code) or "none applies"))
        return
    for offer in offers:
        print("\n".join(breakdown(offer, date.today())) + "\n")


if __name__ == "__main__":
    main()
