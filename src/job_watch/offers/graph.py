from langgraph.graph import StateGraph, START, END

from job_watch import config
from job_watch.registry.store import load_registry

from job_watch.offers.career_sites import companies_to_read, fetch_career_sites
from job_watch.offers.nodes import (check_links, deduplicate, fetch_missing_ads, fetch_rss, redo_local, save_results,
                                    score_offers, triage_rss)
from job_watch.offers.state import JobState


# What a collection stopped now keeps, and what waits (the app and job-watch collect say it)
STOPPED_NOW = ("the companies finished are saved; the company in progress and the new offers not scored yet "
               "are read again on the next run.")


def build_graph():
    """Build and compile the job-watch graph."""
    builder = StateGraph(JobState)

    # Nodes
    builder.add_node("fetch_rss", fetch_rss)
    builder.add_node("fetch_career_sites", fetch_career_sites)
    builder.add_node("triage_rss", triage_rss)
    builder.add_node("deduplicate", deduplicate)
    builder.add_node("score_offers", score_offers)
    builder.add_node("save_results", save_results)
    builder.add_node("redo_local", redo_local)
    builder.add_node("check_links", check_links)
    builder.add_node("fetch_missing_ads", fetch_missing_ads)

    # Edges
    builder.add_edge(START, "fetch_rss")
    builder.add_edge("fetch_rss", "triage_rss")
    builder.add_edge("triage_rss", "fetch_career_sites")
    builder.add_edge("fetch_career_sites", "deduplicate")
    builder.add_edge("deduplicate", "score_offers")
    builder.add_edge("score_offers", "save_results")
    builder.add_edge("save_results", "redo_local")
    builder.add_edge("redo_local", "check_links")
    builder.add_edge("check_links", "fetch_missing_ads")
    builder.add_edge("fetch_missing_ads", END)

    return builder.compile()


def planned_steps(sources: list[str], companies: list[str] | None = None, read_all: bool = False) -> int:
    """Steps of a run that end with "done" or "failed" whatever happens (progress of the terminal app):
    each RSS feed, each career site collected (companies: only these; read_all: the ones read recently
    too), the criteria, the save, the local results judged again, the link checks and the missing ad texts."""
    feeds = len(config.SETTINGS.rss_feeds) if "rss" in sources else 0
    if "career_sites" in sources:
        to_read, _skipped, to_check = companies_to_read(load_registry(), companies, read_all)
        sites = len(to_read) + len(to_check)                # a row each, the companies set aside too
    else:
        sites = 0
    return feeds + sites + 5
