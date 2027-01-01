#!/usr/bin/env python3
"""Local, offline OTLP receiver and replay regression tests."""
import gzip
import http.client
import importlib.util
import io
import json
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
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
        spool.CA, spool.INSECURE = "", False
        spool._said.clear()
        spool._received.update(dict.fromkeys(spool._received, 0))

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

    def answering(self, code, seen, location=None):
        """A real upstream that gives one status to every request, and notes what reached it."""
        class Upstream(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(code)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_GET = do_POST

            def log_message(self, *args):
                pass

        return self.serve(Upstream)

    def counts(self):
        return len(list(spool.SPOOL_DIR.glob("*.spool"))), len(list(spool.DEAD_DIR.glob("*.spool")))

    def start(self, **settings):
        """The real script, as the service runs it: (process, base URL). No flush cycle in a test's life."""
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = dict({"PATH": os.environ["PATH"], "HOME": tmp.name, "SPOOL_DIR": tmp.name + "/spool",
                    "SPOOL_LISTEN_PORT": str(port), "SPOOL_FLUSH_INTERVAL": "3600"}, **settings)
        proc = subprocess.Popen([sys.executable, str(HERE / "otel-spooler.py")], env=env,
                                stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.stderr.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        deadline = time.monotonic() + 15
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)
        return proc, "http://127.0.0.1:%d" % port

    def stop(self, proc):
        proc.terminate()
        return proc.communicate(timeout=10)[1]

    def test_bad_setting_turns_forwarding_off_not_capture(self):
        """A bad URL or token must not stop the receiver. It says why once and keeps every batch."""
        for settings, name in (
                ({"SPOOL_UPSTREAM": "otlp.example.com", "SPOOL_TOKEN": "s3cr3t-value"}, "SPOOL_UPSTREAM"),
                ({"SPOOL_UPSTREAM": "http://127.0.0.1:9", "SPOOL_TOKEN": "s3cr3t-value\r"}, "SPOOL_TOKEN")):
            proc, url = self.start(**settings)
            self.assertIsNone(proc.poll(), "the receiver stopped on a bad " + name)
            req = urllib.request.Request(url + "/v1/logs", data=b"{}", headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=3) as r:
                self.assertEqual(r.status, 200)
            with urllib.request.urlopen(url + "/status", timeout=3) as r:
                status = json.load(r)
            err = self.stop(proc)
            self.assertEqual(status["pending"], 1)
            self.assertTrue(status["forwarding"].startswith("off: " + name), status)
            self.assertEqual(len([x for x in err.splitlines() if name in x]), 1, err)
            self.assertNotIn("s3cr3t", err + json.dumps(status))

    def test_status_says_forwarding(self):
        spool.UPSTREAM = ""
        url = self.serve(spool.Handler)
        with urllib.request.urlopen(url + "/status", timeout=3) as r:
            self.assertEqual(json.load(r)["forwarding"], "off: SPOOL_UPSTREAM is not set")
        spool.UPSTREAM = "https://example.invalid"
        with urllib.request.urlopen(url + "/status", timeout=3) as r:
            self.assertEqual(json.load(r)["forwarding"], "on")

    def test_token_over_plain_http_turns_forwarding_off(self):
        """A token for a host that is not loopback, over http://: a named fault. Every batch is kept."""
        for url, token, refused in (
                ("http://collector.lan:4318", "fake", True), ("HTTP://192.0.2.1", "fake", True),
                ("http://collector.lan:4318", "", False), ("https://collector.lan", "fake", False),
                ("http://127.0.0.1:4318", "fake", False), ("http://localhost:4318", "fake", False),
                ("http://[::1]:4318", "fake", False), ("", "fake", False)):
            spool.UPSTREAM, spool.TOKEN = url, token
            self.assertEqual("plain http://" in spool.check_upstream(), refused, url)
            self.assertNotIn("fake", spool.check_upstream())
        proc, url = self.start(SPOOL_UPSTREAM="http://192.0.2.1:9", SPOOL_TOKEN="s3cr3t-value")
        req = urllib.request.Request(url + "/v1/logs", data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            self.assertEqual(r.status, 200)
        with urllib.request.urlopen(url + "/status", timeout=3) as r:
            status = json.load(r)
        err = self.stop(proc)
        self.assertTrue(status["forwarding"].startswith("off: SPOOL_TOKEN"), status)
        self.assertEqual(status["pending"], 1)
        self.assertEqual(len([x for x in err.splitlines() if "plain http://" in x]), 1, err)
        self.assertNotIn("s3cr3t", err + json.dumps(status))

    def test_a_request_that_names_another_host_is_refused(self):
        """A web page that points its own name at 127.0.0.1 sends that name as Host. It gets 403."""
        proc, url = self.start()
        port = int(url.rsplit(":", 1)[1])

        def ask(host, method="POST", path="/v1/logs"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.putrequest(method, path, skip_host=True)
            if host is not None:
                conn.putheader("Host", host)
            if method == "POST":
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", "2")
            conn.endheaders(b"{}" if method == "POST" else None)
            code = conn.getresponse().status
            conn.close()
            return code

        for host in ("evil.example:%d" % port, "evil.example", "192.0.2.5:%d" % port, None, "[::1",
                     "127.0.0.1.evil.example", "localhost.evil.example:%d" % port, "127.0.0.1@evil.example"):
            self.assertEqual(ask(host), 403, host)
            self.assertEqual(ask(host, "GET", "/status"), 403, host)
        for host in ("127.0.0.1:%d" % port, "localhost:%d" % port, "LOCALHOST", "[::1]:%d" % port, "127.0.0.2"):
            self.assertEqual(ask(host), 200, host)
        with urllib.request.urlopen(url + "/status", timeout=3) as r:
            self.assertEqual(json.load(r)["pending"], 5, "only the five local requests are kept")
        self.stop(proc)
        # A listener that the owner opened to a network takes any name: the check is for loopback.
        handler = spool.Handler.__new__(spool.Handler)
        handler.headers = {"Host": "collector.lan:4318"}
        self.assertTrue(handler.foreign())
        with patch.object(spool, "HOST", "0.0.0.0"):
            self.assertFalse(handler.foreign())

    def test_capital_scheme_gets_tls_settings(self):
        """HTTPS:// is https: SPOOL_CA and SPOOL_INSECURE must still apply."""
        spool.UPSTREAM, spool.INSECURE = "HTTPS://otlp.example.com", True
        ctx = spool._ssl_ctx()
        self.assertIsNotNone(ctx, "no TLS settings for HTTPS://")
        self.assertEqual(ctx.verify_mode, ssl.CERT_NONE)

    def test_malformed_url_is_a_named_fault(self):
        """A URL the parser refuses is one line about SPOOL_UPSTREAM, not a traceback."""
        for bad in ("https://[::1", "http://127.0.0.1:443443"):
            spool.UPSTREAM = bad
            self.assertIn("SPOOL_UPSTREAM", spool.check_upstream() or "", bad)

    def test_redirect_never_carries_the_token(self):
        """A redirect is not followed: the other host sees no request and no token, and the batch stays."""
        spool.write_spool("/v1/logs", "application/json", b"{}")
        for code in (301, 302, 303, 307, 308):
            other, first = [], []
            elsewhere = self.answering(200, other).replace("127.0.0.1", "localhost")
            spool.UPSTREAM = self.answering(code, first, location=elsewhere + "/elsewhere")
            self.flush_once()
            self.assertEqual(other, [], code)
            self.assertEqual(first, [("POST", "/v1/logs", "Bearer fake")], code)
            self.assertEqual(self.counts(), (1, 0), code)

    def test_status_from_a_real_upstream(self):
        """The real forward() and a real reply: a status about the upstream keeps both batches."""
        for body in (b"one", b"two"):
            spool.write_spool("/v1/logs", "application/x-protobuf", body)
        for code in (401, 404, 405, 407, 421, 500):
            seen = []
            spool.UPSTREAM = self.answering(code, seen)
            self.flush_once()
            self.assertEqual((len(seen), self.counts()), (1, (2, 0)), code)
        seen = []
        spool.UPSTREAM = self.answering(400, seen)
        self.flush_once()
        self.assertEqual((len(seen), self.counts()), (2, (0, 2)))

    def test_second_outage_is_said_again(self):
        """The log names the real cause, once for each outage. A file it cannot read is said once for good."""
        target = spool.SPOOL_DIR / "elsewhere"
        target.write_bytes(b"x")
        (spool.SPOOL_DIR / ("0" * 20 + "-000000.spool")).symlink_to(target)  # read_spool refuses a link
        refused = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        spool.write_spool("/v1/logs", "application/json", b"{}")
        with patch.object(spool, "log") as log:
            with patch.object(spool, "forward", side_effect=refused):
                self.flush_once()
                self.flush_once()
            with patch.object(spool, "forward"):
                self.flush_once()
            spool.write_spool("/v1/logs", "application/json", b"{}")
            with patch.object(spool, "forward", side_effect=refused):
                self.flush_once()
                self.flush_once()
        down = "cannot reach the upstream (ConnectionRefusedError); keeping queue"
        self.assertEqual([call.args[0] for call in log.call_args_list],
                         ["cannot read %s-000000.spool; left in place" % ("0" * 20), down,
                          "forwarded 1 spooled request(s)", down])

    def test_folder_in_spool_costs_nothing(self):
        """A folder named like a batch is left and named once. No descriptor stays open for it."""
        (spool.SPOOL_DIR / "0001.spool").mkdir()
        spool.write_spool("/v1/logs", "application/json", b"good")
        with patch.object(spool, "forward") as forward, patch.object(spool, "log") as log:
            self.flush_once()
            before = len(os.listdir("/dev/fd"))
            for _ in range(5):
                self.flush_once()
            self.assertEqual(len(os.listdir("/dev/fd")), before)
        self.assertEqual([call.args[1] for call in forward.call_args_list], [b"good"])
        self.assertTrue((spool.SPOOL_DIR / "0001.spool").is_dir())
        self.assertEqual([call.args[0] for call in log.call_args_list],
                         ["cannot read 0001.spool; left in place", "forwarded 1 spooled request(s)"])

    def test_folder_in_spool_does_not_break_the_cap(self):
        """The cap never counts or evicts what is not a file. Each export is still taken, and the cap holds."""
        (spool.SPOOL_DIR / "0001.spool").mkdir()
        spool.MAX_BYTES = 3000
        for _ in range(6):
            spool.write_spool("/v1/logs", "application/json", b"x" * 1000)
        held = sum(x.stat().st_size for x in spool.SPOOL_DIR.glob("*.spool") if x.is_file())
        self.assertLessEqual(held, spool.MAX_BYTES)
        self.assertTrue((spool.SPOOL_DIR / "0001.spool").is_dir())
        self.assertEqual(spool._received["/v1/logs"], 6)

    def test_fifo_in_spool_does_not_block(self):
        """A FIFO named like a batch has no writer. The flusher must not wait for one."""
        fifo = spool.SPOOL_DIR / "0001.spool"
        os.mkfifo(fifo)
        spool.write_spool("/v1/logs", "application/json", b"good")
        with patch.object(spool, "forward") as forward, patch.object(spool, "log") as log:
            cycle = threading.Thread(target=self.flush_once, daemon=True)
            cycle.start()
            cycle.join(5)
            blocked = cycle.is_alive()
            if blocked:  # let the thread go, so the patches above can end
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
                cycle.join(5)
        self.assertFalse(blocked, "the flusher waits on a FIFO")
        self.assertEqual([call.args[1] for call in forward.call_args_list], [b"good"])
        self.assertTrue(fifo.exists())
        self.assertIn("cannot read 0001.spool; left in place", [call.args[0] for call in log.call_args_list])

    def test_deep_json_record_goes_alone(self):
        """Metadata that nests past the parser's depth is one bad record. The flusher goes on."""
        # Python 3.13 and later parse deeper than the 8,192-byte cap holds: there this is plain bad JSON.
        head = b"[" * 8000
        (spool.SPOOL_DIR / "0001.spool").write_bytes(len(head).to_bytes(4, "big") + head + b"body")
        spool.write_spool("/v1/logs", "application/json", b"good")
        with patch.object(spool, "forward") as forward:
            self.flush_once()
        self.assertEqual([call.args[1] for call in forward.call_args_list], [b"good"])
        self.assertEqual(self.counts(), (0, 1))

    def test_idle_connection_is_closed(self):
        """A connection that sends nothing must not hold a thread and a descriptor for good."""
        self.assertIsNotNone(spool.Handler.timeout, "the receiver has no idle limit")
        self.assertLessEqual(spool.Handler.timeout, 30)

        class Quick(spool.Handler):
            timeout = 0.3

        url = self.serve(Quick)
        idle = socket.create_connection(("127.0.0.1", int(url.rsplit(":", 1)[1])))
        self.addCleanup(idle.close)
        idle.settimeout(5)
        self.assertEqual(idle.recv(1), b"")  # the server closed it; this side's own limit is 5 s

    def test_upstream_fault_keeps_queue(self):
        """A status that speaks of the upstream moves nothing: one bad minute must not empty the queue."""
        for body in (b"one", b"two"):
            spool.write_spool("/v1/logs", "application/x-protobuf", body)
        for code in (301, 302, 401, 403, 404, 405, 407, 408, 421, 429, 500, 501, 503):
            err = urllib.error.HTTPError("url", code, "upstream", {}, io.BytesIO())
            with patch.object(spool, "forward", side_effect=err) as forward:
                self.flush_once()
            self.assertEqual(forward.call_count, 1, code)
            self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 2, code)
            self.assertEqual(list(spool.DEAD_DIR.glob("*.spool")), [], code)

    def test_one_unserved_path_does_not_hold_the_others(self):
        """404 or 405 speaks of one signal path (a collector with no metrics pipeline): its batches
        wait, untried after the first, and the other paths still leave."""
        for code in (404, 405):
            for path in ("/v1/metrics", "/v1/metrics", "/v1/traces", "/v1/logs"):
                spool.write_spool(path, "application/x-protobuf", b"x")
            tried = []

            def fake(meta, body, code=code, tried=tried):
                tried.append(meta["path"])
                if meta["path"] == "/v1/metrics":
                    raise urllib.error.HTTPError("url", code, "no such path", {}, io.BytesIO())

            with patch.object(spool, "forward", side_effect=fake):
                self.flush_once()
            self.assertEqual(tried, ["/v1/metrics", "/v1/traces", "/v1/logs"], code)
            left = sorted(spool.SPOOL_DIR.glob("*.spool"))
            self.assertEqual([spool.read_spool(f)[0]["path"] for f in left], ["/v1/metrics"] * 2, code)
            self.assertEqual(list(spool.DEAD_DIR.glob("*.spool")), [], code)
            for f in left:
                f.unlink()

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
        refusal = ValueError("Invalid header value b'Bearer s3cr3t-value'")  # the text holds the token
        with patch.object(spool, "forward", side_effect=refusal) as forward, patch.object(spool, "log") as log:
            self.flush_once()
            self.flush_once()
        self.assertEqual(forward.call_count, 2)
        self.assertEqual(len(list(spool.SPOOL_DIR.glob("*.spool"))), 2)
        self.assertEqual(list(spool.DEAD_DIR.glob("*.spool")), [])
        self.assertEqual([call.args[0] for call in log.call_args_list],
                         ["cannot send (ValueError); check SPOOL_UPSTREAM and SPOOL_TOKEN"])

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
        record("0006.spool", {"path": "/v1/logs", "content_type": "application/json",
                              "content_encoding": "gzip\r\nX-Extra: 1"})
        spool.write_spool("/v1/logs", "application/json", b"good")
        with patch.object(spool, "forward") as forward:
            self.flush_once()
        self.assertEqual([call.args[1] for call in forward.call_args_list], [b"good"])
        self.assertEqual(list(spool.SPOOL_DIR.glob("*.spool")), [])
        self.assertEqual(len(list(spool.DEAD_DIR.glob("*.spool"))), 6)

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
        """A host with no scheme, or a token with a line ending, is a fault with a name."""
        for bad in ("otlp.example.com", "ftp://example.com", "https://", "http://:4318", "https://user@",
                    "https://otlp.example.com\r", "https://otlp.example.com/a b"):
            spool.UPSTREAM = bad
            self.assertIn("SPOOL_UPSTREAM", spool.check_upstream(), bad)
        for good in ("", "http://127.0.0.1:4318", "https://otlp.example.com"):
            spool.UPSTREAM = good
            self.assertEqual(spool.check_upstream(), "", good)
        for bad in ("fake\r", "fake\n", "f\u00e4ke"):
            spool.TOKEN = bad
            self.assertIn("SPOOL_TOKEN", spool.check_upstream())
            self.assertNotIn(bad.strip(), spool.check_upstream())
        spool.TOKEN = ""
        self.assertEqual(spool.check_upstream(), "")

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
                self.assertNotIn("/tmp/otel-spooler", text, "the service log is in a folder any user can write")

    def test_bootstrap_sees_forwarding_off(self):
        """The bootstrap's last step must not report a healthy path when the receiver forwards nothing."""
        if not (HERE / "claude-bootstrap").is_file():
            self.skipTest("no bootstrap in this tree")
        found = re.search(r"sed -n '(s/[^']*forwarding[^']*)'", (HERE / "claude-bootstrap").read_text())
        self.assertIsNotNone(found, "the bootstrap does not read /status")
        spool.UPSTREAM = ""
        with patch.object(spool, "_fault", "SPOOL_TOKEN would cross the network"), \
                urllib.request.urlopen(self.serve(spool.Handler) + "/status", timeout=3) as r:
            seen = subprocess.run(["sed", "-n", found.group(1)], input=r.read(), capture_output=True).stdout
        self.assertEqual(seen.strip(), b"SPOOL_TOKEN would cross the network")

    def test_a_proxy_never_gets_the_token_of_a_loopback_upstream(self):
        """`http_proxy` in the environment must not carry a loopback batch, and its token, elsewhere."""
        got = {"proxy": [], "upstream": []}

        def recorder(name):
            class Recorder(BaseHTTPRequestHandler):
                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    got[name].append(self.headers.get("Authorization"))
                    self.send_response(200)
                    self.end_headers()

                def log_message(self, *args):
                    pass
            return Recorder

        spool.UPSTREAM = self.serve(recorder("upstream"))
        spool.write_spool("/v1/logs", "application/json", b"{}")
        with patch.dict(os.environ, {"http_proxy": self.serve(recorder("proxy")), "no_proxy": ""}):
            self.flush_once()
        self.assertEqual(got, {"proxy": [], "upstream": ["Bearer fake"]})

    def test_bootstrap_goes_on_when_the_receiver_is_down(self):
        """The bootstrap runs under `set -euo pipefail`: a refused connection must not end it."""
        if not (HERE / "claude-bootstrap").is_file():
            self.skipTest("no bootstrap in this tree")
        line = next(ln for ln in (HERE / "claude-bootstrap").read_text().splitlines() if ln.lstrip().startswith("FWD="))
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
        done = subprocess.run(["bash", "-c", "set -euo pipefail\n%s\necho reached" % line.replace("4318", str(port))],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "reached", done.stderr)


if __name__ == "__main__":
    unittest.main()
