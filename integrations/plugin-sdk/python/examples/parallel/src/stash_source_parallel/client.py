"""Read-only access to Parallel's hosted MCP tools, one connection per Stash request."""

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx2
from mcp import Client, Implementation, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import PARSE_ERROR
from stash_plugin import Failure

from .pages import page_id

ENDPOINT = "https://mcp.parallel.ai/mcp?tools=web_search,web_fetch"
PACKAGE = "stash-source-parallel"
MAX_EVENT_BYTES = 8 * 1024 * 1024

# The SDK logs raw response bodies on parsing failures. Stash can overlap requests,
# so suppress that logger for the lifetime of this plugin process.
logging.getLogger("mcp.client.streamable_http").disabled = True


def _failure(error: Exception, status: int = 0) -> Failure:
    # The SDK's task group can wrap a tool failure in one or more exception groups.
    while isinstance(error, ExceptionGroup):
        error = error.exceptions[0]
    if isinstance(error, Failure):
        return error
    if isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return Failure.other("Parallel timed out. Try a smaller result limit.")
    if isinstance(error, httpx2.RequestError):
        return Failure.other("Could not reach Parallel MCP. Check your network connection.")
    if isinstance(error, httpx2.HTTPStatusError):
        status = error.response.status_code
    if status == 413 or (
        isinstance(error, MCPError) and "Server-sent event exceeded" in error.message
    ):
        return Failure.other("Parallel response too large. Request fewer or smaller pages.")
    if status >= 400:
        if status in (401, 403):
            return Failure.access_denied(f"Parallel denied access (HTTP {status}). Check your key.")
        if status == 429:
            return Failure.other("Parallel rate limit reached. Wait before trying again.")
        return Failure.other(f"Parallel MCP returned HTTP {status}.")
    if isinstance(error, MCPError) and error.code == PARSE_ERROR:
        return Failure.malformed("Parallel MCP sent an invalid response.")
    return Failure.other("Parallel MCP request failed.")


@asynccontextmanager
async def _connection(key: str | None):
    release = version(PACKAGE)
    headers = {"User-Agent": f"{PACKAGE}/{release}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    status = 0

    async def observe(response: httpx2.Response):
        # MCP converts HTTP errors to generic RPC failures and also polls via GET.
        nonlocal status
        if response.request.method == "POST":
            status = response.status_code

    try:
        # Leave time for Stash to process the records before its 30 second deadline.
        async with (
            asyncio.timeout(24),
            httpx2.AsyncClient(
                headers=headers, timeout=15, event_hooks={"response": [observe]}
            ) as http,
        ):
            transport = streamable_http_client(
                ENDPOINT, http_client=http, max_sse_event_size=MAX_EVENT_BYTES
            )
            identity = Implementation(name=PACKAGE, version=release)
            async with Client(transport, client_info=identity, read_timeout_seconds=15) as client:
                yield client
    except Exception as error:  # noqa: BLE001 - sanitize third-party exceptions at the RPC boundary
        # Never surface server bodies, credentials or SDK traces. Stash retries
        # transient failure kinds automatically, which could repeat billable calls.
        raise _failure(error, status) from None


async def _call(client: Client, tool: str, arguments: dict) -> dict:
    result = await client.call_tool(tool, arguments)
    if result.is_error:
        raise Failure.other(f"Parallel {tool} returned a tool error.")
    payload = result.structured_content
    if payload is None:
        text = next((part.text for part in result.content if part.type == "text"), "")
        try:
            payload = json.loads(text)
        except ValueError:
            raise Failure.malformed(f"Parallel {tool} returned invalid JSON.") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise Failure.malformed(f"Parallel {tool} returned an invalid result set.")
    return payload


def result_urls(results: list, limit: int) -> list[str]:
    urls = []
    for hit in results:
        url = page_id(hit.get("url")) if isinstance(hit, dict) else ""
        if url and url not in urls:
            urls.append(url)
        if len(urls) == limit:
            break
    return urls


def research(query: str, limit: int, key: str | None) -> tuple[dict, dict]:
    """Search once and fetch the best distinct pages together, preserving partial results."""
    if not 1 <= limit <= 10:
        raise Failure.validation("Parallel accepts a result limit between 1 and 10.")

    async def run():
        async with _connection(key) as client:
            objective = f"Find authoritative sources and passages relevant to {query}"
            # Parallel accepts only bare domains after site: and no quoted phrases.
            keywords = re.sub(
                r"(?i)\bsite:(?:https?://)?([^/\s]+)(?:/\S*)?", r"site:\1", query.replace('"', "")
            )
            search = await _call(
                client, "web_search", {"objective": objective, "search_queries": [keywords]}
            )
            urls = result_urls(search["results"], limit)
            if not urls:
                return search, {"results": [], "errors": []}
            args = {"urls": urls, "objective": objective[:200], "full_content": True}
            if not key and search.get("session_id"):
                args["session_id"] = search["session_id"]
            return search, await _call(client, "web_fetch", args)

    return asyncio.run(run())


def refresh(url: str, key: str | None) -> dict:
    """Fetch a single known page again without repeating a search."""

    async def run():
        async with _connection(key) as client:
            args = {"urls": [url], "full_content": True, "allow_live_fetch": True}
            return await _call(client, "web_fetch", args)

    return asyncio.run(run())
