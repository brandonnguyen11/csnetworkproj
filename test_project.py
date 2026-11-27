#!/usr/bin/env python3
"""
Automated checks for every test case in Section 6 of the assignment, plus the
bonus features. Starts its own server on a spare port, runs the cases using
the Part 2 client functions (and raw sockets for malformed requests), prints
PASS/FAIL for each, and cleans up the files it created.

Usage:  python test_project.py
"""

import os
import socket
import subprocess
import sys
import threading
import time

import client

BASE = os.path.dirname(os.path.abspath(__file__))
SERVER_FILES = os.path.join(BASE, "server_files")
HOST = "127.0.0.1"
results = []


def free_port():
    s = socket.socket()
    s.bind((HOST, 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(port, *extra):
    proc = subprocess.Popen([sys.executable, os.path.join(BASE, "server.py"),
                             str(port), *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    for _ in range(50):
        try:
            socket.create_connection((HOST, port), timeout=0.2).close()
            return proc
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def raw(port, data):
    """Send raw bytes, return the status line of the reply."""
    s = socket.create_connection((HOST, port), timeout=5)
    s.sendall(data)
    reply = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        reply += chunk
    s.close()
    return reply.split(b"\r\n", 1)[0].decode()


def check(name, got, expected):
    ok = got == expected
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name:<52} expected {expected!s:<12} got {got}")


def read(path):
    with open(path, "rb") as f:
        return f.read()


def main():
    port = free_port()
    proc = start_server(port, "--rate-limit", "0")  # rate limit tested separately
    created = ["test_new.txt", "test_put.txt", "test_delete.txt",
               "big.bin", "uploads/deep/test_sub.png"]
    downloads = [n for n in ("notes.txt", "cat.png", "index.html")
                 if not os.path.exists(os.path.join(client.CLIENT_DIR, n))]
    try:
        print(f"Server started on port {port}\n")

        # 1. GET an existing text file and image -> 200, exact content
        r = client.http_get(HOST, port, "/notes.txt")
        check("GET /notes.txt status", r["status"], 200)
        check("GET /notes.txt content matches", r["body"] == read(f"{SERVER_FILES}/notes.txt"), True)
        r = client.http_get(HOST, port, "/images/cat.png")
        check("GET /images/cat.png status", r["status"], 200)
        check("GET /images/cat.png bytes match", r["body"] == read(f"{SERVER_FILES}/images/cat.png"), True)
        check("GET /images/cat.png Content-Type", r["headers"].get("content-type"), "image/png")
        r = client.http_get(HOST, port, "/index.html")
        check("GET /index.html Content-Type", r["headers"].get("content-type"), "text/html")

        # 2. GET / and a sub-folder -> 200 plain-text listing
        r = client.http_get(HOST, port, "/")
        check("GET / status", r["status"], 200)
        check("GET / lists images/ and notes.txt",
              {"images/", "notes.txt"} <= set(r["body"].decode().splitlines()), True)
        r = client.http_get(HOST, port, "/images/")
        check("GET /images/ listing", r["body"].decode().splitlines(), ["cat.png"])

        # 3. HEAD -> 200, no body, correct Content-Length
        r = client.http_head(HOST, port, "/images/cat.png")
        size = os.path.getsize(f"{SERVER_FILES}/images/cat.png")
        check("HEAD /images/cat.png status", r["status"], 200)
        check("HEAD Content-Length == file size", r["headers"].get("content-length"), str(size))
        check("HEAD body is empty", len(r["body"]), 0)

        # 4. GET a missing file -> 404
        check("GET /missing.txt", client.http_get(HOST, port, "/missing.txt")["status"], 404)

        # 5. Forbidden paths -> 403
        check("GET /private/secret.txt", client.http_get(HOST, port, "/private/secret.txt")["status"], 403)
        check("GET /private/anything", client.http_get(HOST, port, "/private/anything")["status"], 403)
        check("GET /../server.py", client.http_get(HOST, port, "/../server.py")["status"], 403)
        check("GET /images/../../secret", client.http_get(HOST, port, "/images/../../secret")["status"], 403)
        check("GET /images/../private/secret.txt",
              client.http_get(HOST, port, "/images/../private/secret.txt")["status"], 403)

        # 6. POST new, then again -> 201, 409
        check("POST /test_new.txt (1st)", client.http_post(HOST, port, "/test_new.txt", "my_notes.txt")["status"], 201)
        check("POST /test_new.txt (2nd)", client.http_post(HOST, port, "/test_new.txt", "upload.png")["status"], 409)
        check("POST did not change existing file",
              read(f"{SERVER_FILES}/test_new.txt") == read(f"{BASE}/client_files/my_notes.txt"), True)

        # 7. PUT new, then again -> 201, 200
        check("PUT /test_put.txt (new)", client.http_put(HOST, port, "/test_put.txt", "my_notes.txt")["status"], 201)
        check("PUT /test_put.txt (replace)", client.http_put(HOST, port, "/test_put.txt", "upload.png")["status"], 200)
        check("PUT replaced content",
              read(f"{SERVER_FILES}/test_put.txt") == read(f"{BASE}/client_files/upload.png"), True)
        check("PUT into new sub-folders", client.http_put(HOST, port, "/uploads/deep/test_sub.png", "upload.png")["status"], 201)

        # 8. Broken request line -> 400
        check("Raw 'HELLO'", raw(port, b"HELLO\r\n\r\n"), "HTTP/1.0 400 Bad Request")
        check("Raw 'GET /notes.txt' (2 parts)", raw(port, b"GET /notes.txt\r\n\r\n"), "HTTP/1.0 400 Bad Request")
        check("PUT without Content-Length",
              raw(port, b"PUT /x.txt HTTP/1.0\r\nHost: x\r\n\r\nhi"), "HTTP/1.0 400 Bad Request")
        check("PUT with Content-Length: abc",
              raw(port, b"PUT /x.txt HTTP/1.0\r\nContent-Length: abc\r\n\r\nhi"), "HTTP/1.0 400 Bad Request")
        check("PUT to a folder path", client.http_put(HOST, port, "/images/", "my_notes.txt")["status"], 400)
        check("DELETE a folder", client.http_delete(HOST, port, "/images")["status"], 400)

        # 9. DELETE then DELETE again -> 200, 404
        client.http_put(HOST, port, "/test_delete.txt", "my_notes.txt")
        check("DELETE /test_delete.txt (1st)", client.http_delete(HOST, port, "/test_delete.txt")["status"], 200)
        check("DELETE /test_delete.txt (2nd)", client.http_delete(HOST, port, "/test_delete.txt")["status"], 404)

        # 10. DELETE inside /private/ -> 403
        check("DELETE /private/secret.txt", client.http_delete(HOST, port, "/private/secret.txt")["status"], 403)
        check("private/secret.txt still exists", os.path.exists(f"{SERVER_FILES}/private/secret.txt"), True)

        # 11. Unknown method -> 501
        check("Raw 'BREW /notes.txt HTTP/1.0'",
              raw(port, b"BREW /notes.txt HTTP/1.0\r\n\r\n"), "HTTP/1.0 501 Not Implemented")

        # 12. Two clients download a large file at the same time
        big = os.urandom(20 * 1024 * 1024)
        with open(f"{SERVER_FILES}/big.bin", "wb") as f:
            f.write(big)
        out = {}

        def dl(i):
            out[i] = client._send_request(HOST, port, "GET", "/big.bin")

        t0 = time.time()
        threads = [threading.Thread(target=dl, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check("2 concurrent 20 MB downloads both correct",
              all(out[i]["status"] == 200 and out[i]["body"] == big for i in range(2)), True)
        print(f"       (both finished in {time.time() - t0:.2f}s)")

        # 12b. A slow client must not block others
        slow = socket.create_connection((HOST, port))
        slow.sendall(b"GET /notes.txt HTTP/1.0\r\n")  # never finishes its request
        t0 = time.time()
        r = client.http_get(HOST, port, "/notes.txt")
        check("Fast client served while slow client stalls", r["status"], 200)
        print(f"       (fast client took {time.time() - t0:.3f}s)")
        slow.close()

        # Bonus: cookies
        r = client._send_request(HOST, port, "HEAD", "/notes.txt")
        check("Bonus: server sends visitor cookie / visit count",
              "x-visit-count" in r["headers"], True)
    finally:
        proc.terminate()
        proc.wait()
        for name in created:
            p = os.path.join(SERVER_FILES, name)
            if os.path.exists(p):
                os.remove(p)
        for name in downloads:  # copies saved into client_files/ by http_get
            p = os.path.join(client.CLIENT_DIR, name)
            if os.path.exists(p):
                os.remove(p)
        for d in ("uploads/deep", "uploads"):
            p = os.path.join(SERVER_FILES, d)
            if os.path.isdir(p) and not os.listdir(p):
                os.rmdir(p)

    # Bonus: rate limiting on a separate server with a small limit
    port2 = free_port()
    proc2 = start_server(port2, "--rate-limit", "20")
    try:
        res = client.http_flood(HOST, port2, "/notes.txt", 30)
        check("Bonus: rate limit 20/min -> 20x200 then 429s",
              (res["counts"].get(200), res["counts"].get(429)), (20, 10))
    finally:
        proc2.terminate()
        proc2.wait()

    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
