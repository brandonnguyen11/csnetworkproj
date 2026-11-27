# CS/CE 4390 Project: HTTP Server and Client

An HTTP/1.0 file server, a client library and an interactive menu, written in **Python 3** using only the
`socket` and `threading` modules for networking. No HTTP library (`http.server`, `http.client`,
`urllib`, `requests`, …) is imported anywhere. Every request and reply is built and parsed by hand.

## 1. How the code is organized

```
server.py          Part 1: the HTTP/1.0 server
client.py          Part 2: client functions + Part 3: menu and single-command mode
test_project.py    Automated checks for every case in Section 6 (+ bonuses)
server_files/      Server root: notes.txt, index.html, data.json, images/cat.png, private/secret.txt
client_files/      Client's local folder: my_notes.txt, upload.png (downloads are saved here)
```

### server.py (Part 1)

| Piece | What it does |
|---|---|
| `HTTPServer.serve_forever()` | **Main thread.** Binds the port, prints `Listening on port N`, and only calls `accept()`. Each connection is handed to a new daemon `threading.Thread`. |
| `handle_connection()` | **Worker thread.** Reads the request, dispatches it, sends the reply, closes the socket and prints a log line. Any unexpected exception becomes a `500` reply, so the server never crashes. |
| `read_head()` | Calls `recv()` in a loop until `\r\n\r\n` appears, because one `recv()` may return only part of the request. Any bytes after the blank line are the start of the body. |
| `parse_head()` | Splits the request line. If it doesn't have exactly 3 parts, the reply is `400`. Headers go into a dict with lower-cased names. |
| `read_body()` | For POST/PUT, reads exactly `Content-Length` bytes as raw bytes. A missing or non-numeric value gets `400`. |
| `resolve()` | Percent-decodes the path, joins it to `server_files/`, and calls `os.path.realpath()` on the result. If the resolved path leaves the root, or its first component is `private`, the reply is `403`. |
| `do_get / do_post / do_put / do_delete` | The five methods (HEAD is `do_get` with `head_only=True`). GET streams files in 64 KB chunks. A folder returns a sorted plain-text listing, with folder names ending in `/`. |
| `lock_for(path)` + `atomic_write()` | One `threading.Lock` per file path, so two threads never write the same file at once. Writes go to a temp file and then `os.replace()`, so a reader never sees a half-written file. Missing parent folders are created. |
| `send_head / send_response / send_error` | Build the status line plus `Date`, `Server`, `Content-Type` (from the file extension), `Content-Length` and `Connection: close`. Every error has a short plain-text body, e.g. `404 Not Found: /cat.png does not exist`. |

### client.py (Parts 2 and 3)

**Part 2.** The functions `http_get(host, port, path)`, `http_head(...)`, `http_post(host, port, path, local_file)`,
`http_put(...)` and `http_delete(...)` all go through `_send_request()`. It opens a socket and writes the
request text by hand (`GET /x HTTP/1.0\r\nHost: …\r\n\r\n`). It then reads until the server closes the
connection and splits headers from body at `\r\n\r\n`. Each function returns a dict:
`{ok, status, reason, status_line, headers, raw_headers, body, saved_to, error}`.
These functions **never print**. If the server can't be reached (or a local file is missing), they
return `error` instead of raising. `http_get` saves a successful file download into `client_files/`.

**Part 3.** `run_single_command()` (CLI mode) and `run_menu()` (interactive menu) are the only code that
prints. Every menu action calls a Part 2 function. Bad input (unknown option, empty path, missing local
file) prints a message and returns to the menu. The whole loop is wrapped so the menu can't crash.

**How the layers connect:** menu/CLI → `http_*()` → `_send_request()` → TCP socket → server worker thread →
`server_files/`.

## 2. How to run

Python 3.8+ is needed. Nothing has to be compiled or installed. Run these commands from the project folder.

```bash
python3 server.py 8080                     # start the server (Ctrl+C to stop)
python3 server.py 8080 --rate-limit 0      # same, with rate limiting disabled

python3 client.py localhost 8080           # interactive menu
python3 client.py localhost 8080 GET    /notes.txt
python3 client.py localhost 8080 HEAD   /images/cat.png
python3 client.py localhost 8080 POST   /new.txt   my_notes.txt
python3 client.py localhost 8080 PUT    /notes.txt my_notes.txt
python3 client.py localhost 8080 DELETE /new.txt
python3 client.py localhost 8080 FLOOD  /notes.txt 150     # rate-limit demo (bonus)

python3 test_project.py                    # run all Section 6 checks automatically
```

