#!/usr/bin/env python3
"""
CS/CE 4390 HTTP project -- Part 2 (client functions) and Part 3 (menu).

Usage:
    python client.py <host> <port>                                 # interactive menu
    python client.py <host> <port> <METHOD> <remote-path> [local-file]
    python client.py <host> <port> FLOOD <remote-path> [count]     # rate-limit demo

Layers:
    Part 2  http_get / http_head / http_post / http_put / http_delete
            Build raw HTTP/1.0 requests by hand, send them over a socket,
            read the whole reply and return a dict. They never print.
    Part 3  run_menu() and run_single_command() -- the only code that prints.
"""

import json
import os
import socket
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CLIENT_DIR = os.path.join(BASE_DIR, "client_files")
COOKIE_JAR = os.path.join(BASE_DIR, ".client_cookies.json")
USER_AGENT = "UTD-CS4390-PyClient/1.0"
TIMEOUT = 15  # seconds

CONTENT_TYPES = {
    ".html": "text/html", ".htm": "text/html", ".txt": "text/plain",
    ".css": "text/css", ".js": "application/javascript",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".json": "application/json", ".pdf": "application/pdf",
}

# Characters that may appear unescaped in a request path.
_SAFE = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
            b"0123456789-._~/!$&'()*+,;=:@%")


def guess_type(filename):
    return CONTENT_TYPES.get(os.path.splitext(filename)[1].lower(),
                             "application/octet-stream")


def is_text_type(ctype):
    ctype = (ctype or "").lower()
    return ctype.startswith("text/") or ctype.startswith("application/json")


def normalize_path(path):
    """Ensure a leading '/' and percent-encode unsafe bytes (e.g. spaces)."""
    path = (path or "").strip()
    if not path.startswith("/"):
        path = "/" + path
    out = []
    for b in path.encode("utf-8"):
        out.append(chr(b) if b in _SAFE else f"%{b:02X}")
    return "".join(out)


# --------------------------------------------------------------------------
# Cookie jar (bonus: lets the server recognise us across runs)
# --------------------------------------------------------------------------

def _load_cookies(host, port):
    try:
        with open(COOKIE_JAR, "r", encoding="utf-8") as f:
            return json.load(f).get(f"{host}:{port}", {})
    except (OSError, ValueError):
        return {}


def _store_cookies(host, port, set_cookie_values):
    if not set_cookie_values:
        return
    try:
        with open(COOKIE_JAR, "r", encoding="utf-8") as f:
            jar = json.load(f)
    except (OSError, ValueError):
        jar = {}
    site = jar.setdefault(f"{host}:{port}", {})
    for value in set_cookie_values:
        pair = value.split(";", 1)[0]
        name, sep, val = pair.partition("=")
        if sep:
            site[name.strip()] = val.strip()
    try:
        with open(COOKIE_JAR, "w", encoding="utf-8") as f:
            json.dump(jar, f, indent=2)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Core request/response machinery
# --------------------------------------------------------------------------

def _result(**kw):
    r = {"ok": False, "error": None, "status": None, "reason": "",
         "status_line": "", "headers": {}, "raw_headers": [], "body": b"",
         "saved_to": None}
    r.update(kw)
    return r


def _send_request(host, port, method, path, body=None, content_type=None):
    """Send one raw HTTP/1.0 request and return the parsed reply as a dict."""
    try:
        port = int(port)
    except (TypeError, ValueError):
        return _result(error=f"Invalid port: {port!r}")

    path = normalize_path(path)
    lines = [
        f"{method} {path} HTTP/1.0",
        f"Host: {host}:{port}",
        f"User-Agent: {USER_AGENT}",
    ]
    cookies = _load_cookies(host, port)
    if cookies:
        lines.append("Cookie: " + "; ".join(f"{k}={v}" for k, v in cookies.items()))
    if body is not None:
        lines.append(f"Content-Type: {content_type or 'application/octet-stream'}")
        lines.append(f"Content-Length: {len(body)}")
    request = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
    if body is not None:
        request += body

    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=TIMEOUT)
        sock.sendall(request)
        # HTTP/1.0: keep reading until the server closes the connection.
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    except socket.gaierror:
        return _result(error=f"Unknown host '{host}'")
    except ConnectionRefusedError:
        return _result(error=f"Connection refused by {host}:{port} "
                             f"(is the server running?)")
    except socket.timeout:
        return _result(error=f"Timed out talking to {host}:{port}")
    except OSError as e:
        return _result(error=f"Network error talking to {host}:{port}: {e}")
    finally:
        if sock is not None:
            sock.close()

    return _parse_response(b"".join(chunks), host, port)


