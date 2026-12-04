# CS/CE 4390 Project: HTTP Server and Client

This project is a small HTTP/1.0 system written in Python 3. It has three parts: a file server, a set of client functions (one per HTTP method), and an interactive menu that sits on top of those functions. All networking goes through the plain `socket` module, with `threading` for concurrency. I didn't use any HTTP library (`http.server`, `http.client`, `urllib`, `requests` and so on), so every request and reply is built and parsed by hand.

## 1. How the code is organized

```
server.py          Part 1: the HTTP/1.0 server
client.py          Part 2: client functions, and Part 3: the menu and single-command mode
test_project.py    Automated checks for the Section 6 test cases
server_files/      Server root: notes.txt, index.html, data.json, images/cat.png, private/secret.txt
client_files/      The client's local folder: my_notes.txt, upload.png (downloads also land here)
```

### server.py (Part 1)

The main thread does one job: it binds the port, prints `Listening on port N`, and loops on `accept()`. Each accepted connection is handed to a new daemon thread, which runs `handle_connection()`. That worker reads the request, sends one reply, closes the socket and prints a log line. If anything unexpected goes wrong inside a worker, it is turned into a `500` reply, so one bad request can't take the server down.

The main pieces are:

| Function | What it does |
|---|---|
| `read_head()` | Calls `recv()` in a loop until it sees `\r\n\r\n`, since one `recv()` can return part of a request. Anything after the blank line is the start of the body. |
| `parse_head()` | Splits the request line into method, path and version. Anything other than exactly three parts gets `400`. Headers go into a dictionary with lowercase names, so lookups ignore case. |
| `read_body()` | For POST and PUT, reads exactly `Content-Length` bytes and keeps them as raw bytes. A missing or non-numeric `Content-Length` gets `400`. |
| `resolve()` | Decodes `%XX` escapes, joins the path onto `server_files/` and runs `os.path.realpath()` on the result. If the real path ends up outside the root, or inside `private/`, the reply is `403`. |
| `do_get()`, `do_post()`, `do_put()`, `do_delete()` | One handler per method. HEAD reuses `do_get()` and skips the body. Files are streamed in 64 KB chunks. A folder returns a sorted plain-text listing, and sub-folder names end in `/`. |
| `lock_for()`, `atomic_write()` | Each file path gets its own `threading.Lock`, so two threads never write the same file at once. An upload is written to a temporary file first and then moved into place with `os.replace()`, so a reader never sees a half-written file. Missing parent folders are created. |
| `send_head()`, `send_response()`, `send_error()` | Write the status line and the required headers: `Date`, `Server`, `Content-Type` (chosen from the file extension), `Content-Length` and `Connection: close`. Every error reply has a short plain-text body, such as `404 Not Found: /cat.png does not exist`. |

### client.py (Parts 2 and 3)

Part 2 is the five functions `http_get(host, port, path)`, `http_head(host, port, path)`, `http_post(host, port, path, local_file)`, `http_put(host, port, path, local_file)` and `http_delete(host, port, path)`. They all call `_send_request()`, which opens a socket, writes the request text by hand (for example, `GET /notes.txt HTTP/1.0\r\nHost: localhost:8080\r\n\r\n`), reads until the server closes the connection, and splits the headers from the body at `\r\n\r\n`.

Each function returns a dictionary with these keys: `ok`, `status`, `reason`, `status_line`, `headers`, `raw_headers`, `body`, `saved_to` and `error`. None of them print anything. If the server can't be reached, or a local file is missing, the function fills in `error` and returns normally instead of raising. `http_get` also saves a successful file download into `client_files/`.

Part 3 is `run_single_command()` (command-line mode) and `run_menu()` (the interactive menu). These are the only places that print. Every menu action calls one of the Part 2 functions. Bad input, such as an unknown option, an empty path or a missing local file, prints a message and goes back to the menu.

The layers connect like this:

```
menu / command line  ->  http_get(), http_put(), ...  ->  _send_request()  ->  TCP socket
    ->  server worker thread  ->  server_files/
```

## 2. How to run

You need Python 3.8 or newer. There is nothing to compile or install. Run every command from the project folder.

On Windows the interpreter is usually `python`. On macOS and Linux it is usually `python3`, so swap that in below if needed.

```bash
python server.py 8080                      # start the server (Ctrl+C to stop)
python server.py 8080 --rate-limit 0       # same, with rate limiting turned off

python client.py localhost 8080            # interactive menu
python client.py localhost 8080 GET    /notes.txt
python client.py localhost 8080 HEAD   /images/cat.png
python client.py localhost 8080 POST   /new.txt   my_notes.txt
python client.py localhost 8080 PUT    /notes.txt my_notes.txt
python client.py localhost 8080 DELETE /new.txt
python client.py localhost 8080 FLOOD  /notes.txt 150    # rate-limit demo (bonus)
```

The last argument, `local-file`, is a file name inside `client_files/`. In single-command mode the client prints the status line and headers. After that, it prints the body if it is text, or tells you where the file was saved if it is binary.

## 3. Test results (Section 6)

The cases below follow the order of the table in Section 6. The output is from a real terminal. I removed the `Date` lines, and `...` marks headers that I cut to save space.

### 3.1 GET an existing text file and image (200, content matches)

