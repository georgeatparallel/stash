import unittest
from unittest.mock import AsyncMock, patch

import httpx2
from mcp.types import CallToolResult, TextContent
from stash_plugin import Failure

from stash_source_parallel import client


def response(**data):
    return CallToolResult(content=[], structured_content=data)


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(client, "version", return_value="1.2.3"))
        self.http = self.enterContext(patch.object(httpx2, "AsyncClient"))
        self.mcp = self.enterContext(patch.object(client, "Client"))
        self.call = AsyncMock()
        self.mcp.return_value.__aenter__.return_value.call_tool = self.call

    def test_anonymous_batch_preserves_order_and_partial_errors(self):
        second_url = "https://example.com/b?x=1"
        pages = [
            "https://example.com/a#one",
            "https://example.com/a#two",
            "file:///bad",
            "https://[bad",
            "https://example.org:bad/",
            "https://username:token@example.com/",
            second_url,
            "https://example.com/c",
        ]
        hits = [{"url": url, "excerpts": ["snippet"]} for url in pages]
        partial = {"results": [{"url": second_url}], "errors": [{"url": pages[0]}]}
        self.call.side_effect = [response(results=hits, session_id="first"), response(**partial)]
        search, fetch = client.research("a lengthy task " * 20, 2, None)
        self.assertEqual(search["results"], hits)
        self.assertEqual(fetch, partial)
        self.assertEqual(self.call.await_count, 2)
        first, second = self.call.await_args_list
        self.assertEqual(first.args[0], "web_search")
        self.assertNotIn("session_id", first.args[1])
        self.assertEqual(second.args[0], "web_fetch")
        args = second.args[1]
        self.assertEqual(args["urls"], ["https://example.com/a", second_url])
        self.assertEqual(args["session_id"], "first")
        self.assertTrue(args["full_content"])
        self.assertLessEqual(len(args["objective"]), 200)
        headers = self.http.call_args.kwargs["headers"]
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers["User-Agent"], "stash-source-parallel/1.2.3")
        self.assertEqual(self.mcp.call_args.kwargs["client_info"].name, client.PACKAGE)

    def test_key_stays_in_header_and_skips_anonymous_fields(self):
        self.call.side_effect = [
            response(results=[{"url": "https://example.com"}], session_id="first"),
            response(results=[]),
        ]
        client.research("test", 1, "test-secret")
        headers = self.http.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer test-secret")
        self.assertNotIn("session_id", self.call.await_args.args[1])
        self.assertNotIn("test-secret", str(self.call.await_args_list))

    def test_zero_hits_skips_fetch(self):
        self.call.return_value = response(results=[])
        self.assertEqual(client.research("empty", 2, None)[1], {"results": [], "errors": []})
        self.call.assert_awaited_once()

    def test_search_preserves_objective_but_uses_supported_keyword_syntax(self):
        self.call.return_value = response(results=[])
        query = 'site:docs.example.org/sub/page "service limits"'
        client.research(query, 2, None)
        args = self.call.await_args.args[1]
        self.assertIn(query, args["objective"])
        self.assertEqual(args["search_queries"], ["site:docs.example.org service limits"])

    def test_refresh_accepts_json_text_without_search(self):
        url = "https://example.com"
        content = TextContent(type="text", text='{"results": [], "extract_id":"id"}')
        self.call.return_value = CallToolResult(content=[content])
        self.assertEqual(client.refresh(url, None)["extract_id"], "id")
        self.call.assert_awaited_once_with(
            "web_fetch", {"urls": [url], "full_content": True, "allow_live_fetch": True}
        )

    def test_bad_response_is_not_a_successful_empty_search(self):
        self.call.return_value = response(results=None)
        with self.assertRaises(Failure) as error:
            client.research("test", 1, None)
        self.assertEqual(error.exception.kind, "malformed")

    def test_transport_and_tool_errors_are_redacted_without_retry(self):
        secret = "private-credential"
        limited = httpx2.HTTPStatusError(
            secret, request=httpx2.Request("POST", client.ENDPOINT), response=httpx2.Response(429)
        )
        failures = [
            ExceptionGroup("transport", [limited]),
            TimeoutError(secret),
            CallToolResult(is_error=True, content=[TextContent(type="text", text=secret)]),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure)):
                self.call.reset_mock()
                self.call.side_effect = [failure]
                with self.assertRaises(Failure) as error:
                    client.research("test", 1, secret)
                self.assertNotIn(secret, str(error.exception))
                self.assertEqual(error.exception.kind, "other")
                self.call.assert_awaited_once()
