#!/usr/bin/env python3
"""
CS/CE 4390 HTTP project -- Part 1: HTTP/1.0 file server built on raw TCP sockets.

Usage:
    python server.py <port> [--rate-limit N]

Only the `socket` and `threading` modules are used for networking; all HTTP
parsing and formatting is done by hand in this file.

Bonus features:
  * Visitor tracking with cookies (Set-Cookie: visitor_id=...), persisted to
    visitors.json on shutdown and loaded on startup.
  * Per-IP rate limiting (default 100 requests / 60 s) -> 429 Too Many Requests.
"""

import json
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections import deque

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(BASE_DIR, "server_files"))
VISITORS_FILE = os.path.join(BASE_DIR, "visitors.json")

SERVER_NAME = "UTD-CS4390-PyHTTP/1.0"
SUPPORTED_METHODS = ("GET", "HEAD", "POST", "PUT", "DELETE")
PRIVATE_DIR = "private"
PRIVATE_ROOT = os.path.join(ROOT, PRIVATE_DIR)
IS_WINDOWS = os.name == "nt"

MAX_HEADER_BYTES = 64 * 1024     # refuse absurdly large header sections
SOCKET_TIMEOUT = 30              # seconds a client may stay idle
CHUNK = 64 * 1024                # file streaming chunk size
TEMP_PREFIX = ".~upload-"        # temp files used for atomic writes

RATE_LIMIT = 100                 # requests per window per client IP
RATE_WINDOW = 60.0               # seconds

REASONS = {
    200: "OK",
    201: "Created",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    429: "Too Many Requests",
    500: "Internal Server Error",
    501: "Not Implemented",
}

CONTENT_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".txt": "text/plain",
    ".css": "text/css",
    ".js": "application/javascript",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".json": "application/json",
    ".pdf": "application/pdf",
}


def is_within(path, folder):
    """True if `path` is `folder` itself or anything inside it."""
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    return path == folder or path.startswith(folder + os.sep)


def content_type_for(path):
    ext = os.path.splitext(path)[1].lower()
    return CONTENT_TYPES.get(ext, "application/octet-stream")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