`local-file` is a name inside `client_files/`. In single-command mode the client prints the status line
and headers. It then prints the body if it is text, or says where the file was saved if it is binary.

## 3. Test results (Section 6)

### 3.1 Automated run: `python3 test_project.py`

```
[PASS] GET /notes.txt status                                expected 200          got 200
[PASS] GET /notes.txt content matches                       expected True         got True
[PASS] GET /images/cat.png status                           expected 200          got 200
[PASS] GET /images/cat.png bytes match                      expected True         got True
[PASS] GET /images/cat.png Content-Type                     expected image/png    got image/png
[PASS] GET /index.html Content-Type                         expected text/html    got text/html
[PASS] GET / status                                         expected 200          got 200
[PASS] GET / lists images/ and notes.txt                    expected True         got True
[PASS] GET /images/ listing                                 expected ['cat.png']  got ['cat.png']
[PASS] HEAD /images/cat.png status                          expected 200          got 200
[PASS] HEAD Content-Length == file size                     expected 649          got 649
[PASS] HEAD body is empty                                   expected 0            got 0
[PASS] GET /missing.txt                                     expected 404          got 404
[PASS] GET /private/secret.txt                              expected 403          got 403
[PASS] GET /private/anything                                expected 403          got 403
[PASS] GET /../server.py                                    expected 403          got 403
[PASS] GET /images/../../secret                             expected 403          got 403
[PASS] GET /images/../private/secret.txt                    expected 403          got 403
[PASS] POST /test_new.txt (1st)                             expected 201          got 201
[PASS] POST /test_new.txt (2nd)                             expected 409          got 409
[PASS] POST did not change existing file                    expected True         got True
[PASS] PUT /test_put.txt (new)                              expected 201          got 201
[PASS] PUT /test_put.txt (replace)                          expected 200          got 200
[PASS] PUT replaced content                                 expected True         got True
[PASS] PUT into new sub-folders                             expected 201          got 201
[PASS] Raw 'HELLO'                                          expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] Raw 'GET /notes.txt' (2 parts)                       expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT without Content-Length                           expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT with Content-Length: abc                         expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT to a folder path                                 expected 400          got 400
[PASS] DELETE a folder                                      expected 400          got 400
[PASS] DELETE /test_delete.txt (1st)                        expected 200          got 200
[PASS] DELETE /test_delete.txt (2nd)                        expected 404          got 404
[PASS] DELETE /private/secret.txt                           expected 403          got 403
[PASS] private/secret.txt still exists                      expected True         got True
[PASS] Raw 'BREW /notes.txt HTTP/1.0'                       expected HTTP/1.0 501 Not Implemented got HTTP/1.0 501 Not Implemented
[PASS] 2 concurrent 20 MB downloads both correct            expected True         got True
       (both finished in 0.06s)
[PASS] Fast client served while slow client stalls          expected 200          got 200
       (fast client took 0.001s)
[PASS] Bonus: server sends visitor cookie / visit count     expected True         got True
[PASS] Bonus: rate limit 20/min -> 20x200 then 429s         expected (20, 10)     got (20, 10)

40/40 checks passed
```

The concurrency test writes a random 20 MB file, downloads it from two threads at the same time, and
compares both copies byte-for-byte. The slow-client test opens a connection that sends half a request
and then stalls. A second client is still served right away, because each connection has its own thread.

### 3.2 Single-command mode (real terminal output; `Date` lines trimmed)

**GET a text file and an image (200)**
```
$ python3 client.py localhost 8080 GET /notes.txt
HTTP/1.0 200 OK
Server: UTD-CS4390-PyHTTP/1.0
Content-Type: text/plain
Content-Length: 109
Connection: close
X-Visit-Count: 1
Set-Cookie: visitor_id=16976abd0b0240e0a26149a8ead41f1e; Path=/

Hello from the CS/CE 4390 HTTP server!
This is a plain text file served over raw TCP sockets using HTTP/1.0.
Saved to client_files/notes.txt (109 bytes)

$ python3 client.py localhost 8080 GET /images/cat.png
HTTP/1.0 200 OK
Content-Type: image/png
Content-Length: 649
...
Saved to client_files/cat.png (649 bytes)
```

