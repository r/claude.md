#!/usr/bin/env python3
"""otel-spooler — a tiny, dependency-free store-and-forward buffer for OTLP/HTTP.

Point Claude Code (or any OTLP/HTTP client) at this on localhost. It accepts the
export, writes the RAW bytes to a spool dir, and returns 200 immediately — so the
client need not wait for a temporarily unreachable backend
(host down, or laptop offline). A background thread replays spooled requests to the
real upstream (bearer token + TLS); on success it deletes them, on failure it keeps
them and retries. That's the "buffer while offline, bulk-upload on reconnect".

Content-agnostic: it never parses OTLP — it replays the exact bytes and content-type
to the same path, so it works for metrics, logs, and traces without knowing OTLP.

Stdlib only. Config via env (all optional except the upstream):

  SPOOL_LISTEN_HOST     default 127.0.0.1
  SPOOL_LISTEN_PORT     default 4318
  SPOOL_DIR             default ~/.claude/otel-spool
  SPOOL_UPSTREAM        e.g. https://otlp.example.com   (REQUIRED to forward)
  SPOOL_TOKEN           bearer token for the upstream (sent as "Authorization: Bearer <tok>")
  SPOOL_CA              path to CA bundle to verify the upstream's TLS cert (private CA)
  SPOOL_INSECURE        "1" to skip TLS verification (discouraged)
  SPOOL_FLUSH_INTERVAL  seconds between replay cycles (default 10)
  SPOOL_TIMEOUT         upstream request timeout seconds (default 10)
  SPOOL_MAX_BYTES       hard cap on spool size; oldest dropped past it (default 200_000_000)

If SPOOL_UPSTREAM is unset, it still accepts + spools (useful to prove capture),
but nothing drains — set it to forward. A SPOOL_UPSTREAM or SPOOL_TOKEN that no request
can carry does the same, and so does a token for plain http:// to a host that is not loopback:
one log line names the fault, and GET /status repeats it.
A loopback listener answers 403 to a request whose Host names another machine.
"""
import errno
import http.client
import ipaddress
import json
import os
import ssl
import stat
import struct
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = os.environ.get("SPOOL_LISTEN_HOST", "127.0.0.1")
PORT = int(os.environ.get("SPOOL_LISTEN_PORT", "4318"))
SPOOL_DIR = Path(os.environ.get("SPOOL_DIR", str(Path.home() / ".claude" / "otel-spool")))
UPSTREAM = os.environ.get("SPOOL_UPSTREAM", "").rstrip("/")
TOKEN = os.environ.get("SPOOL_TOKEN", "")
CA = os.environ.get("SPOOL_CA", "")
INSECURE = os.environ.get("SPOOL_INSECURE", "") == "1"
FLUSH_INTERVAL = float(os.environ.get("SPOOL_FLUSH_INTERVAL", "10"))
TIMEOUT = float(os.environ.get("SPOOL_TIMEOUT", "10"))
MAX_BYTES = int(os.environ.get("SPOOL_MAX_BYTES", str(200_000_000)))

DEAD_DIR = SPOOL_DIR / "dead"
PATHS = {"/v1/logs", "/v1/metrics", "/v1/traces"}
MAX_REQUEST = 32 * 1024 * 1024
_queue_lock = threading.Lock()
_received = {path: 0 for path in PATHS}
_forwarded = _received.copy()
_said = set()  # lines already logged, for a fault that would repeat every cycle
_fault = ""  # the setting that turned forwarding off, in words; "" when none did
_seq = 0
UNREACHABLE = "cannot reach the upstream"


def log(msg):
    sys.stderr.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} otel-spooler: {msg}\n")
    sys.stderr.flush()


def _next_seq():
    global _seq
    _seq += 1
    return _seq


def _ssl_ctx():
    if UPSTREAM.lower().startswith("https:"):
        ctx = ssl.create_default_context(cafile=CA or None)
        if INSECURE:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None


def enforce_cap():
    """Charge dead letters to the same cap. Evict those before pending exports."""
    sizes = {}
    for folder in (DEAD_DIR, SPOOL_DIR):
        for path in sorted(folder.glob("*.spool")):
            try:
                st = path.lstat()
            except FileNotFoundError:
                continue  # the flusher already sent it
            if stat.S_ISREG(st.st_mode):  # a folder or a FIFO is not a batch: never evict it
                sizes[path] = st.st_size
    total = sum(sizes.values())
    for victim, size in sizes.items():
        if total <= MAX_BYTES:
            break
        victim.unlink(missing_ok=True)
        total -= size
        log(f"spool over cap; evicted {victim.name}")