class HTTPError(Exception):
    """Raised anywhere in request handling to produce an error reply."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def http_date(ts=None):
    """RFC 1123 date, e.g. 'Sat, 03 Oct 2026 18:30:00 GMT'."""
    return time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(ts))


def percent_decode(s):
    """Decode %XX escapes in a URL path (hand-written; no urllib)."""
    out = bytearray()
    i = 0
    raw = s.encode("latin-1", errors="replace")
    while i < len(raw):
        c = raw[i]
        if c == 0x25 and i + 2 < len(raw):  # '%' followed by two characters
            try:
                out.append(int(raw[i + 1:i + 3].decode("ascii"), 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(c)
        i += 1
    return out.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------
# File locking: one lock per file path so two threads never write the same
# file at the same time. Writes also go through a temp file + os.replace so
# readers never see a half-written file.
# --------------------------------------------------------------------------

_locks = {}
_locks_guard = threading.Lock()


def lock_for(path):
    # normcase so that /A.txt and /a.txt share a lock on Windows, where they
    # are the same file.
    path = os.path.normcase(path)
    with _locks_guard:
        lk = _locks.get(path)
        if lk is None:
            lk = threading.Lock()
            _locks[path] = lk
        return lk


def replace_with_retry(src, dst, attempts=20, delay=0.05):
    """os.replace(), retried briefly on Windows.

    Windows refuses to replace or delete a file while another thread has it
    open (for example, a GET that is still streaming it). The reader usually
    finishes quickly, so wait a moment and try again.
    """
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not IS_WINDOWS or i == attempts - 1:
                raise
            time.sleep(delay)


def remove_with_retry(path, attempts=20, delay=0.05):
    """os.remove(), retried briefly on Windows (see replace_with_retry)."""
    for i in range(attempts):
        try:
            os.remove(path)
            return
        except PermissionError:
            if not IS_WINDOWS or i == attempts - 1:
                raise
            time.sleep(delay)


def atomic_write(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, TEMP_PREFIX + uuid.uuid4().hex)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        replace_with_retry(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# --------------------------------------------------------------------------
# Bonus: visitor tracking with cookies
# --------------------------------------------------------------------------

class VisitorTracker:
    def __init__(self, filename):
        self.filename = filename
        self.lock = threading.Lock()
        self.visitors = {}
        self.load()

    def load(self):
        try:
            with open(self.filename, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.visitors = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print(f"Warning: could not load {self.filename}: {e}")

    def save(self):
        with self.lock:
            snapshot = dict(self.visitors)
        try:
            with open(self.filename, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2)
            return len(snapshot)
        except OSError as e:
            print(f"Warning: could not save {self.filename}: {e}")
            return 0

    def visit(self, cookie_header, ip):
        """Record a visit. Returns (visitor_id, visit_count, is_new)."""
        vid = None
        for part in (cookie_header or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "visitor_id" and value:
                vid = value.strip()
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            is_new = vid is None or vid not in self.visitors
            if is_new:
                vid = uuid.uuid4().hex
                self.visitors[vid] = {"first_visit": now, "visits": 0}
            rec = self.visitors[vid]
            rec["visits"] += 1
            rec["last_visit"] = now
            rec["last_ip"] = ip
            return vid, rec["visits"], is_new


# --------------------------------------------------------------------------
# Bonus: per-IP rate limiting (sliding window)
# --------------------------------------------------------------------------

class RateLimiter:
    def __init__(self, limit, window):
        self.limit = limit
        self.window = window
        self.hits = {}
        self.lock = threading.Lock()

    def allow(self, ip):
        if self.limit <= 0:
            return True
        now = time.monotonic()
        with self.lock:
            q = self.hits.setdefault(ip, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


# --------------------------------------------------------------------------
# The server
# --------------------------------------------------------------------------

class HTTPServer:
    def __init__(self, port, rate_limit=RATE_LIMIT):
        self.port = port
        self.visitors = VisitorTracker(VISITORS_FILE)
        self.limiter = RateLimiter(rate_limit, RATE_WINDOW)
        self.log_lock = threading.Lock()

    # ---------------- main thread: accept only ----------------

    def serve_forever(self):
        os.makedirs(os.path.join(ROOT, PRIVATE_DIR), exist_ok=True)
        lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if IS_WINDOWS:
            # On Windows SO_REUSEADDR would let a second server silently share
            # the port; this option makes the second bind fail instead.
            lsock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lsock.bind(("", self.port))
        lsock.listen(64)
        lsock.settimeout(1.0)  # wake up regularly so Ctrl+C is handled promptly
        # Ctrl+C (SIGINT) and `kill` (SIGTERM) both shut down cleanly and save
        # visitors.json, even when started as a background job.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        print(f"Listening on port {self.port}", flush=True)
        try:
            while True:
                try:
                    conn, addr = lsock.accept()
                except socket.timeout:
                    continue
                t = threading.Thread(target=self.handle_connection,
                                     args=(conn, addr), daemon=True)
                t.start()
        except KeyboardInterrupt:
            print("\nShutting down...")
        finally:
            lsock.close()
            n = self.visitors.save()
            print(f"Saved {n} visitor record(s) to {os.path.basename(VISITORS_FILE)}")

    # ---------------- worker thread: one connection ----------------

    def handle_connection(self, conn, addr):
        conn.settimeout(SOCKET_TIMEOUT)
        ip = addr[0]
        method, raw_path = "-", "-"
        status, sent = 500, 0
        extra = None
        try:
            try:
                head, rest = self.read_head(conn)
                if not head and not rest:
                    return  # client connected and closed without sending anything
                raw_path = head.split("\r\n", 1)[0][:100]  # for the log if parsing fails
                method, raw_path, version, headers = self.parse_head(head)

                if not self.limiter.allow(ip):
                    raise HTTPError(429, f"429 Too Many Requests: limit is "
                                         f"{self.limiter.limit} requests per "
                                         f"{int(self.limiter.window)} seconds")

                if method not in SUPPORTED_METHODS:
                    raise HTTPError(501, f"501 Not Implemented: method {method} "
                                         f"is not supported")

                extra = self.cookie_headers(headers, ip)

                body = b""
                if method in ("POST", "PUT"):
                    body = self.read_body(conn, headers, rest)

                status, sent = self.dispatch(conn, method, raw_path, body, extra)
            except HTTPError as e:
                status = e.status
                sent = self.send_error(conn, e.status, e.message,
                                       head_only=(method == "HEAD"), extra=extra)
            except socket.timeout:
                status = 408  # logged only; nothing sensible to send
                return
            except (ConnectionError, BrokenPipeError):
                return
            except Exception as e:  # never let a worker crash the server
                status = 500
                try:
                    sent = self.send_error(conn, 500,
                                           f"500 Internal Server Error: {e}",
                                           head_only=(method == "HEAD"))
                except OSError:
                    pass
        finally:
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            conn.close()
            if raw_path != "-":
                self.log(addr, method, raw_path, status, sent)

    # ---------------- reading the request ----------------

    def read_head(self, conn):
        """Read until the blank line. Returns (head_text, leftover_body_bytes)."""
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                if not buf:
                    return "", b""
                # Connection closed before blank line: treat what we have as
                # the head (lets a bare "HELLO\r\n" still get a 400 reply).
                return buf.decode("iso-8859-1"), b""
            buf += chunk
            if len(buf) > MAX_HEADER_BYTES:
                raise HTTPError(400, "400 Bad Request: header section too large")
        head, _, rest = buf.partition(b"\r\n\r\n")
        return head.decode("iso-8859-1"), rest

    def parse_head(self, head):
        lines = head.split("\r\n")
        parts = lines[0].split()
        if len(parts) != 3:
            raise HTTPError(400, f"400 Bad Request: malformed request line "
                                 f"'{lines[0][:80]}'")
        method, path, version = parts
        if not version.startswith("HTTP/"):
            raise HTTPError(400, f"400 Bad Request: bad HTTP version '{version[:20]}'")
        headers = {}
        for line in lines[1:]:
            if not line:
                continue
            name, sep, value = line.partition(":")
            if not sep or not name.strip():
                raise HTTPError(400, f"400 Bad Request: malformed header line "
                                     f"'{line[:80]}'")
            headers[name.strip().lower()] = value.strip()
        return method, path, version, headers

    def read_body(self, conn, headers, rest):
        cl = headers.get("content-length")
        if cl is None:
            raise HTTPError(400, "400 Bad Request: missing Content-Length header")
        if not cl.isdigit():
            raise HTTPError(400, f"400 Bad Request: Content-Length '{cl}' is "
                                 f"not a number")
        length = int(cl)
        chunks = [rest[:length]]
        got = len(chunks[0])
        while got < length:
            chunk = conn.recv(min(CHUNK, length - got))
            if not chunk:
                raise HTTPError(400, f"400 Bad Request: body ended after {got} "
                                     f"of {length} bytes")
            chunks.append(chunk)
            got += len(chunk)
        return b"".join(chunks)

    # ---------------- path handling ----------------

    def resolve(self, raw_path):
        """Map a request path to (display_path, absolute_fs_path).

        Raises 400 for malformed paths and 403 for paths that leave the
        root or point into private/.
        """
        path = raw_path.split("?", 1)[0].split("#", 1)[0]
        path = percent_decode(path)
        if not path.startswith("/"):
            raise HTTPError(400, f"400 Bad Request: path must start with '/' "
                                 f"(got '{raw_path[:80]}')")
        if "\x00" in path:
            raise HTTPError(400, "400 Bad Request: path contains a NUL byte")
        if IS_WINDOWS and ":" in path:
            # Blocks drive letters ("/C:/...") and NTFS stream names
            # ("/private::$INDEX_ALLOCATION/..."), which could dodge the
            # checks below. Windows file names can't contain ':' anyway.
            raise HTTPError(400, f"400 Bad Request: ':' is not allowed in a "
                                 f"path ('{path[:80]}')")

        # Strip backslashes too: on Windows a leading "\\host\share" would make
        # os.path.join() discard ROOT and point at a network share.
        rel = path.lstrip("/\\")
        full = os.path.realpath(os.path.join(ROOT, rel))
        # normcase makes the comparisons case-insensitive on Windows, so
        # /PRIVATE/secret.txt is caught too. It does nothing on Linux/macOS.
        if not is_within(full, ROOT):
            raise HTTPError(403, f"403 Forbidden: {path} is outside the server root")
        if is_within(full, PRIVATE_ROOT):
            raise HTTPError(403, f"403 Forbidden: {path} is in a private folder")
        if os.path.basename(full).startswith(TEMP_PREFIX):
            raise HTTPError(403, f"403 Forbidden: {path} is a temporary file")
        return path, full

    # ---------------- method handlers ----------------

    def dispatch(self, conn, method, raw_path, body, extra):
        path, full = self.resolve(raw_path)
        is_folder_path = path.endswith("/") or os.path.isdir(full)

        if method in ("POST", "PUT", "DELETE") and is_folder_path:
            raise HTTPError(400, f"400 Bad Request: {method} is not allowed on "
                                 f"folder path {path}")

        if method in ("GET", "HEAD"):
            return self.do_get(conn, path, full, method == "HEAD", extra)
        if method == "POST":
            return self.do_post(conn, path, full, body, extra)
        if method == "PUT":
            return self.do_put(conn, path, full, body, extra)
        return self.do_delete(conn, path, full, extra)

    def do_get(self, conn, path, full, head_only, extra):
        if os.path.isdir(full):
            names = []
            for name in sorted(os.listdir(full), key=str.lower):
                if name.startswith(TEMP_PREFIX) or name == ".DS_Store":
                    continue
                if os.path.isdir(os.path.join(full, name)):
                    name += "/"
                names.append(name)
            listing = "".join(n + "\n" for n in names).encode("utf-8")
            headers = dict(extra)
            headers["X-Directory-Listing"] = "yes"
            return 200, self.send_response(conn, 200, "text/plain", listing,
                                           extra=headers, head_only=head_only)

        if path.endswith("/") or not os.path.isfile(full):
            raise HTTPError(404, f"404 Not Found: {path} does not exist")

        # Stream the file so large downloads don't need to fit in memory.
        try:
            f = open(full, "rb")
        except FileNotFoundError:
            raise HTTPError(404, f"404 Not Found: {path} does not exist")
        except OSError as e:
            raise HTTPError(500, f"500 Internal Server Error: could not read "
                                 f"{path}: {e.strerror}")
        with f:
            size = os.fstat(f.fileno()).st_size
            self.send_head(conn, 200, content_type_for(full), size, extra)
            if head_only:
                return 200, 0
            sent = 0
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                conn.sendall(chunk)
                sent += len(chunk)
            return 200, sent

    def do_post(self, conn, path, full, body, extra):
        with lock_for(full):
            if os.path.exists(full):
                raise HTTPError(409, f"409 Conflict: {path} already exists "
                                     f"(use PUT to replace it)")
            self.write_file(path, full, body)
        msg = f"201 Created: {path} ({len(body)} bytes)\n".encode()
        return 201, self.send_response(conn, 201, "text/plain", msg, extra)

    def do_put(self, conn, path, full, body, extra):
        with lock_for(full):
            existed = os.path.isfile(full)
            self.write_file(path, full, body)
        status = 200 if existed else 201
        verb = "Replaced" if existed else "Created"
        msg = f"{status} {REASONS[status]}: {verb} {path} ({len(body)} bytes)\n".encode()
        return status, self.send_response(conn, status, "text/plain", msg, extra)

    def do_delete(self, conn, path, full, extra):
        with lock_for(full):
            if not os.path.isfile(full):
                raise HTTPError(404, f"404 Not Found: {path} does not exist")
            try:
                remove_with_retry(full)
            except FileNotFoundError:
                raise HTTPError(404, f"404 Not Found: {path} does not exist")
            except OSError as e:
                raise HTTPError(500, f"500 Internal Server Error: could not "
                                     f"delete {path}: {e.strerror}")
        msg = f"200 OK: Deleted {path}\n".encode()
        return 200, self.send_response(conn, 200, "text/plain", msg, extra)

    def write_file(self, path, full, body):
        try:
            atomic_write(full, body)
        except (NotADirectoryError, FileExistsError):
            raise HTTPError(400, f"400 Bad Request: a parent of {path} is a "
                                 f"file, not a folder")
        except OSError as e:
            # Includes PermissionError: a disk-level failure is the server's
            # problem (500), not a forbidden path (403 is for root/private).
            raise HTTPError(500, f"500 Internal Server Error: could not write "
                                 f"{path}: {e.strerror}")

    # ---------------- cookies ----------------

    def cookie_headers(self, headers, ip):
        vid, count, is_new = self.visitors.visit(headers.get("cookie"), ip)
        extra = {"X-Visit-Count": str(count)}
        if is_new:
            extra["Set-Cookie"] = f"visitor_id={vid}; Path=/"
        return extra

    # ---------------- writing the reply ----------------

    def send_head(self, conn, status, ctype, length, extra=None):
        lines = [
            f"HTTP/1.0 {status} {REASONS.get(status, 'Unknown')}",
            f"Date: {http_date()}",
            f"Server: {SERVER_NAME}",
            f"Content-Type: {ctype}",
            f"Content-Length: {length}",
            "Connection: close",
        ]
        for k, v in (extra or {}).items():
            lines.append(f"{k}: {v}")
        conn.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("iso-8859-1"))

    def send_response(self, conn, status, ctype, body, extra=None, head_only=False):
        self.send_head(conn, status, ctype, len(body), extra)
        if head_only:
            return 0
        conn.sendall(body)
        return len(body)

    def send_error(self, conn, status, message, head_only=False, extra=None):
        extra = dict(extra or {})
        if status == 429:
            extra["Retry-After"] = str(int(RATE_WINDOW))
        body = (message + "\n").encode("utf-8")
        return self.send_response(conn, status, "text/plain", body, extra, head_only)

    # ---------------- logging ----------------

    def log(self, addr, method, path, status, nbytes):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        req = path if method == "-" else f"{method} {path}"
        line = (f'[{stamp}] {addr[0]}:{addr[1]}  "{req}"  '
                f'{status}  {nbytes} bytes')
        with self.log_lock:
            print(line, flush=True)


def main(argv):
    usage = "Usage: python server.py <port> [--rate-limit N]   (N=0 disables)"
    if len(argv) < 2:
        print(usage)
        return 1
    try:
        port = int(argv[1])
        if not 0 < port < 65536:
            raise ValueError
    except ValueError:
        print(f"Invalid port: {argv[1]}\n{usage}")
        return 1
    rate = RATE_LIMIT
    if len(argv) >= 4 and argv[2] == "--rate-limit":
        try:
            rate = int(argv[3])
        except ValueError:
            print(usage)
            return 1
    try:
        HTTPServer(port, rate).serve_forever()
    except OSError as e:
        print(f"Could not start server on port {port}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
