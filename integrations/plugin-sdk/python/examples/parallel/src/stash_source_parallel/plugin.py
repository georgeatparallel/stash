"""Search Parallel and return each web page as a Markdown record for Stash."""

from dataclasses import dataclass, field

from stash_plugin import Failure, Plugin, Record

from . import client
from .pages import fetched_pages, page_id

plugin = Plugin("parallel")


@dataclass(frozen=True)
class Source:
    max_pages: int
    key: str | None = field(repr=False)


@plugin.initialize
def start(settings: dict, env: dict) -> Source:
    unknown = settings.keys() - {"max_pages"}
    if unknown:
        raise Failure.validation(f"Unknown settings: {', '.join(sorted(unknown))}")
    maximum = settings.get("max_pages", 3)
    if type(maximum) is not int or not 1 <= maximum <= 10:
        raise Failure.validation("max_pages must be an integer from 1 to 10")
    return Source(maximum, env.get("PARALLEL_API_KEY", "").strip() or None)


@plugin.search
def search(state: Source, query: str, limit: int | None) -> list[Record]:
    query = query.strip()
    if not query:
        raise Failure.validation("Provide a nonempty search query")
    count = state.max_pages if limit is None else min(limit, state.max_pages)
    if count <= 0:
        return []
    # A URL on its own is a request for that page, not a keyword search.
    if query.lower().startswith(("http://", "https://")) and not any(c.isspace() for c in query):
        return [get(state, page_id(query))]

    found, fetched = client.research(query, count, state.key)
    if not found["results"]:
        return []
    pages = {p.id: p for p in fetched_pages(fetched, found.get("search_id", ""))}
    records = [pages[url] for url in client.result_urls(found["results"], count) if url in pages]
    if not records:
        raise Failure.other("Parallel returned search results but no matching page content")
    return records


@plugin.get
def get(state: Source, id: str) -> Record:
    url = page_id(id)
    if not url or url != id:
        raise Failure.validation("Expected a Parallel page ID")
    response = client.refresh(url, state.key)
    for page in fetched_pages(response):
        if page.id == id:
            return page
    # Stash removes a projected page on not_found. An extraction error is inconclusive.
    raise Failure.other("Parallel could not refresh this page. Retaining the previous capture.")


def main() -> None:
    plugin.run()