def _parse_response(data, host, port):
    if not data:
        return _result(error="Server closed the connection without replying")
    head, sep, body = data.partition(b"\r\n\r\n")
    if not sep:
        return _result(error="Malformed reply: no blank line after headers")
    lines = head.decode("iso-8859-1").split("\r\n")
    status_line = lines[0]
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        return _result(error=f"Malformed status line: {status_line!r}")
    status = int(parts[1])
    reason = parts[2] if len(parts) > 2 else ""

    headers, raw_headers, set_cookies = {}, [], []
    for line in lines[1:]:
        name, _, value = line.partition(":")
        name, value = name.strip(), value.strip()
        raw_headers.append((name, value))
        headers[name.lower()] = value
        if name.lower() == "set-cookie":
            set_cookies.append(value)
    _store_cookies(host, port, set_cookies)

    return _result(ok=200 <= status < 300, status=status, reason=reason,
                   status_line=status_line, headers=headers,
                   raw_headers=raw_headers, body=body)


def _read_local(local_file):
    """Load a file from client_files/. Returns (bytes, error)."""
    if not local_file or not local_file.strip():
        return None, "No local file name given"
    full = os.path.join(CLIENT_DIR, local_file.strip())
    if not os.path.isfile(full):
        return None, f"Local file not found: client_files/{local_file.strip()}"
    try:
        with open(full, "rb") as f:
            return f.read(), None
    except OSError as e:
        return None, f"Could not read client_files/{local_file.strip()}: {e}"


# --------------------------------------------------------------------------
# Part 2: one function per HTTP method (no printing in here!)
# --------------------------------------------------------------------------

def http_get(host, port, path, local_file=None):
    """GET a file or folder listing. Files with status 200 are saved into
    client_files/ (under local_file, or the remote file's name)."""
    r = _send_request(host, port, "GET", path)
    if r["status"] == 200 and r["headers"].get("x-directory-listing") != "yes":
        name = local_file or os.path.basename(path.rstrip("/").split("?")[0])
        if name and not path.endswith("/"):
            try:
                os.makedirs(CLIENT_DIR, exist_ok=True)
                dest = os.path.join(CLIENT_DIR, name)
                with open(dest, "wb") as f:
                    f.write(r["body"])
                r["saved_to"] = os.path.relpath(dest, BASE_DIR)
            except OSError as e:
                r["error"] = f"Downloaded, but could not save file: {e}"
    return r


def http_head(host, port, path):
    """HEAD: status and headers only."""
    return _send_request(host, port, "HEAD", path)


def http_post(host, port, path, local_file):
    """Upload client_files/<local_file> as a NEW file at <path>."""
    data, err = _read_local(local_file)
    if err:
        return _result(error=err)
    return _send_request(host, port, "POST", path, data, guess_type(local_file))


def http_put(host, port, path, local_file):
    """Upload client_files/<local_file> to <path>, creating or replacing it."""
    data, err = _read_local(local_file)
    if err:
        return _result(error=err)
    return _send_request(host, port, "PUT", path, data, guess_type(local_file))


def http_delete(host, port, path):
    """DELETE a file on the server."""
    return _send_request(host, port, "DELETE", path)


def http_flood(host, port, path, count=150):
    """Bonus: send `count` HEAD requests back-to-back to trigger the server's
    rate limiter. Returns {status_code_or_'error': how_many}."""
    tally = {}
    first_429 = None
    for i in range(count):
        r = http_head(host, port, path)
        key = r["status"] if r["status"] is not None else "error"
        tally[key] = tally.get(key, 0) + 1
        if key == 429 and first_429 is None:
            first_429 = i + 1
    return {"counts": tally, "first_429_at": first_429, "sent": count}


# --------------------------------------------------------------------------
# Part 3: presentation (the only place that prints)
# --------------------------------------------------------------------------

def body_text(r):
    return r["body"].decode("utf-8", errors="replace")


