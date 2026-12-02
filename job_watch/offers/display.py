"""Printing of the new offers of a collection on the command line (scripts/collect.py)."""
from collections.abc import Callable
from urllib.parse import quote_plus


def search_link(offer: dict) -> str:
    """Build a web search link to find the offer on the company's own site."""
    return "https://www.google.com/search?q=" + quote_plus(f"{offer['company']} {offer['title']}")


def print_offer(offer: dict, out: Callable[[str], None] = print) -> None:
    """Score, title, reasons with their quotes, location and links of one offer, one line at a time to
    out (scripts/collect.py: the run journal, never with a match percent, which is personal data)."""
    out(f"\n{offer['score']:4d}  {offer['title']} @ {offer['company']}  [{offer['source']}]")
    for reason in offer["reasons"]:
        out(f"      {reason}")
    if offer.get("location") and offer["location"] != "unknown":
        out(f"      Location: {offer['location']}")
    if offer["link"]:
        out(f"            Offer:  {offer['link']}")
    else:
        out(f"            List:   {offer.get('list_url', '-')}  (no own link for this offer)")
    out(f"            Search: {search_link(offer)}")
