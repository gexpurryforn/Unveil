"""In-process fake OAuth token/revoke endpoint for tests (M8, spec §11.2).

A loopback ``http.server`` that speaks just enough of the OAuth2 token
and revocation protocol for deterministic tests. REAL Google/Microsoft
endpoints are never contacted from tests.

Usage::

    server = FakeOAuthServer()
    server.start()
    server.token_responses = [(400, {"error": "invalid_grant"})]
    ... exercise code under test with urls under server.base_url ...
    server.stop()
"""

import json
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_TOKEN_RESPONSE = {
    "access_token": "access-marker",
    "refresh_token": "refresh-marker",
    "expires_in": 3600,
    "scope": "fake-scope",
    "token_type": "Bearer",
}


class _Handler(BaseHTTPRequestHandler):
    """Serves POST /token and POST /revoke from server-side config."""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length else b""
        self.server.recorded.append(
            {"path": self.path, "body": body, "headers": dict(self.headers)}
        )
        if self.path == "/token":
            if self.server.delay_seconds:
                time.sleep(self.server.delay_seconds)
            status, payload = self._next_token_response()
            self._send(status, payload)
        elif self.path == "/revoke":
            if self.server.delay_seconds:
                time.sleep(self.server.delay_seconds)
            self._send(self.server.revoke_status, b"")
        else:
            self._send(404, b"not found")

    def _next_token_response(self):
        queue = self.server.token_responses
        if queue:
            return queue.popleft()
        return 200, dict(DEFAULT_TOKEN_RESPONSE)

    def _send(self, status, payload):
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload).encode("utf-8")
            ctype = "application/json"
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
            ctype = "text/plain"
        elif payload is None:
            data = b""
            ctype = "text/plain"
        else:
            data = bytes(payload)
            ctype = "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def log_message(self, *args):  # silence per-request stderr noise
        pass


class _QuietServer(ThreadingHTTPServer):
    """Suppresses handler-thread tracebacks when a test client aborts.

    Timeout tests deliberately leave mid-response; the resulting
    ConnectionAborted/BrokenPipe in the handler thread is expected
    noise, not a test failure.
    """

    def handle_error(self, request, client_address):
        pass


class FakeOAuthServer:
    """Programmable loopback OAuth endpoint. Thread-safe enough for tests."""

    def __init__(self):
        self._httpd = _QuietServer(("127.0.0.1", 0), _Handler)
        # Config surface read by _Handler via self.server.*
        self._httpd.token_responses = deque()
        self._httpd.revoke_status = 200
        self._httpd.delay_seconds = 0.0
        self._httpd.recorded = []
        self._thread = None

    # -- lifecycle -------------------------------------------------------

    def start(self):
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread:
            self._thread.join(timeout=5)

    def reset(self):
        """Clear queued responses, recordings, delays, and status."""
        self._httpd.token_responses = deque()
        self._httpd.revoke_status = 200
        self._httpd.delay_seconds = 0.0
        self._httpd.recorded = []

    # -- test-facing config ------------------------------------------------

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def token_responses(self):
        return self._httpd.token_responses

    @token_responses.setter
    def token_responses(self, value):
        self._httpd.token_responses = deque(value)

    @property
    def revoke_status(self):
        return self._httpd.revoke_status

    @revoke_status.setter
    def revoke_status(self, value):
        self._httpd.revoke_status = value

    @property
    def delay_seconds(self):
        return self._httpd.delay_seconds

    @delay_seconds.setter
    def delay_seconds(self, value):
        self._httpd.delay_seconds = float(value)

    @property
    def recorded(self):
        return self._httpd.recorded