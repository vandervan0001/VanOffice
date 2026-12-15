"""Lance le vrai point d'entrée face à un service étranger sur le même port."""

import os
from pathlib import Path
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest


@pytest.mark.parametrize("payload", [b"[]", b"null", b'{"app":"VanOffice","workspace":"other"}'])
def test_launcher_rejects_foreign_health_response(payload):
    class OtherService(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    root = Path(__file__).resolve().parents[1]
    with HTTPServer(("127.0.0.1", 0), OtherService) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            result = subprocess.run(
                [sys.executable, str(root / "launcher" / "start.py")],
                env=dict(os.environ, VANOFFICE_PORT=str(server.server_port)),
                capture_output=True, text=True, timeout=5,
            )
        finally:
            server.shutdown()
            thread.join()

    assert result.returncode == 1
    assert "VANOFFICE_PORT" in result.stderr
    assert "Traceback" not in result.stderr