def write_spool(path, content_type, body, encoding=""):
    meta = json.dumps({"path": path, "content_type": content_type,
                       "content_encoding": encoding}).encode()
    if 4 + len(meta) + len(body) > MAX_BYTES:
        raise ValueError("request exceeds spool capacity")
    with _queue_lock:
        name = f"{time.time_ns():020d}-{_next_seq():06d}.spool"
        fd, tmp = tempfile.mkstemp(dir=SPOOL_DIR, prefix="batch-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(struct.pack(">I", len(meta)))
                f.write(meta)
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, SPOOL_DIR / name)
        finally:
            Path(tmp).unlink(missing_ok=True)
        enforce_cap()
        _received[path] += 1


def read_spool(f):
    # Only a regular file is a record. O_NONBLOCK: a FIFO with no writer must not hold the flusher.
    fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        fh = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with fh:
        (mlen,) = struct.unpack(">I", fh.read(4))
        if mlen > 8192:
            raise ValueError("oversized metadata")
        meta = json.loads(fh.read(mlen))
        body = fh.read(MAX_REQUEST + 1)
        if len(body) > MAX_REQUEST:
            raise ValueError("oversized batch")
    return meta, body


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # never forward authorization or request bodies to another URL


def forward(meta, body):
    url = UPSTREAM + meta["path"]
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", meta.get("content_type") or "application/x-protobuf")
    if meta.get("content_encoding"):
        req.add_header("Content-Encoding", meta["content_encoding"])
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    handlers = [NoRedirect, urllib.request.HTTPSHandler(context=_ssl_ctx())]
    if loopback(urllib.parse.urlsplit(UPSTREAM).hostname or ""):
        handlers.append(urllib.request.ProxyHandler({}))  # `http_proxy` would carry the token away
    client = urllib.request.build_opener(*handlers)
    # Any 2xx is delivered (some backends answer 204). Every other status arrives as an HTTPError.
    client.open(req, timeout=TIMEOUT).close()


def upstream_fault(code):
    """True when the status speaks of the upstream, not of this batch: keep the queue and wait.

    A redirect, credentials, a timeout, a rate limit or a server error is the same answer for
    every batch behind this one. So is 421: a proxy whose backend is away. Moving them all to
    dead/ would empty the queue for one bad minute. 404 and 405 are PATH_FAULT: one path waits.
    """
    return code < 400 or code >= 500 or code in (401, 403, 407, 408, 421, 429)


# The upstream does not serve this signal path (no metrics pipeline), or SPOOL_UPSTREAM is wrong.
# The path's batches stay and wait; the other paths still leave.
PATH_FAULT = (404, 405)


def plain(value):
    return isinstance(value, str) and value.isascii() and value.isprintable()


def loopback(host):
    try:
        return host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_upstream():
    """The fault in a URL or a token that must not be sent, in words. "" when there is none.

    The line names the setting and never its value: the value can be the token.
    """
    try:
        parts = urllib.parse.urlsplit(UPSTREAM)
        _ = parts.port  # a port that is no number, or past 65535, raises here
        fine = parts.scheme in ("http", "https") and parts.hostname and plain(UPSTREAM) and " " not in UPSTREAM
    except ValueError:  # a bracket with no end, for one
        fine = False
    if UPSTREAM and not fine:
        return "SPOOL_UPSTREAM must be an http:// or https:// URL: ASCII, no space, no line ending"
    if not plain(TOKEN):
        return "SPOOL_TOKEN must be printable ASCII with no line ending"
    if TOKEN and parts.scheme == "http" and not loopback(parts.hostname or ""):
        return "SPOOL_TOKEN would cross the network in plain http:// (the upstream is not loopback)"
    return ""


def forwarding():
    """For /status: on, or off and why."""
    return "on" if UPSTREAM else "off: " + (_fault or "SPOOL_UPSTREAM is not set")


def valid(meta):
    """A record this spooler wrote: a known path, and header values that are plain text."""
    return (isinstance(meta, dict) and isinstance(meta.get("path"), str) and meta["path"] in PATHS
            and plain(meta.get("content_type") or "") and plain(meta.get("content_encoding") or ""))


def log_once(msg):
    if msg not in _said:
        _said.add(msg)
        log(msg)


