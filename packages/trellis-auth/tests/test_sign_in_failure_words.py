"""What a failed sign-in says: a wrong password and an Egeria that is down are told apart. Loopback only."""
from __future__ import annotations

import http.server
import socket
import threading

import pytest

from trellis_auth import AuthConfig
from trellis_auth import auth as module


def _answering(status):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize("status,answers", [(200, True), (401, True), (404, True), (500, True),
                                            (502, False), (503, False), (504, False)])
def test_a_failed_sign_in_says_whether_egeria_answers(status, answers):
    server = _answering(status)
    try:
        cfg = AuthConfig(jwt_secret="s" * 40, egeria_view_server="vs",
                         egeria_platform_url=f"http://127.0.0.1:{server.server_port}")
        assert module.sign_in_failure_words(cfg) == (module.SIGN_IN_NOT_ACCEPTED if answers else module.SIGN_IN_UNREACHABLE)
    finally:
        server.shutdown()
        server.server_close()


def test_a_failed_sign_in_with_nothing_there_does_not_blame_the_password():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    cfg = AuthConfig(jwt_secret="s" * 40, egeria_view_server="vs", egeria_platform_url=f"https://127.0.0.1:{port}")
    assert module.sign_in_failure_words(cfg) == module.SIGN_IN_UNREACHABLE
    assert "were not checked" in module.SIGN_IN_UNREACHABLE


def test_a_failed_sign_in_with_no_address_says_so():
    assert module.sign_in_failure_words(AuthConfig(jwt_secret="s" * 40)) == module.SIGN_IN_NO_ADDRESS
