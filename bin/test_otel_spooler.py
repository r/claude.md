#!/usr/bin/env python3
"""Local, offline OTLP receiver and replay regression tests."""
import gzip
import importlib.util
import io
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("spool", str(HERE / "otel-spooler.py"))
spool = importlib.util.module_from_spec(spec)
with patch.dict(os.environ, {}, clear=True):
    spec.loader.exec_module(spool)


class TestSpool(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        spool.SPOOL_DIR = Path(tmp.name)
        spool.DEAD_DIR = spool.SPOOL_DIR / "dead"
        spool.MAX_BYTES = 10000
        spool.UPSTREAM = "https://example.invalid"
        spool.TOKEN = "fake"

    def test_private(self):
        spool.write_spool("/v1/logs", "application/json", b"{}")
        path = next(spool.SPOOL_DIR.glob("*.spool"))
        self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_rate_limit(self):
        spool.write_spool("/v1/traces", "application/x-protobuf", b"test")
        err = urllib.error.HTTPError("url", 429, "slow", {}, io.BytesIO())
        with patch.object(spool, "forward", side_effect=err), patch.object(
                spool.time, "sleep", side_effect=[None, InterruptedError()]):
            with self.assertRaises(InterruptedError):
                spool.flusher()
        self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 1)

    def test_dead_bound(self):
        spool.DEAD_DIR.mkdir()
        (spool.DEAD_DIR / "bad.spool").write_bytes(b"x" * 12000)
        spool.write_spool("/v1/logs", "application/json", b"{}")
        self.assertLessEqual(sum(x.stat().st_size for x in spool.SPOOL_DIR.rglob("*.spool")), spool.MAX_BYTES)
        self.assertTrue(list(spool.SPOOL_DIR.glob("*.spool")))

    def test_gzip(self):
        body = gzip.compress(b"{}")
        spool.write_spool("/v1/traces", "application/json", body, "gzip")
        path = next(spool.SPOOL_DIR.glob("*.spool"))
        meta, stored = spool.read_spool(path)
        self.assertEqual(stored, body)
        self.assertEqual(meta["content_encoding"], "gzip")

    def test_live_receiver(self):
        seen = []

        class Collector(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, self.headers, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        def server(handler):
            srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            self.addCleanup(srv.server_close)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.shutdown)
            return "http://127.0.0.1:%d" % srv.server_port

        spool.UPSTREAM = server(Collector)
        url = server(spool.Handler)
        for signal in ("logs", "metrics", "traces"):
            path = "/v1/" + signal
            body = gzip.compress(b'{"synthetic":"private text"}')
            req = urllib.request.Request(url + path, data=body, headers={
                "Content-Type": "application/json", "Content-Encoding": "gzip",
                "Authorization": "do not pass me"})
            with urllib.request.urlopen(req, timeout=3) as r:
                self.assertEqual(r.read(), b"{}")
            with patch.object(spool.time, "sleep", side_effect=[None, InterruptedError()]):
                with self.assertRaises(InterruptedError):
                    spool.flusher()
            route, headers, data = seen[-1]
            self.assertEqual((route, data), (path, body))
            self.assertEqual(headers["Authorization"], "Bearer fake")
            self.assertEqual(headers["Content-Encoding"], "gzip")
        with urllib.request.urlopen(url + "/status", timeout=3) as r:
            status = json.load(r)
        self.assertEqual(status["pending"], 0)
        self.assertTrue(all(status["forwarded"].values()))
        self.assertNotIn("private text", str(status))
        for path, size, code in [("/v1/other", "1", 404), ("/v1/logs", "-1", 400),
                                 ("/v1/logs", "20000", 413)]:
            req = urllib.request.Request(url + path, data=b"x", headers={"Content-Length": size})
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(err.exception.code, code)
            err.exception.close()

    def test_bootstrap(self):
        for path in [HERE / "claude-bootstrap", HERE.parent / "otel.env.example",
                     HERE.parent / "mirror/overlay/otel.env.example"]:
            if path.is_file():
                text = path.read_text()
                for line in ["CLAUDE_CODE_ENABLE_TELEMETRY=1", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1",
                             "OTEL_TRACES_EXPORTER=otlp", "OTEL_LOGS_EXPORTER=otlp", "OTEL_METRICS_EXPORTER=otlp"]:
                    self.assertIn("export " + line, text.splitlines())
                self.assertNotIn("export OTEL_LOG_USER_PROMPTS=1", text.splitlines())


if __name__ == "__main__":
    unittest.main()