**GET `/` and a sub-folder (200, plain-text listing)**
```
$ python3 client.py localhost 8080 GET /
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 48
...
data.json
images/
index.html
notes.txt
private/

$ python3 client.py localhost 8080 GET /images/
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 8
...
cat.png
```

**HEAD an existing file (200, headers only, correct Content-Length)**
```
$ python3 client.py localhost 8080 HEAD /images/cat.png
HTTP/1.0 200 OK
Server: UTD-CS4390-PyHTTP/1.0
Content-Type: image/png
Content-Length: 649
Connection: close
```

**GET a missing file (404) · private and outside-root paths (403)**
```
$ python3 client.py localhost 8080 GET /missing.txt
HTTP/1.0 404 Not Found
404 Not Found: /missing.txt does not exist

$ python3 client.py localhost 8080 GET /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder

$ python3 client.py localhost 8080 GET /../server.py
HTTP/1.0 403 Forbidden
403 Forbidden: /../server.py is outside the server root

$ curl -v --path-as-is http://localhost:8080/images/../../secret
< HTTP/1.0 403 Forbidden
403 Forbidden: /images/../../secret is outside the server root
```

**POST twice (201 then 409) · PUT twice (201 then 200)**
```
$ python3 client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 201 Created
201 Created: /new.txt (66 bytes)
$ python3 client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 409 Conflict
409 Conflict: /new.txt already exists (use PUT to replace it)

$ python3 client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 201 Created
201 Created: Created /put_test.png (7858 bytes)
$ python3 client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 200 OK
200 OK: Replaced /put_test.png (7858 bytes)
```

**Broken request line (400) · unknown method (501)**
```
$ printf "HELLO\r\n\r\n" | nc localhost 8080
HTTP/1.0 400 Bad Request
Content-Type: text/plain
Content-Length: 48
Connection: close

400 Bad Request: malformed request line 'HELLO'

$ printf "BREW /notes.txt HTTP/1.0\r\n\r\n" | nc localhost 8080
HTTP/1.0 501 Not Implemented
501 Not Implemented: method BREW is not supported
```

**DELETE twice (200 then 404) · DELETE inside `/private/` (403)**
```
$ python3 client.py localhost 8080 DELETE /new.txt
HTTP/1.0 200 OK
200 OK: Deleted /new.txt
$ python3 client.py localhost 8080 DELETE /new.txt
HTTP/1.0 404 Not Found
404 Not Found: /new.txt does not exist
$ python3 client.py localhost 8080 DELETE /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder
```

**Works with curl, since the server speaks real HTTP**
```
$ curl -v http://localhost:8080/notes.txt
> GET /notes.txt HTTP/1.1
> Host: localhost:8080
< HTTP/1.0 200 OK
< Date: Fri, 27 Nov 2026 00:41:40 GMT
< Server: UTD-CS4390-PyHTTP/1.0
< Content-Type: text/plain
< Content-Length: 109
< Connection: close
Hello from the CS/CE 4390 HTTP server!
```

### 3.3 Interactive menu (abridged; menu reprinted after every action)

