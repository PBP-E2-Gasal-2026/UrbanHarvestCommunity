import json
import multiprocessing
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import SimpleTestCase

from llm_searching.exceptions import ProviderUnavailable
from llm_searching.provider_http import bounded_chat

REQUEST = {
    "model": "google/gemma-3-27b-it",
    "messages": [{"role": "user", "content": "tomat"}],
}


def completion(content):
    return json.dumps(
        {
            "id": "gen-1",
            "object": "chat.completion",
            "created": 1,
            "model": "google/gemma-3-27b-it",
            "system_fingerprint": None,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": content},
                }
            ],
        }
    ).encode()


class LocalServer:
    def __init__(self, handler):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}/api/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class ProviderDeadlineTests(SimpleTestCase):
    def assert_no_provider_process(self):
        self.assertFalse(
            any(
                p.name.startswith("llm-provider-")
                for p in multiprocessing.active_children()
            )
        )

    def test_trickling_response_is_cancelled_before_a_chunk_finishes(self):
        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "10000")
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        with LocalServer(SlowHandler) as server:
            started = time.monotonic()
            with self.assertRaises(ProviderUnavailable):
                bounded_chat(
                    REQUEST, api_key="key", server_url=server.url, deadline_seconds=1
                )
            self.assertLess(time.monotonic() - started, 3)
            self.assert_no_provider_process()

    def test_sdk_request_reaches_chat_endpoint_and_returns_content(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                seen["path"] = self.path
                seen["auth"] = self.headers.get("Authorization")
                length = int(self.headers.get("Content-Length", 0))
                seen["body"] = json.loads(self.rfile.read(length))
                body = completion('{"ok": true}')
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with LocalServer(Handler) as server:
            content = bounded_chat(
                REQUEST, api_key="key", server_url=server.url, deadline_seconds=10
            )
        self.assertEqual(content, '{"ok": true}')
        self.assertEqual(seen["path"], "/api/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer key")
        self.assertEqual(seen["body"]["model"], REQUEST["model"])
        self.assert_no_provider_process()

    def test_http_errors_are_sanitized_without_retrying(self):
        calls = []

        class FailingHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = b'{"error": {"code": 500, "message": "secret provider detail"}}'
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with (
            LocalServer(FailingHandler) as server,
            self.assertRaises(ProviderUnavailable) as caught,
        ):
            bounded_chat(
                REQUEST, api_key="key", server_url=server.url, deadline_seconds=10
            )
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(len(calls), 1)
        self.assert_no_provider_process()
