#!/usr/bin/env python3
"""Run the Windows Python downloader against loopback only. No external downloads."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = shutil.which("powershell.exe") or shutil.which("pwsh")
DATA = b"verified test archive"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path == "/timeout":
            time.sleep(4)
            return
        if self.path == "/missing":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        if self.path == "/stall":
            self.wfile.write(DATA[:2])
            time.sleep(4)
        elif self.path == "/trickle":
            for byte in DATA:
                try:
                    self.wfile.write(bytes([byte]))
                except OSError:  # The client closed the timed-out stream.
                    break
                time.sleep(0.2)
        else:
            self.wfile.write(DATA if self.path == "/ok" else b"wrong content")


@unittest.skipUnless(SHELL, "requires Windows PowerShell or pwsh")
class Bootstrap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Python & ")
        self.addCleanup(tmp.cleanup)
        self.zip = Path(tmp.name) / "python.zip"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def download(self, *paths, offline=False, success=True):
        base = f"http://127.0.0.1:{self.server.server_port}"
        env = dict(os.environ, GW2_TEST_CACHE=str(self.zip), NO_PROXY="127.0.0.1",
                   GW2_TEST_URLS=",".join(base + path for path in paths),
                   GW2_TEST_HASH=hashlib.sha256(DATA).hexdigest(),
                   GW2_OFFLINE="1" if offline else "")
        result = subprocess.run(
            [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
             ". ./tools/bootstrap_python.ps1; "
             "Get-PythonZip $env:GW2_TEST_CACHE $env:GW2_TEST_HASH "
             "($env:GW2_TEST_URLS -split ',') -IdleSeconds 1 -TotalSeconds 2"],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=18, errors="replace",
        )
        self.assertEqual(result.returncode == 0, success, result.stdout)
        self.assertFalse(list(self.zip.parent.glob("*.part")))
        return result.stdout

    def test_fallback_and_cache(self):
        self.zip.write_bytes(b"broken cache")
        sources = ["/timeout", "/stall", "/trickle", "/missing", "/bad", "/ok"]
        log = self.download(*sources, "/unused")
        self.assertEqual(self.server.requests, sources)
        for reason in ("No response", "No data", "Download exceeded", "404", "checksum mismatch"):
            self.assertIn(reason, log)
        self.assertEqual(self.zip.read_bytes(), DATA)
        self.download("/unused")
        self.download("/unused", offline=True)
        self.assertEqual(self.server.requests, sources)

    def test_fail_closed(self):
        self.download("/bad", "/missing", success=False)
        self.assertFalse(self.zip.exists())
        self.download("/ok", offline=True, success=False)
        self.zip.write_bytes(b"bad cache")
        self.download("/ok", offline=True, success=False)
        self.assertEqual(self.server.requests, ["/bad", "/missing"])


if __name__ == "__main__":
    unittest.main()