def friendly_error(r):
    if r["error"] and r["status"] is None:
        return f"Error: {r['error']}"
    msg = body_text(r).strip() or r["reason"]
    # Server bodies look like "404 Not Found: /x does not exist" -- reuse them.
    if msg.startswith(str(r["status"])):
        msg = msg.split(":", 1)[1].strip() if ":" in msg else msg
    return f"Error {r['status']}: {msg}"


def print_full_response(r):
    """Single-command mode output: status line, headers, then body/save note."""
    if r["status"] is None:
        print(f"Error: {r['error']}")
        return
    print(r["status_line"])
    for name, value in r["raw_headers"]:
        print(f"{name}: {value}")
    print()
    if r["body"]:
        if is_text_type(r["headers"].get("content-type")):
            print(body_text(r), end="" if body_text(r).endswith("\n") else "\n")
        elif not r["saved_to"]:
            print(f"[{len(r['body'])} bytes of binary data]")
    if r["saved_to"]:
        print(f"Saved to {r['saved_to']} ({len(r['body']):,} bytes)")
    if r["error"]:
        print(f"Warning: {r['error']}")


def run_single_command(host, port, method, path, extra):
    method = method.upper()
    if method == "GET":
        r = http_get(host, port, path)
    elif method == "HEAD":
        r = http_head(host, port, path)
    elif method in ("POST", "PUT"):
        if not extra:
            print(f"{method} needs a local file: client.py host port {method} "
                  f"<remote-path> <local-file>")
            return 1
        r = (http_post if method == "POST" else http_put)(host, port, path, extra)
    elif method == "DELETE":
        r = http_delete(host, port, path)
    elif method == "FLOOD":
        count = int(extra) if extra and extra.isdigit() else 150
        print_flood(http_flood(host, port, path, count))
        return 0
    else:
        # Let the user send any other method to see the server's 501.
        r = _send_request(host, port, method, path)
    print_full_response(r)
    return 0 if r["status"] is not None else 1


def print_flood(res):
    print(f"Sent {res['sent']} requests:")
    for code, n in sorted(res["counts"].items(), key=lambda kv: str(kv[0])):
        print(f"  {code}: {n}")
    if res["first_429_at"]:
        print(f"Rate limit kicked in at request #{res['first_429_at']}.")
    else:
        print("No 429 received (limit not reached or disabled).")


MENU = """
===== HTTP File Client  (connected to {host}:{port}) =====
  1. List files on server
  2. Download a file           (GET)
  3. Show file information     (HEAD)
  4. Upload a new file         (POST)
  5. Upload and replace a file (PUT)
  6. Delete a file             (DELETE)
  7. List my local files
  8. Rate-limit test           (many quick requests)
  0. Quit"""


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        raise KeyboardInterrupt


def ask_remote(prompt="Remote path (e.g. /notes.txt): "):
    p = ask(prompt)
    if not p:
        print("Error: the remote path cannot be empty.")
        return None
    return p if p.startswith("/") else "/" + p


def local_files():
    if not os.path.isdir(CLIENT_DIR):
        return []
    out = []
    for dirpath, _, files in os.walk(CLIENT_DIR):
        for f in files:
            if f.startswith("."):
                continue
            full = os.path.join(dirpath, f)
            out.append((os.path.relpath(full, CLIENT_DIR), os.path.getsize(full)))
    return sorted(out)


def menu_list(host, port):
    folder = ask("Folder to list [/]: ") or "/"
    if not folder.startswith("/"):
        folder = "/" + folder
    if not folder.endswith("/"):
        folder += "/"
    r = http_get(host, port, folder)
    if not r["ok"]:
        print(friendly_error(r))
        return
    names = body_text(r).splitlines()
    print(f"200 OK: {len(names)} item(s) in {folder}")
    for n in names:
        print(f"   {n}")


def menu_get(host, port):
    path = ask_remote()
    if not path:
        return
    if path.endswith("/"):
        print("That is a folder; use option 1 to list it.")
        return
    r = http_get(host, port, path)
    if not r["ok"]:
        print(friendly_error(r))
    elif r["saved_to"]:
        print(f"200 OK: Saved to {r['saved_to']} ({len(r['body']):,} bytes)")
    else:
        # A folder without a trailing slash comes back as a listing.
        print(f"200 OK: {path} is a folder containing:")
        for n in body_text(r).splitlines():
            print(f"   {n}")
    if r["error"] and r["status"] is not None:
        print(f"Warning: {r['error']}")


