"""Printing of stored or new offers, shared by scripts/collect.py and scripts/show_offers.py."""
from collections.abc import Callable
from urllib.parse import quote_plus


def search_link(offer: dict) -> str:
    """Build a web search link to find the offer on the company's own site."""
    return "https://www.google.com/search?q=" + quote_plus(f"{offer['company']} {offer['title']}")


def print_offer(offer: dict, out: Callable[[str], None] = print) -> None:
    """Score, title, reasons with their quotes, location and links of one offer, one line at a time to
    out (scripts/collect.py: the run journal, never with a match percent, which is personal data)."""
    out(f"\n{offer['score']:4d}  {offer['title']} @ {offer['company']}  [{offer['source']}]")
    if "match" in offer:                    # scripts/show_offers.py --by-match
        match = "not matched" if offer["match"] is None else f"{offer['match']:.0f}%"
        blocking = f" | BLOCKING: {'; '.join(offer['blocking'])}" if offer.get("blocking") else ""
        out(f"      Match: {match}{blocking}")
    for reason in offer["reasons"]:
        out(f"      {reason}")
    if offer.get("location") and offer["location"] != "unknown":
        out(f"      Location: {offer['location']}")
    if offer["link"]:
        out(f"            Offer:  {offer['link']}")
    else:
        out(f"            List:   {offer.get('list_url', '-')}  (no own link for this offer)")
    out(f"            Search: {search_link(offer)}")
