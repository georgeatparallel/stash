"""Exercise the same SDK request handlers that run in the Stash subprocess."""

import json
import os
import unittest
from unittest.mock import patch

from stash_source_parallel import client
from stash_source_parallel.pages import MAX_CHARS, filename
from stash_source_parallel.plugin import plugin

URL = "https://example.org/guide?q=1"
OTHER = "https://example.org/guide?q=2"


def rpc(method, **params):
    return plugin.handle(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    )


def init(**settings):
    return rpc("initialize", protocol_version=1, settings=settings)


def page(url=URL, text="The red fox jumps over the river."):
    return {"url": url, "title": "Test\nguide", "full_content": text, "acquired_at": "2026-10-02"}


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PARALLEL_API_KEY": "test-key"}))
        self.research = self.enterContext(patch.object(client, "research"))
        self.refresh = self.enterContext(patch.object(client, "refresh"))

    def test_handshake_and_settings(self):
        hello = init()["result"]
        self.assertEqual(hello["protocol_version"], 1)
        self.assertCountEqual(hello["capabilities"], ["search", "get"])
        self.research.assert_not_called()
        self.refresh.assert_not_called()
        for settings in [{"typo": True}] + [{"max_pages": val} for val in (0, 11, 2.5, True, "2")]:
            with self.subTest(settings=settings):
                self.assertEqual(init(**settings)["error"]["data"]["kind"], "validation")

    def test_search_defaults_to_three_pages(self):
        init()
        self.research.return_value = ({"results": []}, {"results": []})
        rpc("search", query="red fox")
        self.research.assert_called_once_with("red fox", 3, "test-key")

    def test_refresh_rejects_a_different_page(self):
        init()
        self.refresh.return_value = {"results": [page(OTHER)]}
        self.assertEqual(rpc("get", id=URL)["error"]["data"]["kind"], "other")

    def test_validation_occurs_before_network_access(self):
        init()
        for invalid in ("file:///tmp/test", "https://name:pw@example.org", URL + "#anchor"):
            self.assertEqual(rpc("get", id=invalid)["error"]["data"]["kind"], "validation")
        self.assertEqual(rpc("search", query=" ")["error"]["data"]["kind"], "validation")
        narrowed = rpc("search", query="text", filters={"author": "alice"})
        self.assertEqual(narrowed["error"]["data"]["kind"], "unsupported")
        self.refresh.assert_not_called()
        self.research.assert_not_called()

    def test_url_only_search_refreshes_one_page_without_searching(self):
        init()
        self.refresh.return_value = {"results": [page()], "extract_id": "ex_fresh"}
        hits = rpc("search", query=" " + URL + "#anchor ")["result"]["results"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["record"]["id"], URL)
        self.assertIn("Extract: ex_fresh", hits[0]["record"]["body"])
        self.assertNotIn("red fox", hits[0]["record"]["preview"])
        self.refresh.assert_called_once_with(URL, "test-key")
        self.research.assert_not_called()

    def test_invalid_url_only_search_never_sends_credentials(self):
        init()
        error = rpc("search", query="https://name:secret@example.org/page")["error"]
        self.assertEqual(error["data"]["kind"], "validation")
        self.refresh.assert_not_called()
        self.research.assert_not_called()

    def test_live_order_provenance_and_refresh(self):
        init(max_pages=3)
        urls = [URL + "#one", URL + "#two", "https://example.org/missing", OTHER]
        self.research.return_value = (
            {"results": [{"url": u} for u in urls], "search_id": "search_a"},
            {
                "results": [page(OTHER), page(), page("https://unexpected.org")],
                "extract_id": "ex_a",
            },
        )
        hits = rpc("search", query="red fox", limit=8)["result"]["results"]
        self.research.assert_called_once_with("red fox", 3, "test-key")
        self.assertEqual([h["record"]["id"] for h in hits], [URL, OTHER])
        first = hits[0]["record"]
        self.assertNotEqual(first["name"], hits[1]["record"]["name"])
        self.assertIn(
            "Title: Test guide\nAcquired: 2026-10-02\nSearch: search_a\nExtract: ex_a",
            first["body"],
        )
        self.assertNotIn("test-key", str(hits))
        self.refresh.return_value = {"results": [page(text="New text")], "extract_id": "ex_b"}
        refreshed = rpc("get", id=URL)["result"]["record"]
        self.refresh.assert_called_once_with(URL, "test-key")
        self.assertEqual(refreshed["name"], first["name"])
        self.assertIn("Extract: ex_b\n\nNew text", refreshed["body"])

    def test_empty_search_and_failed_extractions_are_distinct(self):
        init()
        self.research.return_value = ({"results": []}, {"results": []})
        self.assertEqual(rpc("search", query="q", limit=1)["result"]["results"], [])
        self.research.assert_called_once_with("q", 1, "test-key")
        incomplete = {"results": [{"url": URL, "excerpts": ["snippet only"]}]}
        self.research.return_value = ({"results": [{"url": URL}]}, incomplete)
        self.assertEqual(rpc("search", query="q")["error"]["data"]["kind"], "other")
        self.refresh.return_value = incomplete
        self.assertEqual(rpc("get", id=URL)["error"]["data"]["kind"], "other")

    def test_preview_ignores_navigation_and_preserves_markdown(self):
        init()
        text = "[Previous](https://example.org/fox/river) [Next](https://example.org/b)\n\nThe red fox crossed the river."
        self.research.return_value = (
            {"results": [{"url": URL}], "search_id": "search_x"},
            {"results": [page(text=text)], "extract_id": "ex_test"},
        )
        first = rpc("search", query="fox river")["result"]["results"][0]["record"]
        self.assertNotIn("fox crossed", first["preview"])
        self.assertNotIn("Previous", first["preview"])
        self.assertIn(text, first["body"])

    def test_link_only_page_uses_title_as_preview(self):
        init()
        self.research.return_value = (
            {"results": [{"url": URL}]},
            {"results": [page(text="[View more](https://example.org/fox)")]},
        )
        record = rpc("search", query="fox")["result"]["results"][0]["record"]
        self.assertEqual(record["preview"], f"{URL} | Test guide | 2026-10-02")

    def test_truncation_is_visible_and_names_are_safe(self):
        init()
        self.refresh.return_value = {"results": [page(text="x" * (MAX_CHARS + 1))]}
        body = rpc("get", id=URL)["result"]["record"]["body"]
        self.assertIn("x" * MAX_CHARS + "\n\n[Truncated by stash-source-parallel]", body)
        self.assertRegex(filename("https://example.org/../%2F"), r"^[a-z0-9-]+\.md$")