def menu_head(host, port):
    path = ask_remote()
    if not path:
        return
    r = http_head(host, port, path)
    if not r["ok"]:
        if r["status"] is None:
            print(friendly_error(r))
        else:
            # HEAD replies carry no body, so build the message ourselves.
            print(f"Error {r['status']}: {r['reason']}")
        return
    h = r["headers"]
    print(f"200 OK: information for {path}")
    print(f"   Type:   {h.get('content-type', '?')}")
    size = h.get("content-length", "?")
    print(f"   Size:   {int(size):,} bytes" if size.isdigit() else f"   Size:   {size}")
    print(f"   Server: {h.get('server', '?')}")
    print(f"   Date:   {h.get('date', '?')}")


def menu_upload(host, port, method):
    local = ask("Local file name (inside client_files/): ")
    if not local:
        print("Error: the local file name cannot be empty.")
        return
    if not os.path.isfile(os.path.join(CLIENT_DIR, local)):
        print(f"Error: client_files/{local} does not exist (use option 7 to see "
              f"your files).")
        return
    default = "/" + os.path.basename(local)
    path = ask(f"Remote path [{default}]: ") or default
    if not path.startswith("/"):
        path = "/" + path
    func = http_post if method == "POST" else http_put
    r = func(host, port, path, local)
    if not r["ok"]:
        print(friendly_error(r))
        return
    size = os.path.getsize(os.path.join(CLIENT_DIR, local))
    action = "Created" if r["status"] == 201 else "Replaced"
    print(f"{r['status']} {r['reason']}: {action} {path} on server ({size:,} bytes)")


def menu_delete(host, port):
    path = ask_remote()
    if not path:
        return
    confirm = ask(f"Really delete {path} on the server? [y/N]: ").lower()
    if confirm not in ("y", "yes"):
        print("Cancelled.")
        return
    r = http_delete(host, port, path)
    print(f"200 OK: Deleted {path}" if r["ok"] else friendly_error(r))


def menu_local():
    files = local_files()
    if not files:
        print("client_files/ is empty.")
        return
    print(f"{len(files)} file(s) in client_files/:")
    for name, size in files:
        print(f"   {name:<40} {size:>12,} bytes")


def menu_flood(host, port):
    path = ask("Remote path to hit [/notes.txt]: ") or "/notes.txt"
    n = ask("How many requests [150]: ") or "150"
    if not n.isdigit() or int(n) <= 0:
        print("Error: please enter a positive number.")
        return
    print(f"Sending {n} requests...")
    print_flood(http_flood(host, port, path, int(n)))


def run_menu(host, port):
    actions = {
        "1": lambda: menu_list(host, port),
        "2": lambda: menu_get(host, port),
        "3": lambda: menu_head(host, port),
        "4": lambda: menu_upload(host, port, "POST"),
        "5": lambda: menu_upload(host, port, "PUT"),
        "6": lambda: menu_delete(host, port),
        "7": menu_local,
        "8": lambda: menu_flood(host, port),
    }
    os.makedirs(CLIENT_DIR, exist_ok=True)
    while True:
        try:
            print(MENU.format(host=host, port=port))
            choice = ask("Choose an option: ")
            if choice == "0":
                print("Goodbye!")
                return 0
            action = actions.get(choice)
            if action is None:
                print(f"Unknown option '{choice}'. Please enter a number from 0 to 8.")
                continue
            action()
        except KeyboardInterrupt:
            print("\nGoodbye!")
            return 0
        except Exception as e:  # the menu must never crash
            print(f"Unexpected error: {e}")


def main(argv):
    usage = ("Usage:\n"
             "  python client.py <host> <port>                      (menu)\n"
             "  python client.py <host> <port> <METHOD> <remote-path> [local-file]")
    if len(argv) not in (3, 5, 6):
        print(usage)
        return 1
    host, port = argv[1], argv[2]
    if not port.isdigit():
        print(f"Invalid port: {port}\n{usage}")
        return 1
    if len(argv) == 3:
        return run_menu(host, int(port))
    return run_single_command(host, int(port), argv[3], argv[4],
                              argv[5] if len(argv) == 6 else None)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
