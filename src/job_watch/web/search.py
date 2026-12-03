import os

import requests

from job_watch import config  # noqa: F401  (reads the .env of the job-watch folder: SERPER_API_KEY)


SERPER_URL = "https://google.serper.dev/search"


def search_offer(company: str, title: str, max_results: int = 5) -> list[dict]:
    """Search the web for a job offer. Return a list of {title, link, snippet}."""
    return web_search(f"{company} {title}", max_results)


def web_search(query: str, max_results: int = 5) -> list[dict]:
    """One Serper request (one credit), results for Switzerland. Return a list of {title, link, snippet}."""
    return web_search_with_graph(query, max_results)["results"]


def web_search_with_graph(query: str, max_results: int = 5) -> dict:
    """One Serper request (one credit), results for Switzerland: {"results": [{title, link, snippet}],
    "knowledge_graph": {title, type, description, website} or None (Google's card about an entity)}."""
    response = requests.post(
        SERPER_URL,
        headers={"X-API-KEY": os.environ["SERPER_API_KEY"]},
        json={"q": query, "gl": "ch", "num": max_results},
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    results = [{"title": item.get("title", ""), "link": item.get("link", ""), "snippet": item.get("snippet", "")}
               for item in data.get("organic", [])]
    graph = data.get("knowledgeGraph")
    if isinstance(graph, dict) and graph.get("title"):
        graph = {name: str(graph.get(name) or "") for name in ("title", "type", "description", "website")}
    else:
        graph = None
    return {"results": results, "knowledge_graph": graph}