def flusher():
    if not UPSTREAM and not _fault:
        log("no SPOOL_UPSTREAM set — capturing only, not forwarding")
    while True:
        time.sleep(FLUSH_INTERVAL)
        if not UPSTREAM:
            continue
        files = sorted(SPOOL_DIR.glob("*.spool"))
        sent = 0
        held = set()  # paths the upstream refused this cycle
        for f in files:
            # First the record, which is ours to judge. Then the send, where every fault but a
            # 4xx about this one batch is the same for the batches behind it: keep the queue.
            try:
                meta, body = read_spool(f)
            except FileNotFoundError:
                continue  # sent or evicted since the listing
            except OSError:
                log_once(f"cannot read {f.name}; left in place")
                continue  # one file that cannot be opened must not hold the batches behind it
            except (ValueError, struct.error, RecursionError):
                meta = None  # RecursionError: metadata nested past what the parser takes
            reason = "invalid spool record"
            if valid(meta) and meta["path"] in held:
                continue
            if valid(meta):
                try:
                    forward(meta, body)
                    # Delivered: the next outage is news again. A line about one file stays said.
                    _said.difference_update([line for line in _said if line.startswith(UNREACHABLE)])
                    f.unlink(missing_ok=True)
                    _forwarded[meta["path"]] += 1
                    sent += 1
                    continue
                except urllib.error.HTTPError as e:
                    e.close()
                    if e.code in PATH_FAULT:
                        held.add(meta["path"])
                        log(f"upstream {e.code} on {meta['path']}, keeping its batches")
                        continue
                    if upstream_fault(e.code):
                        log(f"upstream {e.code}, keeping queue")
                        break
                    reason = f"upstream {e.code}"
                except (http.client.HTTPException, OSError) as e:
                    # Offline, TLS, a missing CA: try again next cycle. Said once for each kind in
                    # one outage, and by kind only: the text can hold the upstream's address.
                    # urllib wraps every network fault in URLError; the kind is the fault inside.
                    cause = getattr(e, "reason", None)
                    kind = type(cause if isinstance(cause, BaseException) else e).__name__
                    log_once(f"{UNREACHABLE} ({kind}); keeping queue")
                    break
                except ValueError as e:
                    # The client library refused the URL or a header. The text can hold the
                    # token, so only the kind is logged.
                    log_once(f"cannot send ({type(e).__name__}); check SPOOL_UPSTREAM and SPOOL_TOKEN")
                    break
            try:
                with _queue_lock:
                    DEAD_DIR.mkdir(mode=0o700, exist_ok=True)
                    f.rename(DEAD_DIR / f.name)
                    log(f"{reason} on {f.name} -> moved to dead/")
            except OSError:
                log("could not quarantine batch")
                break
        if sent:
            log(f"forwarded {sent} spooled request(s)")


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # seconds a connection may stay silent, from the accept on

    def foreign(self):
        """A loopback listener, and a Host that names another machine: a web page did DNS rebinding."""
        try:
            host = urllib.parse.urlsplit("//" + self.headers.get("Host", "")).hostname or ""
        except ValueError:
            host = ""
        return loopback(HOST) and not loopback(host)

    def do_POST(self):
        if self.foreign():
            return self.send_error(403)
        if self.path not in PATHS:
            return self.send_error(404)
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not sizes[0].isdigit() or len(sizes[0]) > 12 or "Transfer-Encoding" in self.headers:
            return self.send_error(400)
        length = int(sizes[0])
        if length > min(MAX_REQUEST, MAX_BYTES):
            return self.send_error(413)
        encoding = self.headers.get("Content-Encoding", "").lower()
        ctype = self.headers.get_content_type()
        if encoding not in ("", "gzip") or ctype not in ("application/json", "application/x-protobuf"):
            return self.send_error(415)
        body = self.rfile.read(length)
        if len(body) != length:
            return self.send_error(400)
        try:
            write_spool(self.path, ctype, body, encoding)
        except ValueError:
            return self.send_error(413)
        except OSError:
            log("spool write failed")
            return self.send_error(503)
        self.reply(ctype, b"{}" if ctype == "application/json" else b"")

    def reply(self, ctype, body):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.foreign():
            return self.send_error(403)
        if self.path == "/healthz":
            self.reply("text/plain", b"ok\n")
        elif self.path == "/status":
            self.reply("application/json", json.dumps({
                "received": _received, "forwarded": _forwarded,
                "pending": len(list(SPOOL_DIR.glob("*.spool"))),
                "dead": len(list(DEAD_DIR.glob("*.spool"))),
                "upstream_configured": bool(UPSTREAM),
                "forwarding": forwarding(),
            }).encode())
        else:
            self.send_error(404)

    def log_message(self, *a):
        pass  # quiet; we log our own lines


def prepare_spool():
    SPOOL_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if SPOOL_DIR.is_symlink() or DEAD_DIR.is_symlink() or SPOOL_DIR.stat().st_uid != os.getuid():
        sys.exit("spool directory must be private and owned by the running user")
    if SPOOL_DIR.stat().st_mode & 0o077:
        SPOOL_DIR.chmod(0o700)
    for tmp in SPOOL_DIR.glob("batch-*.tmp"):
        if time.time() - tmp.stat().st_mtime > 86400:
            tmp.unlink(missing_ok=True)


def main():
    global UPSTREAM, _fault
    os.umask(0o077)
    _fault = check_upstream()
    if _fault:
        # Capture wins over a hard stop. A service that exits here restarts for ever, takes no
        # batch, and the client drops each export. So: say why, forward nothing, keep every batch.
        UPSTREAM = ""
        log(f"{_fault}; forwarding is off, capture goes on")
    prepare_spool()
    threading.Thread(target=flusher, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"listening on {HOST}:{PORT}, spool={SPOOL_DIR}, forwarding={bool(UPSTREAM)}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
