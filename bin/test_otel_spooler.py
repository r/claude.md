#!/usr/bin/env python3
"""Local, offline OTLP receiver and replay regression tests."""
import gzip
import http.client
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

    def flush_once(self):
        with patch.object(spool.time, "sleep", side_effect=[None, InterruptedError()]):
            with self.assertRaises(InterruptedError):
                spool.flusher()

    def serve(self, handler):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return "http://127.0.0.1:%d" % srv.server_port

    def test_upstream_fault_keeps_queue(self):
        """A status that speaks of the upstream moves nothing: one bad minute must not empty the queue."""
        for body in (b"one", b"two"):
            spool.write_spool("/v1/logs", "application/x-protobuf", body)
        for code in (301, 401, 403, 408, 500, 501):
            err = urllib.error.HTTPError("url", code, "upstream", {}, io.BytesIO())
            with patch.object(spool, "forward", side_effect=err) as forward:
                self.flush_once()
            self.assertEqual(forward.call_count, 1, code)
            self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 2, code)
            self.assertEqual(list(spool.DEAD_DIR.glob("*.spool")), [], code)

    def test_rejected_batch_goes_alone(self):
        """A batch the upstream calls malformed is quarantined, and the one behind it still leaves."""
        for body in (b"bad", b"good"):
            spool.write_spool("/v1/logs", "application/x-protobuf", body)

        def fake(meta, body):
            if body == b"bad":
                raise urllib.error.HTTPError("url", 400, "malformed", {}, io.BytesIO())

        with patch.object(spool, "forward", side_effect=fake) as forward:
            self.flush_once()
        self.assertEqual(forward.call_count, 2)
        self.assertEqual(list(spool.SPOOL_DIR.glob("*.spool")), [])
        self.assertEqual(len(list(spool.DEAD_DIR.glob("*.spool"))), 1)

    def test_setting_fault_keeps_queue(self):
        """The client library refusing a token or a URL is the same for every batch: nothing moves."""
        for body in (b"one", b"two"):
            spool.write_spool("/v1/logs", "application/x-protobuf", body)
        with patch.object(spool, "forward", side_effect=ValueError("Invalid header value")) as forward:
            self.flush_once()
        self.assertEqual(forward.call_count, 1)
        self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 2)
        self.assertEqual(list(spool.DEAD_DIR.glob("*.spool")), [])

    def test_unreachable_upstream_says_so_once(self):
        """A queue that stays must give its reason, and not on every cycle."""
        spool.write_spool("/v1/logs", "application/json", b"{}")
        spool._said.clear()
        with patch.object(spool, "forward", side_effect=http.client.InvalidURL("https://user:pw@x")), \
                patch.object(spool, "log") as log:
            self.flush_once()
            self.flush_once()
        self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 1)
        self.assertEqual([call.args[0] for call in log.call_args_list],
                         ["cannot reach the upstream (InvalidURL); keeping queue"])

    def test_foreign_record_goes_alone(self):
        """A file this spooler did not write is quarantined before anything is sent for it."""
        def record(name, meta, raw=None):
            head = json.dumps(meta).encode() if raw is None else raw
            (spool.SPOOL_DIR / name).write_bytes(len(head).to_bytes(4, "big") + head + b"body")

        record("0001.spool", None, raw=b"not json")
        record("0002.spool", {"path": "/v1/other", "content_type": "application/json"})
        record("0003.spool", {"path": "/v1/logs", "content_type": "text/plain\r\nX-Extra: 1"})
        record("0004.spool", {"path": ["/v1/logs"]})
        (spool.SPOOL_DIR / "0005.spool").write_bytes(b"x")
        spool.write_spool("/v1/logs", "application/json", b"good")
        with patch.object(spool, "forward") as forward:
            self.flush_once()
        self.assertEqual([call.args[1] for call in forward.call_args_list], [b"good"])
        self.assertEqual(list(spool.SPOOL_DIR.glob("*.spool")), [])
        self.assertEqual(len(list(spool.DEAD_DIR.glob("*.spool"))), 5)

    def test_any_2xx_is_delivered(self):
        """Some backends answer an OTLP write with 204. The batch is sent once, not every cycle."""
        seen = []

        class NoContent(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        spool.UPSTREAM = self.serve(NoContent)
        spool.write_spool("/v1/metrics", "application/x-protobuf", b"once")
        self.flush_once()
        self.flush_once()
        self.assertEqual(seen, [b"once"])
        self.assertEqual(list(spool.SPOOL_DIR.glob("*.spool")), [])

    def test_unreadable_batch_does_not_block(self):
        """One file that cannot be opened stays where it is; the batches behind it still leave."""
        target = spool.SPOOL_DIR / "elsewhere"
        target.write_bytes(b"x")
        first = spool.SPOOL_DIR / ("0" * 20 + "-000000.spool")
        first.symlink_to(target)  # read_spool refuses a link
        spool.write_spool("/v1/traces", "application/x-protobuf", b"behind")
        with patch.object(spool, "forward") as forward:
            self.flush_once()
        self.assertEqual(forward.call_count, 1)
        self.assertEqual(list(spool.SPOOL_DIR.glob("*.spool")), [first])
        self.assertTrue(first.is_symlink())

    def test_upstream_must_be_a_url(self):
        """A host with no scheme, or a token with a line ending, stops the start."""
        for bad in ("otlp.example.com", "ftp://example.com", "https://",
                    "https://otlp.example.com\r", "https://otlp.example.com/a b"):
            spool.UPSTREAM = bad
            with self.assertRaises(SystemExit):
                spool.check_upstream()
        for good in ("", "http://127.0.0.1:4318", "https://otlp.example.com"):
            spool.UPSTREAM = good
            spool.check_upstream()
        for bad in ("fake\r", "fake\n", "f\u00e4ke"):
            spool.TOKEN = bad
            with self.assertRaises(SystemExit) as stop:
                spool.check_upstream()
            self.assertNotIn(bad.strip(), str(stop.exception.code))
        spool.TOKEN = ""
        spool.check_upstream()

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

        spool.UPSTREAM = self.serve(Collector)
        url = self.serve(spool.Handler)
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
