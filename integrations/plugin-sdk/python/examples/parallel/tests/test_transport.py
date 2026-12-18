"""Exercise the MCP SDK with synthetic HTTP responses, without a server or credentials."""

import io
import json
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import httpx2
from stash_plugin import Failure

from stash_source_parallel import client

MARKER = "synthetic-private-response"


class TransportTest(unittest.TestCase):
    def check_failure(self, response, expected):
        calls = []
        stderr = io.StringIO()

        async def handle(request):
            if request.method != "POST":
                return httpx2.Response(405)
            message = json.loads(request.content)
            method = message["method"]
            if method == "initialize":
                result = {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "test", "version": "1"},
                }
                return httpx2.Response(
                    200, json={"jsonrpc": "2.0", "id": message["id"], "result": result}
                )
            if method == "notifications/initialized":
                return httpx2.Response(202)
            if method == "tools/call":
                calls.append(message["params"]["name"])
                if isinstance(response, Exception):
                    raise response
                return response
            return httpx2.Response(404)

        real_client = httpx2.AsyncClient

        def transport(**kwargs):
            return real_client(transport=httpx2.MockTransport(handle), **kwargs)

        with (
            patch.object(client, "version", return_value="1.2.3"),
            patch.object(httpx2, "AsyncClient", side_effect=transport),
            redirect_stderr(stderr),
            self.assertRaises(Failure) as failure,
        ):
            client.research("test", 1, MARKER)
        self.assertEqual(calls, ["web_search"])
        self.assertIn(expected, failure.exception.message)
        self.assertNotIn(MARKER, failure.exception.message + stderr.getvalue())
        return failure.exception.kind

    def test_http_status_survives_mcp_error_conversion(self):
        for status, message in ((401, "401"), (403, "403"), (429, "rate limit"), (500, "500")):
            with self.subTest(status=status):
                kind = self.check_failure(httpx2.Response(status, text=MARKER), message)
                self.assertEqual(kind, "access_denied" if status in (401, 403) else "other")

    def test_timeout_and_network_have_different_guidance(self):
        self.check_failure(httpx2.ReadTimeout(MARKER), "timed out")
        self.check_failure(httpx2.ConnectError(MARKER), "network")

    def test_malformed_responses_do_not_log_raw_bytes(self):
        for content_type, body in [
            ("application/json", MARKER),
            ("text/event-stream", f"data: {MARKER}\n\n"),
        ]:
            with self.subTest(content_type=content_type):
                response = httpx2.Response(200, text=body, headers={"content-type": content_type})
                self.assertEqual(self.check_failure(response, "invalid response"), "malformed")

    def test_oversize_event_does_not_trigger_retry(self):
        response = httpx2.Response(
            200, text=f"data: {MARKER * 100}\n\n", headers={"content-type": "text/event-stream"}
        )
        with patch.object(client, "MAX_EVENT_BYTES", 512):
            self.check_failure(response, "too large")