```
===== HTTP File Client  (connected to localhost:8080) =====
  1. List files on server
  2. Download a file           (GET)
  3. Show file information     (HEAD)
  4. Upload a new file         (POST)
  5. Upload and replace a file (PUT)
  6. Delete a file             (DELETE)
  7. List my local files
  8. Rate-limit test           (many quick requests)
  0. Quit
Choose an option: 1
Folder to list [/]: /images
200 OK: 1 item(s) in /images/
   cat.png
Choose an option: 2
Remote path (e.g. /notes.txt): /notes.txt
200 OK: Saved to client_files/notes.txt (109 bytes)
Choose an option: 3
Remote path (e.g. /notes.txt): /images/cat.png
200 OK: information for /images/cat.png
   Type:   image/png
   Size:   649 bytes
Choose an option: 4      (local my_notes.txt -> /menu_demo.txt)
201 Created: Created /menu_demo.txt on server (66 bytes)
Choose an option: 4      (same again)
Error 409: /menu_demo.txt already exists (use PUT to replace it)
Choose an option: 5      (local upload.png -> /menu_demo.txt)
200 OK: Replaced /menu_demo.txt on server (7,858 bytes)
Choose an option: 6      (/menu_demo.txt, confirm y)
200 OK: Deleted /menu_demo.txt
Choose an option: 6      (same again)
Error 404: /menu_demo.txt does not exist
Choose an option: 4
Local file name (inside client_files/): not_here.txt
Error: client_files/not_here.txt does not exist (use option 7 to see your files).
Choose an option: 2
Remote path (e.g. /notes.txt):
Error: the remote path cannot be empty.
Choose an option: 9
Unknown option '9'. Please enter a number from 0 to 8.
Choose an option: 7
4 file(s) in client_files/:
   cat.png                                           649 bytes
   my_notes.txt                                       66 bytes
   notes.txt                                         109 bytes
   upload.png                                      7,858 bytes
Choose an option: 0
Goodbye!
```

### 3.4 Server log (optional Section 2.8)

```
Listening on port 8080
[2026-11-26 18:42:18] 127.0.0.1:51205  "GET /notes.txt"  200  109 bytes
[2026-11-26 18:42:18] 127.0.0.1:51207  "GET /missing.txt"  404  43 bytes
[2026-11-26 18:42:18] 127.0.0.1:51209  "HELLO"  400  48 bytes
[2026-11-26 18:42:18] 127.0.0.1:51211  "HEAD /notes.txt"  200  0 bytes
   ... (FLOOD demo: 97 more 200s) ...
[2026-11-26 18:42:18] 127.0.0.1:51407  "HEAD /notes.txt"  429  0 bytes
   ... (51 more 429s) ...
^C
Shutting down...
Saved 1 visitor record(s) to visitors.json
```

## 4. Bonus features

**Visitor tracking with cookies (+5).** A request without a known `visitor_id` cookie gets
`Set-Cookie: visitor_id=<random uuid>; Path=/`. Every reply carries `X-Visit-Count: N`. The server tracks the
first visit, the visit count, the last visit time and the last IP for each visitor. It writes this data to
`visitors.json` on shutdown (Ctrl+C or SIGTERM) and loads it on startup. The client keeps its cookie in
`.client_cookies.json` and sends it back with every request, so visits keep counting across client runs
and server restarts. Browsers and `curl -b/-c` work the same way. Example `visitors.json`:

```json
{ "002d621b5fcb4ed4a4c05d064ac36bb4": { "first_visit": "2026-11-26 18:42:18", "visits": 100,
    "last_visit": "2026-11-26 18:42:18", "last_ip": "127.0.0.1" } }
```

**Rate limiting (+5).** The limit is **100 requests per client IP per 60 seconds**, using a sliding window.
It can be changed with `--rate-limit N`, and `0` turns it off. Requests over the limit get
`429 Too Many Requests` with a `Retry-After: 60` header. To demonstrate it, use menu option 8 or `FLOOD`
in single-command mode. In the run below, 2 requests had already been made in the same minute:

```
$ python3 client.py localhost 8080 FLOOD /notes.txt 150
Sent 150 requests:
  200: 98
  429: 52
Rate limit kicked in at request #99.
```

## 5. Design notes and known limitations

* **Status-code order:** a malformed request line gets `400` first, then rate limiting (`429`), then an
  unknown method (`501`), then path checks (`403`), then folder checks (`400`), then the method's own result.
  HTTP methods are case-sensitive, so `get` gets `501`.
* `GET` on a folder path without a trailing slash (e.g. `/images`) also returns the listing. The reply
  has an extra `X-Directory-Listing: yes` header so the client doesn't save the listing as a file.
* The folder listing hides the server's own temporary upload files and `.DS_Store`.
* Upload bodies are held in memory before being written. This is fine for coursework-sized files, but a
  multi-gigabyte upload would use that much RAM. Downloads are streamed, so they don't have this problem.
* Rate limiting is per IP, so all clients on `localhost` share one limit. For long manual test sessions,
  start the server with `--rate-limit 0`. (`test_project.py` starts its own servers and isn't affected.)
* An idle connection is closed after 30 s, so a stalled client can't keep a worker thread forever.
* No known bugs.
