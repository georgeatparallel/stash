"""Convert full Parallel fetch results into stable Markdown records for Stash."""

import hashlib
import re
from collections.abc import Iterator
from urllib.parse import urldefrag, urlsplit

from stash_plugin import Record

# Ten pages still fit Stash's 16 MiB wire limit even with JSON escaping.
MAX_CHARS = 120_000


def page_id(url: object) -> str:
    if not isinstance(url, str) or len(url) > 8192 or any(c.isspace() or ord(c) < 32 for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        _ = parsed.port  # Access validates the port range and syntax.
        if parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None:
            return urldefrag(url).url
    except ValueError:
        pass
    return ""


def filename(url: str) -> str:
    parsed = urlsplit(url)
    parent, _, leaf = parsed.path.rstrip("/").rpartition("/")
    if leaf.lower() in {"index.md", "index.html", "index.htm", "readme.md"}:
        leaf = parent.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"[^a-z0-9-]+", "-", f"{parsed.hostname}-{leaf or 'home'}".lower()).strip("-")
    digest = hashlib.sha256(url.encode()).hexdigest()[:16]
    return f"{slug[:72] or 'page'}-{digest}.md"


def one_line(value: object) -> str:
    return " ".join(value.split())[:500] if isinstance(value, str) else ""


def fetched_pages(response: dict, search_id: str = "") -> Iterator[Record]:
    """Yield only complete fetch hits. A failed extraction must not overwrite a good page."""
    results = response.get("results")
    if not isinstance(results, list):
        return
    for page in results:
        if not isinstance(page, dict):
            continue
        url = page_id(page.get("url"))
        content = page.get("full_content")
        if not url or not isinstance(content, str) or not content.strip():
            continue
        title = one_line(page.get("title"))
        header = [f"Source: {url}"]
        for label, value in [
            ("Title", title),
            ("Acquired", page.get("acquired_at")),
            ("Search", search_id),
            ("Extract", response.get("extract_id")),
        ]:
            if text := one_line(value):
                header.append(f"{label}: {text}")
        if len(content) > MAX_CHARS:
            content = content[:MAX_CHARS] + "\n\n[Truncated by stash-source-parallel]"
        body = "\n".join(header) + "\n\n" + content.rstrip() + "\n"
        # Keep text in the file so readers can check its age before using it.
        preview = " | ".join(filter(None, (url[:240], title, one_line(page.get("acquired_at")))))
        yield Record(id=url, name=filename(url), body=body, preview=preview)