```
$ python client.py localhost 8080 GET /notes.txt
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

$ python client.py localhost 8080 GET /images/cat.png
HTTP/1.0 200 OK
Content-Type: image/png
Content-Length: 649
...
Saved to client_files/cat.png (649 bytes)
```

### 3.2 GET `/` and a sub-folder (200, plain-text listing)

```
$ python client.py localhost 8080 GET /
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 48
...
data.json
images/
index.html
notes.txt
private/

$ python client.py localhost 8080 GET /images/
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 8
...
cat.png
```

### 3.3 HEAD an existing file (200, headers only, correct Content-Length)

```
$ python client.py localhost 8080 HEAD /images/cat.png
HTTP/1.0 200 OK
Server: UTD-CS4390-PyHTTP/1.0
Content-Type: image/png
Content-Length: 649
Connection: close
```

### 3.4 GET a missing file (404)

```
$ python client.py localhost 8080 GET /missing.txt
HTTP/1.0 404 Not Found
404 Not Found: /missing.txt does not exist
```

### 3.5 GET `/private/anything` or `/../server.py` (403)

```
$ python client.py localhost 8080 GET /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder

$ python client.py localhost 8080 GET /../server.py
HTTP/1.0 403 Forbidden
403 Forbidden: /../server.py is outside the server root
```

### 3.6 POST a new file, then POST it again (201, then 409)

```
$ python client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 201 Created
201 Created: /new.txt (66 bytes)

$ python client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 409 Conflict
409 Conflict: /new.txt already exists (use PUT to replace it)
```

### 3.7 PUT a new file, then PUT it again (201, then 200)

```
$ python client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 201 Created
201 Created: Created /put_test.png (7858 bytes)

$ python client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 200 OK
200 OK: Replaced /put_test.png (7858 bytes)
```

### 3.8 Send a broken request line (400)

```
$ printf "HELLO\r\n\r\n" | nc localhost 8080
HTTP/1.0 400 Bad Request
Content-Type: text/plain
Content-Length: 48
Connection: close

400 Bad Request: malformed request line 'HELLO'
```

### 3.9 DELETE a file, then DELETE it again (200, then 404)

```
$ python client.py localhost 8080 DELETE /new.txt
HTTP/1.0 200 OK
200 OK: Deleted /new.txt

$ python client.py localhost 8080 DELETE /new.txt
HTTP/1.0 404 Not Found
404 Not Found: /new.txt does not exist
```

### 3.10 DELETE a file inside `/private/` (403)

```
$ python client.py localhost 8080 DELETE /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder
```

### 3.11 Send a request with an unknown method (501)

```
$ printf "BREW /notes.txt HTTP/1.0\r\n\r\n" | nc localhost 8080
HTTP/1.0 501 Not Implemented
501 Not Implemented: method BREW is not supported
```

### 3.12 Two clients download a large file at the same time (both finish, files correct)

`test_project.py` writes a random 20 MB file into `server_files/`, downloads it from two threads at the same time, and compares both copies with the original byte for byte. It also opens a connection that sends half a request and then stalls, to show that a slow client doesn't block anyone else.

```
$ python test_project.py
...
[PASS] 2 concurrent 20 MB downloads both correct            expected True         got True
       (both finished in 0.06s)
[PASS] Fast client served while slow client stalls          expected 200          got 200
       (fast client took 0.001s)
...
40/40 checks passed
```

## 4. Bonus features

### Visitor tracking with cookies

When a request arrives without a `visitor_id` cookie the server recognizes, the reply includes `Set-Cookie: visitor_id=<random UUID>; Path=/`. Every reply also carries an `X-Visit-Count: N` header. For each visitor, the server keeps the first visit time, the visit count, the last visit time and the last IP address. It writes this to `visitors.json` when it shuts down (on Ctrl+C or SIGTERM) and reads it back on startup. The client saves its cookie in `.client_cookies.json` and sends it with every request, so the count keeps going across client runs and server restarts.

```json
{
  "002d621b5fcb4ed4a4c05d064ac36bb4": {
    "first_visit": "2026-11-26 18:42:18",
    "visits": 100,
    "last_visit": "2026-11-26 18:42:18",
    "last_ip": "127.0.0.1"
  }
}
```

### Rate limiting

The limit is 100 requests per client IP in any 60-second window. You can change it with `--rate-limit N`, and `--rate-limit 0` turns it off. A request over the limit gets `429 Too Many Requests` with a `Retry-After: 60` header.

To show it working, use menu option 8 or the `FLOOD` command, which sends HEAD requests as fast as it can. In the run below, I had already made two requests earlier in the same minute, which is why the limit kicked in at request 99 instead of 101:

```
$ python client.py localhost 8080 FLOOD /notes.txt 150
Sent 150 requests:
  200: 98
  429: 52
Rate limit kicked in at request #99.
```

## 5. Known bugs and limitations

I'm not aware of any bugs. There are two limitations worth knowing about:

- An upload is held in memory until it has been fully received, so a multi-gigabyte upload would need that much RAM. Downloads are streamed, so they don't have this problem.
- The rate limit is per IP address, which means every client on `localhost` shares a single limit. For long manual testing sessions, start the server with `--rate-limit 0`.
